# Steno: v1 spec

A phone-first web page for an org-mode journal. One user, reached over
Tailscale. The org file is the only data store. Emacs edits the same file, and
Syncthing syncs it between devices.

## Before writing code

1. Ask Jeremy where the existing work journal (`journal-2026.org`) and the
   Syncthing folder are. Read the work journal, but never write to it.
2. Learn the real format from it: heading levels, date format, how entry
   timestamps are written, TODO keywords, blank-line habits, file header.
   **Where the file and this spec disagree, the file wins.**
3. Show Jeremy a sample of what "+ Entry" and "+ Todo" will write, and get his OK.
4. Develop and test against copies only.

## Expected format (verify in step 2)

```
* 2027-01 January
** 2027-01-01 Friday
*** 08:14 An entry
Body text, lists, anything.
*** TODO A todo
```

- Yearly files: `personal-2027.org`, `personal-2028.org`, and so on.
- An **entry** is a level-3 heading plus everything up to the next heading of
  level 3 or higher in the outline. Deeper headings belong to the entry.
- Text directly under a day heading, before its first entry, must be shown and
  preserved.

## Stack

- Python and Flask. Keep other dependencies to what is strictly needed.
- Vanilla HTML, CSS and JS. No framework, npm or build step.
- No CodeMirror. Editing uses a plain `<textarea>` so that swipe typing,
  dictation and autocorrect work natively.
- No database, index or cache. Read and parse the file on each request. Expect
  about 7,000 lines by year end.

## Screens

**Journal (home)**
- Loads the 7 most recent days that have entries, plus today, all expanded.
  Days loaded by scrolling back are folded.
- Oldest at the top, today at the bottom, scrolled to the bottom on open.
- Scrolling up loads earlier days without moving the reader's position. It
  continues into the previous year's file.
- A month picker jumps to any month.
- Tap a day to fold or unfold it. Tap an entry to edit it in place.
- Tap a `TODO` keyword to make it `DONE`, and again to reverse it.
- `- [ ]` list items show as checkboxes. Tapping one saves it as `- [X]`, or
  back; tapping elsewhere in the entry edits it.
- Org links (`[[address]]`, `[[address][description]]`) to `http:` and `https:`
  addresses show as links. Tapping one opens it in a new tab, not the editor.
  Other org links show as written.
- The editor has buttons to add a checkbox and an org timestamp.
- **+ Entry** and **+ Todo** are fixed at the bottom, within thumb reach. Each
  opens a textarea with the heading already started and the cursor in place.

**Sharing**
- The manifest's share target and a bookmarklet both open `/?title=&text=&url=`.
- A share opens as an unsaved new entry: the title as the heading, tagged
  `:read:`, then the timestamp and an org link, with the cursor below, ready for
  a note.
- A share never replaces unsaved text. If there is some, it stays in the editor
  and the share is saved at once through the outbox.
- Shared text is untrusted. It must not be able to add headings or break the
  link, and only `http:` and `https:` addresses become links.

**Open todos**
- Every open todo from the current and previous year's files, each linking to
  its day.

## Writing to the file

This is the part that must be right. A bug here loses journal entries.

- **Create:** the client sends its local date and time. The server adds the
  year file, month heading and day heading if they are missing, in date order,
  and appends the entry to the end of that day.
- **Edit:** the client sends the day, the entry's original text, its position
  among identical entries, and the new text. The server re-reads the file and
  finds the original. If it is not there, return 409 and change nothing. The
  client then shows the current version beside the unsaved text.
- An edited entry must still start with one level-3 heading and contain no
  level-1 or level-2 headings. Otherwise reject it with a clear message.
- The editor trims spaces and tabs from the ends of lines when saving. Ticking a
  checkbox or toggling a TODO does not.
- Everything outside the entry stays byte-for-byte the same, including line
  endings and trailing whitespace.
- Hold a lock across read, change and write. Write a temp file in the same
  directory, fsync it, then `os.replace`. Preserve file permissions.
- If a `*.sync-conflict-*` file exists for a journal, show a banner naming it.
  Do not try to resolve it.

## Bad connections

- Keep unsaved text in `localStorage` as it is typed. Clear it only after the
  server confirms the save.
- When the app goes to the background, save unsaved text to the journal and keep
  the editor open. The first save creates the entry; later ones edit it. An
  untouched new entry is not saved.
- The answer to a save can be lost when the app closes. The client remembers the
  texts it sent, so that it recognizes its own entry and does not report a conflict.
- Discard undoes everything done in the editor, saved or not. The ID of a removed
  entry is remembered, so that a late retry does not bring it back.
- Retry failed saves automatically. Show saving, saved or not saved at all times.
- Give each new entry a client-generated ID, and have the server remember recent
  IDs across restarts, so that a retry never creates a duplicate. Do not write
  the IDs into the org file.
- A retried entry keeps the time it was written, not the time it was sent.
- The installed app opens with no connection, so that new entries can be written.
  The journal itself is not stored on the phone.

## Deployment

- Docker Compose: the app, plus a Tailscale sidecar that is its own machine on
  the tailnet. No published ports.
- One instance per journal, each with its own containers, state and tailnet name.
  The personal journal is the instance `scratch`. There is no switching between
  journals inside the app.
- Exposed to the tailnet over HTTPS with `tailscale serve`. Never use Funnel.
- No login page; Tailscale is the access control. Only the configured Tailscale
  login is let in. Reject writes whose `Origin` is not
  the app's own address.
- Render journal text as text, never as HTML.
- Include a web manifest so it can be added to the phone's home screen.
- Journal directory, filename pattern and state directory are configuration.

`emacs/steno.el` sets up Emacs: open buffers pick up the app's changes, saves are
atomic, and new entries are written exactly as the app writes them.

## Tests

- Loading a copy of the real work journal and reassembling it gives identical bytes.
- First entry of a new day, month and year; an entry arriving late for an earlier day.
- Editing one entry changes no other bytes.
- A stale edit returns 409 and leaves the file untouched.
- Two identical entries on one day: the right one is edited.
- A retried create produces one entry. A reused ID with other text returns 409.
- Simultaneous writes both survive.

## Build order

1. Parser and writer with the tests above. No web code yet.
2. Journal view and + Entry. Jeremy tries it on his phone, including swipe and
   dictation, before more is built.
3. + Todo, editing, TODO toggle.
4. Scroll-back, month picker, open todos.
5. Drafts and retry, conflict banner.
6. Docker and `tailscale serve`. Switch to the real personal journal only now.

## Not in v1

Search (next after v1), agenda, tags, scheduling, attachments, org markup
rendering, multiple users, the work journal.
