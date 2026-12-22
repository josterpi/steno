# journal

A phone-first web page for a personal [org-mode](https://orgmode.org) journal.

The org file is the only data store. Emacs can edit the same file, and a sync
tool such as Syncthing can carry it between devices; the app reads and parses
the file on every request and changes only the bytes it means to change.

It is built for one person, reached over a private network (for example
Tailscale). There is no login page; behind `tailscale serve` it can be limited
to named Tailscale users.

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
| `JOURNAL_ALLOWED_LOGINS` | | Tailscale logins allowed in, comma separated; everyone else gets 403. Only meaningful behind `tailscale serve` |
| `JOURNAL_HOST` | `127.0.0.1` | address to listen on |
| `JOURNAL_PORT` | `8765` | |

Writes are accepted only from the app's own origin. Journal text is always
rendered as text, never as HTML.

## Deploying with Docker and Tailscale

`compose.yaml` runs the app beside a Tailscale sidecar, which joins the tailnet
as its own machine and serves the app over HTTPS. No ports are published on
the host. HTTPS certificates must be enabled for the tailnet.

```sh
cp .env.example .env      # then fill it in
docker compose up -d --build
docker compose logs -f tailscale   # first run: open the login URL it prints
```

If the login URL times out, the sidecar restarts; use the newest URL in the log.
The page is then at `https://journal.<tailnet>.ts.net`.

- **Who gets in:** only the logins in `JOURNAL_ALLOWED_LOGINS`. `tailscale
  serve` identifies the user and passes the login to the app; it drops any
  such header sent by the client. Never publish the app's port or put other
  containers on its network, since they could then supply the header
  themselves. Processes on the Docker host can already reach it.
- **Key expiry:** the sidecar's node key expires like any other device's
  unless you disable expiry for it in the Tailscale admin console.
- **Data:** the journal folder is bind-mounted and written as
  `JOURNAL_UID:JOURNAL_GID`. The Tailscale identity and the recent entry IDs
  are in named volumes; `docker compose down -v` deletes them.

## Tests

```sh
uv run python -m unittest discover -s tests
JOURNAL_SAMPLE=~/path/to/a-journal.org uv run python -m unittest discover -s tests
```

The second form also checks that a real journal (copied to a temp
directory, never modified) round-trips byte for byte and that editing an
entry changes no other bytes.

## Status

Work in progress. See [SPEC.md](SPEC.md).

## License

[MIT](LICENSE)
