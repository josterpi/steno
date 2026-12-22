# journal

A phone-first web page for a personal [org-mode](https://orgmode.org) journal.

The org file is the only data store. Emacs can edit the same file, and a sync
tool such as Syncthing can carry it between devices; the app reads and parses
the file on every request and changes only the bytes it means to change.

It is built for one person, reached over a private network (for example
Tailscale). There is no login.

## What it does

- **Journal:** the most recent days, oldest at the top and today at the
  bottom. Tap a day to fold it, tap an entry to edit it in place.
- **+ Entry / + Todo:** a plain `<textarea>` (so swipe typing, dictation and
  autocorrect work), with the heading and timestamp already started. Lists
  continue on Enter, like Google Keep; Enter on an empty item ends the list.
- **TODO / DONE:** tap the keyword to toggle it. Marking done adds a
  `CLOSED: [...]` line, as Emacs does.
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
  so a retried save never adds it twice.

## Running it

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
./scripts/dev.sh          # fictional sample journal in dev-data/, on 127.0.0.1:8765
```

`dev.sh` generates two years of made-up entries on first run. To reach it
from a phone on your private network, set `JOURNAL_HOST` to this machine's
address on that network, e.g. `JOURNAL_HOST=100.x.y.z ./scripts/dev.sh`.

Against your own journal:

```sh
JOURNAL_DIR=~/path/to/journal uv run journal
```

| Variable | Default | |
|---|---|---|
| `JOURNAL_DIR` | (required) | directory holding the yearly files |
| `JOURNAL_PATTERN` | `personal-{year}.org` | file name pattern |
| `JOURNAL_STATE_DIR` | `~/.local/state/journal` | write lock and recent entry IDs; keep it outside any synced folder |
| `JOURNAL_ORIGINS` | | extra origins allowed to write, comma separated, e.g. `https://host.example.ts.net` behind a proxy |
| `JOURNAL_HOST` | `127.0.0.1` | address to listen on |
| `JOURNAL_PORT` | `8765` | |

Writes are accepted only from the app's own origin. Journal text is always
rendered as text, never as HTML.

## Tests

```sh
uv run python -m unittest discover -s tests
JOURNAL_SAMPLE=~/path/to/a-journal.org uv run python -m unittest discover -s tests
```

The second form also checks that a real journal (copied to a temp
directory, never modified) round-trips byte for byte and that editing an
entry changes no other bytes.

## Status

Work in progress. Still to come: drafts kept in the browser and automatic
retries, a banner for Syncthing conflict files, and a deployment story
(systemd behind `tailscale serve`). See [SPEC.md](SPEC.md).

## License

[MIT](LICENSE)
