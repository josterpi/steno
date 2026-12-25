;;; steno.el --- Write the Steno journal from Emacs -*- lexical-binding: t; -*-

;; Package-Requires: ((emacs "28.1"))
;; SPDX-License-Identifier: MIT

;;; Commentary:

;; Commands that add to a Steno journal in the format the app writes, and
;; buffer settings that let Emacs and the app safely share the file.
;;
;;   (add-to-list 'load-path "~/path/to/steno/emacs")
;;   (require 'steno)
;;   (setq steno-directory "~/org")
;;   (add-hook 'org-mode-hook #'steno-setup-buffer)
;;   (global-set-key (kbd "C-c j") #'steno-new-entry)
;;
;; For more than one journal, set `steno-journals'.

;;; Code:

(require 'autorevert)
(require 'org)

(declare-function evil-insert-state "evil-states")

(defgroup steno nil
  "Write the Steno journal from Emacs."
  :group 'org)

(defcustom steno-directory org-directory
  "Directory holding the yearly journal files.  Same as STENO_DIR."
  :type 'directory)

(defcustom steno-file-pattern "personal-{year}.org"
  "Name of the yearly files.  Same as STENO_PATTERN.
Not used if `steno-journals' is set."
  :type 'string)

(defcustom steno-journals nil
  "Journals to write, if there is more than one.
Each element is (NAME . PATTERN), where PATTERN is like
`steno-file-pattern'.  Commands use the first journal unless told
otherwise.  A journal outside `steno-directory' needs an absolute PATTERN."
  :type '(alist :key-type (string :tag "Name")
                :value-type (string :tag "File pattern")))

(defconst steno--header "#+STARTUP: show2levels\n\n"
  "Start of a new yearly file, as the app writes it.")

(defun steno--format (format time)
  "Format TIME with FORMAT, using English names whatever the locale."
  (let ((system-time-locale "C"))
    (format-time-string format time)))

(defun steno--pattern (journal)
  "Return the file pattern of JOURNAL, a name in `steno-journals'.
If JOURNAL is nil, return that of the default journal."
  (cond (journal (or (cdr (assoc journal steno-journals))
                     (user-error "No journal named %s in `steno-journals'"
                                 journal)))
        (steno-journals (cdar steno-journals))
        (t steno-file-pattern)))

(defun steno--read-journal ()
  "With a prefix argument, ask for one of `steno-journals'."
  (when (and current-prefix-arg steno-journals)
    (completing-read "Journal: " steno-journals nil t nil nil
                     (caar steno-journals))))

(defun steno--file (time journal)
  "Return the file of JOURNAL for the year of TIME."
  (expand-file-name
   (string-replace "{year}" (steno--format "%Y" time) (steno--pattern journal))
   steno-directory))

(defun steno--matches-pattern-p (file pattern)
  "Return non-nil if FILE is one of the yearly files named by PATTERN."
  (string-match-p
   (concat "\\`"
           (mapconcat #'regexp-quote
                      (split-string (expand-file-name pattern steno-directory)
                                    "{year}")
                      "[0-9]\\{4\\}")
           "\\'")
   (expand-file-name file)))

(defun steno--journal-buffer-p ()
  "Return non-nil if this buffer visits a yearly file of any journal."
  (and buffer-file-name
       (seq-some (lambda (pattern)
                   (steno--matches-pattern-p buffer-file-name pattern))
                 (if steno-journals
                     (mapcar #'cdr steno-journals)
                   (list steno-file-pattern)))))

;;;###autoload
(defun steno-setup-buffer ()
  "If this buffer is a Steno journal, make it safe to share with the app.
Meant for `org-mode-hook'."
  (when (steno--journal-buffer-p)
    ;; Show what the app writes, as long as there are no unsaved edits.
    (auto-revert-mode 1)
    ;; Save by renaming a complete new file into place, as the app does, so
    ;; that neither the app nor a sync tool ever reads a half-written file.
    (setq-local file-precious-flag t)
    ;; Add a CLOSED line when a TODO is done, as the app does.
    (setq-local org-log-done 'time)))

(defun steno--visit (time journal)
  "Switch to JOURNAL for the year of TIME, up to date with the disk."
  (let ((file (steno--file time journal)))
    (switch-to-buffer (find-file-noselect file t))
    (steno-setup-buffer)
    (unless (verify-visited-file-modtime)
      (if (buffer-modified-p)
          (user-error "%s changed on disk and has unsaved edits here; \
compare them with M-x ediff-current-file" (buffer-name))
        (revert-buffer t t t)))
    (widen)
    (when (= (buffer-size) 0)
      (insert steno--header))))

(defun steno--goto-section-end (level)
  "Go from a heading line to the end of its section.
That is the next heading of LEVEL or higher, or the end of the buffer."
  (forward-line 1)
  (if (re-search-forward (format "^\\*\\{1,%d\\} " level) nil 'move)
      (goto-char (match-beginning 0))
    (unless (bolp) (insert "\n"))))

(defun steno--goto-heading (stars key-format title-format time limit)
  "Go to the heading for TIME, adding it in date order if missing.
STARS is the heading's stars.  KEY-FORMAT gives the date that identifies
it and TITLE-FORMAT its full text.  Search from point to LIMIT, a marker."
  (let* ((key (steno--format key-format time))
         (regexp (concat "^" (regexp-quote stars) " \\("
                         (replace-regexp-in-string "[0-9]" "[0-9]" key t t)
                         "\\)\\(?:[^0-9-]\\|$\\)"))
         found later)
    (while (re-search-forward regexp limit t)
      (let ((other (match-string-no-properties 1))
            (start (match-beginning 0)))
        (cond ((string= other key) (setq found start))
              ((and (not later) (string> other key)) (setq later start))))
      (end-of-line))
    (goto-char (or found later limit))
    (unless found
      (unless (bolp) (insert "\n"))
      (save-excursion
        (insert stars " " (steno--format title-format time) "\n")))))

(defun steno--goto-day-end (time)
  "Go to the end of the day of TIME, adding its headings if missing."
  (goto-char (point-min))
  (steno--goto-heading "*" "%Y-%m" "%Y-%m %B" time (point-max-marker))
  (let ((month (point))
        (end (progn (steno--goto-section-end 1) (point-marker))))
    (goto-char month)
    (forward-line 1)
    (steno--goto-heading "**" "%Y-%m-%d" "%Y-%m-%d %A" time end))
  (steno--goto-section-end 2))

(defun steno--add (heading body time journal)
  "Add HEADING and BODY at the end of the day of TIME in JOURNAL.
Leave point at the end of the heading, ready to type."
  (steno--visit time journal)
  (steno--goto-day-end time)
  (save-excursion (insert heading "\n" body))
  (end-of-line)
  (org-reveal)
  ;; In normal state the cursor would move back onto the space after the
  ;; stars, and text inserted before that space breaks the heading.
  (when (bound-and-true-p evil-local-mode)
    (evil-insert-state)))

;;;###autoload
(defun steno-open (&optional time journal)
  "Open this year's journal.  TIME defaults to now.
JOURNAL is a name in `steno-journals' and defaults to the first.  With a
prefix argument, ask for it."
  (interactive (list nil (steno--read-journal)))
  (steno--visit (or time (current-time)) journal)
  (goto-char (point-max)))

;;;###autoload
(defun steno-new-entry (&optional time journal)
  "Start an entry at the end of today, from any buffer.
TIME defaults to now.  JOURNAL is a name in `steno-journals' and defaults
to the first.  With a prefix argument, ask for it."
  (interactive (list nil (steno--read-journal)))
  (let ((time (or time (current-time))))
    (steno--add "*** " (steno--format "[%Y-%m-%d %a %H:%M]\n" time)
                time journal)))

;;;###autoload
(defun steno-new-todo (&optional time journal)
  "Start a TODO at the end of today, from any buffer.
TIME defaults to now.  JOURNAL is a name in `steno-journals' and defaults
to the first.  With a prefix argument, ask for it."
  (interactive (list nil (steno--read-journal)))
  (steno--add "*** TODO " "" (or time (current-time)) journal))

(provide 'steno)
;;; steno.el ends here
