# Steno

A phone-first web page for an [org-mode](https://orgmode.org) journal.

The org file is the only data store. Emacs can edit the same file, and a sync
tool such as Syncthing can carry it between devices; the app reads and parses
the file on every request and changes only the bytes it means to change.

It is built for one person, reached over a private network (for example
Tailscale). There is no login page; behind `tailscale serve` it can be limited
to named Tailscale users.

## What it does

- **Journal:** the most recent days, oldest at the top and today at the
  bottom. The last 7 days with entries start unfolded. Tap a day to fold it, tap
  an entry to edit it in place.
- **+ Entry / + Todo:** a plain `<textarea>` (so swipe typing, dictation and
  autocorrect work), with the heading and timestamp already started. Lists
  continue on Enter, like Google Keep; Enter on an empty item ends the list.
- **Saving by itself:** when you leave the app, what you were writing is saved to
  the journal and the editor stays open; later saves update the same entry.
  **Done** saves and closes. **Discard** removes a new entry, or puts an edited
  one back as it was when you opened it. If a save fails, the text stays on the
  phone and is sent the next time the app is open. An entry with an empty heading
  cannot be saved, so it too waits on the phone.
- **Editor buttons:** ☑ makes the current line a `- [ ]` item (or starts a list
  below the heading); [🕒] inserts the date and time as an org timestamp.
- **Trailing spaces**, which phone keyboards tend to leave, are trimmed from
  every line of an entry when you save it in the editor.
- **TODO / DONE:** tap the keyword to toggle it. Marking done adds a
  `CLOSED: [...]` line, as Emacs does.
- **Checkboxes:** `- [ ]` items show as checkboxes. Tap one to save it as
  `- [X]`, or back; tap anywhere else in the entry to edit the text.
- **Links:** org links to web pages, `[[https://...][description]]`, show as their
  description. Tap one to open the page. Other org links, such as `file:`, show
  as written.
- **Sharing:** share a page to the installed app from another app on the phone,
  or with a bookmarklet on a computer. It opens as a new entry tagged `:read:`,
  with a link to the page, ready for a note. If you have unsaved text open, that
  stays, and the shared page is saved at once as an entry of its own.
- **Scrolling back** loads earlier days, continuing into last year's file.
  A month picker jumps to any month.
- **Open todos** from this year and last year, each linking to its day.

## Journal format

One file per year (`personal-2027.org`, ...):

```org
#+STARTUP: show2levels

* 2027-01 January
** 2027-01-04 Monday
Text under a day heading is kept and shown.
*** Coffee with Sam
[2027-01-04 Mon 08:14]
Body text, lists, anything.
**** Deeper headings belong to the entry
*** TODO Book the campsite
```

An entry is a level-3 heading and everything up to the next heading of
level 3 or higher. New entries go at the end of their day; missing month and
day headings are added in date order.

## Writing safely

- Everything outside the changed entry stays byte-for-byte the same,
  including line endings (LF, CRLF or CR, detected per file) and trailing
  whitespace.
- Edits name the entry by its original text. If it has changed since the
  page loaded, nothing is written and the page shows both versions.
- Writes hold a lock, go to a temp file in the same directory, are fsynced,
  then replace the original atomically, keeping its permissions. If the file
  changes underneath (Emacs, Syncthing), the write starts over.
- Each new entry carries a client-generated ID, remembered across restarts,
  so a retried save never adds it twice. If the ID comes back with other text
  (the same draft open in two tabs), nothing is written and the page shows both.

## Running it

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
./scripts/dev.sh          # fictional sample journal in dev-data/, on 127.0.0.1:8765
```

`dev.sh` generates two years of made-up entries on first run. To reach it
from a phone on your private network, set `STENO_HOST` to this machine's
address on that network, e.g. `STENO_HOST=100.x.y.z ./scripts/dev.sh`.

Against your own journal:

```sh
STENO_DIR=~/path/to/journal uv run steno
```

| Variable | Default | |
|---|---|---|
| `STENO_DIR` | (required) | directory holding the yearly files |
| `STENO_PATTERN` | `personal-{year}.org` | file name pattern |
| `STENO_STATE_DIR` | `~/.local/state/steno` | write lock and recent entry IDs; keep it outside any synced folder |
| `STENO_ORIGINS` | | extra origins allowed to write, comma separated, e.g. `https://host.example.ts.net` behind a proxy |
| `STENO_ALLOWED_LOGINS` | | Tailscale logins allowed in, comma separated; everyone else gets 403. Only meaningful behind `tailscale serve` |
| `STENO_NAME` | `Steno` | page title and name of the installed app |
| `STENO_HOST` | `127.0.0.1` | address to listen on |
| `STENO_PORT` | `8765` | |

Writes are accepted only from the app's own origin. Journal text is always
rendered as text, never as HTML.

## Setting up Emacs

[`emacs/steno.el`](emacs/steno.el) adds entries in the same format and place as
the app, and makes journal buffers safe to share with it. It needs Emacs 28.1
or later and no other packages.

```elisp
(add-to-list 'load-path "~/path/to/steno/emacs")
(require 'steno)
(setq steno-directory "~/org")                       ; as STENO_DIR
(setq steno-file-pattern "personal-{year}.org")      ; as STENO_PATTERN
(add-hook 'org-mode-hook #'steno-setup-buffer)

(global-set-key (kbd "C-c j") #'steno-new-entry)
(global-set-key (kbd "C-c t") #'steno-new-todo)
(global-set-key (kbd "C-c J") #'steno-open)
```

Or with use-package:

```elisp
(use-package steno
  :ensure nil                           ; not on ELPA; :vc installs it
  :vc (:url "https://github.com/josterpi/steno" :lisp-dir "emacs" :rev :newest)
  :custom
  (steno-directory org-directory)
  (steno-journals '(("work"    . "journal-{year}.org")
                    ("scratch" . "scratch-{year}.org")))
  :hook (org-mode . steno-setup-buffer)
  :bind (("C-c j" . steno-new-entry)
         ("C-c t" . steno-new-todo)
         ("C-c J" . steno-open)
         ("C-c s" . my/scratch-new-entry)))

(defun my/scratch-new-entry ()
  "Start an entry at the end of today in the scratch journal."
  (interactive)
  (steno-new-entry nil "scratch"))
```

`steno-new-entry` and `steno-new-todo` work from any buffer. They open this
year's file, add today's month and day headings if they are missing, and leave
the cursor on the new heading. Save as usual with `C-x C-s`. With evil-mode,
they start in insert state.

For more than one journal, set `steno-journals` instead of
`steno-file-pattern`. The commands use the first journal; `C-u` before one asks
which to use, or a journal can have its own key:

```elisp
(setq steno-journals '(("work"    . "journal-{year}.org")
                       ("scratch" . "scratch-{year}.org")))

(defun my/scratch-new-entry ()
  (interactive)
  (steno-new-entry nil "scratch"))
(global-set-key (kbd "C-c s") #'my/scratch-new-entry)
```

`steno-setup-buffer` changes three settings, in journal buffers only:

- `auto-revert-mode` shows entries added from the phone.
- `file-precious-flag` makes Emacs save by replacing the file in one step, so
  the app and Syncthing never read a half-written journal.
- `org-log-done` adds a `CLOSED: [...]` line when a TODO is done, as the app
  does.

Some things to know:

- **Save often.** Emacs does not refresh a buffer that has unsaved edits. If it
  says the file *has changed since visited or saved*, answer no: saving anyway
  overwrites what the phone added. `M-x ediff-current-file` shows both versions.
- **TODO keywords:** the app knows only `TODO` and `DONE`. Others, such as
  `WAITING`, are shown as part of the heading.
- **Capture:** org's `file+datetree` target nests days one level deeper, under
  a year heading, so the app does not see those entries. Use the commands above.

These are optional, but suit a journal of prose:

```elisp
(add-hook 'org-mode-hook #'visual-line-mode)         ; wrap long lines
(setq org-startup-indented t)                        ; indent by level, on screen only
(setq org-hide-emphasis-markers t)                   ; hide the marks in *bold* and /italic/
```

## Deploying with Docker and Tailscale

`compose.yaml` runs the app beside a Tailscale sidecar, which joins the tailnet
as its own machine and serves the app over HTTPS. Each journal is a separate
instance with its own settings file, containers, state and tailnet name. No
ports are published on the host. HTTPS certificates must be enabled for the
tailnet.

```sh
mkdir -p instances
cp instance.env.example instances/scratch.env      # then fill it in
docker compose --env-file instances/scratch.env up -d --build
docker compose --env-file instances/scratch.env logs -f tailscale   # first run: open the login URL
```

If the login URL times out, the sidecar restarts; use the newest URL in the log.
The page is then at `https://scratch.<tailnet>.ts.net`.

To install it on a phone, open that address in Chrome and choose *Add to Home
screen*, then *Install*. The installed app also opens without a connection:
the journal is not shown, but new entries can be written, and are sent once it
is back. Only the page is stored for this, never journal text (apart from
unsaved text).

The installed app is also in Android's share sheet. If it is missing after an
update, reinstall the app, but first save any draft and let unsent entries go
through. On a computer, a bookmark with this address shares the current page
(put in your own host):

```
javascript:(()=>{open('https://HOST/?'+new URLSearchParams({title:document.title,url:location.href}))})()
```

For another journal, add another file in `instances/` with a different
`COMPOSE_PROJECT_NAME` and its own `STENO_DIR` and `STENO_PATTERN`, and run the
same commands with it.

- **Who gets in:** only the logins in `STENO_ALLOWED_LOGINS`. `tailscale
  serve` identifies the user and passes the login to the app; it drops any
  such header sent by the client. Never publish the app's port or put other
  containers on its network, since they could then supply the header
  themselves. Processes on the Docker host can already reach it.
- **Key expiry:** the sidecar's node key expires like any other device's
  unless you disable expiry for it in the Tailscale admin console.
- **Data:** the journal folder is bind-mounted and written as
  `STENO_UID:STENO_GID`. The Tailscale identity and the recent entry IDs
  are in named volumes; `docker compose ... down -v` deletes them.

## Tests

```sh
uv run python -m unittest discover -s tests
STENO_SAMPLE=~/path/to/a-journal.org uv run python -m unittest discover -s tests
```

The second form also checks that a real journal (copied to a temp
directory, never modified) round-trips byte for byte and that editing an
entry changes no other bytes. The tests of `steno.el` are skipped if Emacs is not
installed, and those of `share.js` if Node is not.

## Status

Work in progress. See [SPEC.md](SPEC.md).

## License

[MIT](LICENSE)
