"""Check that emacs/steno.el writes the same bytes as the app.

Skipped if Emacs is not installed.
"""

import datetime as dt
import os
import shutil
import subprocess
import tempfile
import unittest

from steno.org import Document, entry_template

EMACS = shutil.which("emacs")
STENO_EL = os.path.join(os.path.dirname(__file__), "..", "emacs", "steno.el")
HEADER = "#+STARTUP: show2levels\n\n"
JOURNAL = HEADER + (
    "* 2027-01 January\n"
    "** 2027-01-04 Monday\n"
    "Note under the day.\n"
    "*** First entry\n"
    "[2027-01-04 Mon 08:14]\n"
    "Trailing spaces   \n"
    "**** A sub-heading\n"
    "\n"
    "** 2027-01-06 Wednesday\n"
    "*** Later entry\n"
    "* 2027-03 March\n"
    "** 2027-03-01 Monday\n"
    "*** March entry\n"
)


@unittest.skipUnless(EMACS, "Emacs is not installed")
class EmacsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.path = os.path.join(self.dir, "personal-2027.org")

    def write(self, text):
        with open(self.path, "wb") as f:
            f.write(text.encode())

    def read(self):
        with open(self.path, "rb") as f:
            return f.read().decode()

    def emacs(self, body):
        """Run BODY in a fresh Emacs set up as the README says."""
        env = {**os.environ, "JOURNAL_DIR": self.dir, "JOURNAL": self.path}
        result = subprocess.run(
            [EMACS, "-Q", "--batch", "-l", STENO_EL, "--eval",
             '(progn (setq steno-directory (getenv "JOURNAL_DIR") make-backup-files nil)'
             " (add-hook 'org-mode-hook #'steno-setup-buffer)"
             f" {body})"],
            env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def check_same_as_app(self, text, when, todo=False):
        if text is not None:
            self.write(text)
        elif os.path.exists(self.path):
            os.unlink(self.path)
        command = "steno-new-todo" if todo else "steno-new-entry"
        self.emacs(
            f"({command} (encode-time 0 {when.minute} {when.hour} {when.day} {when.month} {when.year}))"
            ' (insert "Title") (save-buffer)'
        )
        template, cursor = entry_template(when, todo)
        doc = Document(HEADER if text is None else text)
        doc.add_entry(when.date(), template[:cursor] + "Title" + template[cursor:])
        self.assertEqual(self.read(), doc.text())

    def test_new_entry_matches_app(self):
        cases = {
            "existing day": (JOURNAL, (2027, 1, 4)),
            "last day": (JOURNAL, (2027, 3, 1)),
            "new day between": (JOURNAL, (2027, 1, 5)),
            "new day at month end": (JOURNAL, (2027, 1, 9)),
            "new first day": (JOURNAL, (2027, 1, 1)),
            "new month between": (JOURNAL, (2027, 2, 2)),
            "new last month": (JOURNAL, (2027, 4, 2)),
            "new first month": (JOURNAL.replace("2027-01", "2027-02"), (2027, 1, 2)),
            "no final newline": (JOURNAL.rstrip("\n"), (2027, 3, 1)),
            "no final newline, new day": (JOURNAL.rstrip("\n"), (2027, 3, 2)),
            "no final newline, new month": (JOURNAL.rstrip("\n"), (2027, 4, 2)),
            "CRLF": (JOURNAL.replace("\n", "\r\n"), (2027, 1, 5)),
            "bare CR": (JOURNAL.replace("\n", "\r"), (2027, 1, 5)),
            "new file": (None, (2027, 1, 1)),
        }
        for name, (text, day) in cases.items():
            with self.subTest(name):
                self.check_same_as_app(text, dt.datetime(*day, 9, 5))

    def test_new_todo_matches_app(self):
        self.check_same_as_app(JOURNAL, dt.datetime(2027, 1, 4, 9, 5), todo=True)

    def test_picks_up_app_changes_before_adding(self):
        self.write(JOURNAL)
        self.emacs(
            "(steno-open (encode-time 0 0 9 4 1 2027))"
            ' (let ((coding-system-for-write \'utf-8))'
            '  (write-region "*** From the phone\\n" nil (getenv "JOURNAL") t))'
            " (steno-new-entry (encode-time 0 0 9 1 3 2027))"
            ' (insert "Title") (save-buffer)'
        )
        self.assertEqual(
            self.read(), JOURNAL + "*** From the phone\n*** Title\n[2027-03-01 Mon 09:00]\n"
        )

    def test_refuses_to_add_over_a_conflict(self):
        self.write(JOURNAL)
        out = self.emacs(
            "(steno-open (encode-time 0 0 9 4 1 2027))"
            ' (insert "unsaved")'
            ' (write-region "*** From the phone\\n" nil (getenv "JOURNAL") t)'
            " (condition-case e (steno-new-entry (encode-time 0 0 9 1 3 2027))"
            '  (user-error (princ "refused")))'
        )
        self.assertEqual(out, "refused")
        self.assertEqual(self.read(), JOURNAL + "*** From the phone\n")

    def test_buffer_settings(self):
        self.write(JOURNAL)
        inode = os.stat(self.path).st_ino
        out = self.emacs(
            '(find-file (getenv "JOURNAL"))'
            " (princ (list auto-revert-mode file-precious-flag org-log-done))"
            ' (goto-char (point-max)) (insert "x\\n") (save-buffer)'
            ' (find-file (expand-file-name "other.org" steno-directory))'
            " (princ (list auto-revert-mode file-precious-flag))"
        )
        self.assertEqual(out, "(t t time)(nil nil)")
        self.assertNotEqual(os.stat(self.path).st_ino, inode)  # replaced, not rewritten

    JOURNALS = (
        "(setq steno-journals"
        ' \'(("work" . "journal-{year}.org") ("scratch" . "scratch-{year}.org")))'
    )
    WHEN = "(encode-time 0 5 9 4 1 2027)"

    def test_journals(self):
        self.emacs(
            f"{self.JOURNALS}"
            f' (steno-new-entry {self.WHEN}) (insert "Default") (save-buffer)'
            # From a buffer of the other journal, the default is still the first.
            f' (steno-new-entry {self.WHEN} "scratch") (insert "Named") (save-buffer)'
            f' (steno-new-todo {self.WHEN}) (insert "Todo") (save-buffer)'
        )
        head = HEADER + "* 2027-01 January\n** 2027-01-04 Monday\n"
        stamp = "[2027-01-04 Mon 09:05]\n"
        for name, entries in {
            "journal-2027.org": f"*** Default\n{stamp}*** TODO Todo\n",
            "scratch-2027.org": f"*** Named\n{stamp}",
        }.items():
            with open(os.path.join(self.dir, name)) as f:
                self.assertEqual(f.read(), head + entries)
        self.assertFalse(os.path.exists(self.path))  # steno-file-pattern is unused

    def test_journals_buffer_settings(self):
        out = self.emacs(
            f"{self.JOURNALS}"
            ' (dolist (name \'("journal-2027.org" "scratch-2027.org" "personal-2027.org"))'
            "  (find-file (expand-file-name name steno-directory))"
            "  (princ (list auto-revert-mode file-precious-flag)))"
        )
        self.assertEqual(out, "(t t)(t t)(nil nil)")

    def test_prefix_argument_asks_for_journal(self):
        out = self.emacs(
            f"{self.JOURNALS}"
            " (cl-letf (((symbol-function 'completing-read) (lambda (&rest _) \"scratch\")))"
            "  (call-interactively #'steno-open) (princ (buffer-name))"
            "  (let ((current-prefix-arg '(4)))"
            "   (call-interactively #'steno-open) (princ (buffer-name))))"
        )
        self.assertRegex(out, r"^journal-\d{4}\.orgscratch-\d{4}\.org$")

    def test_unknown_journal_is_refused(self):
        out = self.emacs(
            f"{self.JOURNALS}"
            ' (condition-case nil (steno-new-entry nil "nope") (user-error (princ "refused")))'
        )
        self.assertEqual(out, "refused")
        self.assertEqual(os.listdir(self.dir), [])

    def test_evil_starts_in_insert_state(self):
        for enabled, expected in (("t", "insert"), ("nil", "")):
            with self.subTest(evil=enabled):
                out = self.emacs(
                    f"(defvar evil-local-mode {enabled})"  # evil itself is not needed
                    " (defun evil-insert-state () (princ \"insert\"))"
                    f" (steno-new-entry {self.WHEN})"
                )
                self.assertEqual(out, expected)


if __name__ == "__main__":
    unittest.main()
