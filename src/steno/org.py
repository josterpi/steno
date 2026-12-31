"""Read and change an org-mode journal without disturbing any byte outside the change.

The file is cut into blocks. A block starts at a heading of level 1, 2 or 3 and
runs up to the next heading of level 1, 2 or 3; the first block is whatever
comes before the first such heading (the file header). Deeper headings stay
inside the block they appear in. Joining the blocks gives back the file exactly,
so a change rewrites only the blocks it touches.

Lines are split on the file's own line ending (detected per file: this journal
uses a bare CR, other files use LF or CRLF), the way Emacs reads them.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import logging
import os
import re
import stat
import tempfile
import time
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

_HEADING = re.compile(r"(\*+) ")
_MONTH = re.compile(r"\* (\d{4}-\d{2})(?![\d-])")
_DAY = re.compile(r"\*\* (\d{4}-\d{2}-\d{2})(?![\d-])")
_KEYWORD = re.compile(r"(\*+ )(TODO|DONE)(?=[ \t]|$)")
_PLANNING = re.compile(r"[ \t]*(CLOSED|SCHEDULED|DEADLINE):")
_CLOSED = re.compile(r"CLOSED:[ \t]*\[[^\]\n]*\][ \t]*")
_ENTRY_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")

ID_RETENTION_SECONDS = 30 * 24 * 3600


class EntryError(ValueError):
    """The entry text is not acceptable. The message is meant for the user."""


class Conflict(Exception):
    """The entry to change is no longer in the file as the client last saw it."""


class Busy(Exception):
    """The file kept changing underneath us while saving."""


# --- Text helpers ------------------------------------------------------------


def detect_newline(text: str, default: str = "\n") -> str:
    crlf = text.count("\r\n")
    cr = text.count("\r") - crlf
    lf = text.count("\n") - crlf
    best = max(lf, crlf, cr)
    if best == 0:
        return default
    return "\n" if lf == best else "\r\n" if crlf == best else "\r"


def split_lines(text: str, newline: str) -> list[str]:
    """Split keeping each line's terminator; the last line may have none."""
    parts = text.split(newline)
    lines = [p + newline for p in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def heading_level(line: str) -> int:
    m = _HEADING.match(line)
    return len(m.group(1)) if m else 0


def org_timestamp(t: dt.datetime) -> str:
    """Inactive org timestamp, e.g. [2027-01-04 Mon 08:14]."""
    return f"[{t:%Y-%m-%d} {WEEKDAYS[t.weekday()][:3]} {t:%H:%M}]"


def entry_template(now: dt.datetime, todo: bool = False) -> tuple[str, int]:
    """Starting text for + Entry / + Todo, and where the cursor goes."""
    if todo:
        return "*** TODO \n", len("*** TODO ")
    return f"*** \n{org_timestamp(now)}\n", len("*** ")


def prepare_entry(text: str, newline: str, new: bool = False) -> str:
    """Check entry text from the client and convert it to the file's line ending.

    Raises EntryError with a message for the user if the text is not one entry.
    """
    if not isinstance(text, str):
        raise EntryError("The entry text is missing.")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    if new:
        while len(lines) > 1 and not lines[-1].strip():
            lines.pop()
    if not lines or heading_level(lines[0]) != 3:
        raise EntryError('An entry must start with a level-3 heading: three stars and a space ("*** ").')
    for number, line in enumerate(lines[1:], start=2):
        level = heading_level(line)
        if level in (1, 2):
            raise EntryError(
                f"Line {number} is a level-{level} heading. Only month and day headings "
                "can be level 1 or 2; use four or more stars for a sub-heading."
            )
        if level == 3:
            raise EntryError(
                f"Line {number} starts a second level-3 heading. Save it as a separate "
                "entry, or use four stars to make it a sub-heading."
            )
    if new:
        title = re.sub(r"^(TODO|DONE)(?=[ \t]|$)", "", lines[0][4:]).strip()
        if not title:
            raise EntryError("The heading is empty.")
    return newline.join(lines) + newline


def toggle_todo(text: str, now: dt.datetime) -> str:
    """TODO -> DONE adds a CLOSED line; DONE -> TODO removes it. Text uses \\n."""
    lines = text.split("\n")
    m = _KEYWORD.match(lines[0])
    if not m:
        raise EntryError("This entry is not a TODO or DONE item.")
    rest = lines[0][m.end():]
    has_planning = len(lines) > 1 and _PLANNING.match(lines[1])
    if m.group(2) == "TODO":
        lines[0] = m.group(1) + "DONE" + rest
        closed = f"CLOSED: {org_timestamp(now)}"
        if has_planning and "CLOSED:" not in lines[1]:
            indent = lines[1][: len(lines[1]) - len(lines[1].lstrip())]
            lines[1] = f"{indent}{closed} {lines[1].lstrip()}"
        elif not has_planning:
            lines.insert(1, closed)
    else:
        lines[0] = m.group(1) + "TODO" + rest
        if has_planning:
            remaining = _CLOSED.sub("", lines[1])
            if remaining.strip():
                lines[1] = remaining
            else:
                del lines[1]
    return "\n".join(lines)


# --- Document ----------------------------------------------------------------


@dataclass
class Block:
    lines: list[str]
    level: int = 0  # 0 for the header block before the first heading
    kind: str = "header"  # header, month, day, entry, other
    key: str | None = None  # "YYYY-MM" for months, "YYYY-MM-DD" for days

    @classmethod
    def from_heading(cls, line: str) -> Block:
        level = heading_level(line)
        kind, key = "other", None
        if level == 1 and (m := _MONTH.match(line)):
            kind, key = "month", m.group(1)
        elif level == 2 and (m := _DAY.match(line)):
            kind, key = "day", m.group(1)
        elif level == 3:
            kind = "entry"
        return cls([line], level, kind, key)


@dataclass
class DayRef:
    key: str
    index: int  # block index of the day heading
    entries: list[int] = field(default_factory=list)  # block indexes


class Document:
    def __init__(self, text: str, default_newline: str = "\n"):
        self.newline = detect_newline(text, default_newline)
        self.blocks: list[Block] = [Block([])]
        for line in split_lines(text, self.newline):
            if 1 <= heading_level(line) <= 3:
                self.blocks.append(Block.from_heading(line))
            else:
                self.blocks[-1].lines.append(line)

    def text(self) -> str:
        return "".join(line for block in self.blocks for line in block.lines)

    def block_text(self, index: int) -> str:
        """A block as the client sees it: always \\n line endings."""
        text = "".join(self.blocks[index].lines)
        return text if self.newline == "\n" else text.replace(self.newline, "\n")

    def day_pre_text(self, day: DayRef) -> str:
        """Text under a day heading before its first entry."""
        lines = self.blocks[day.index].lines[1:]
        return "".join(lines).replace(self.newline, "\n")

    def days(self) -> list[DayRef]:
        """Date-headed days in file order. Entries under other level-2
        headings (such as "2026-01 Undated") are not listed."""
        out: list[DayRef] = []
        current = None
        for i, block in enumerate(self.blocks):
            if block.level in (1, 2):
                current = None
                if block.kind == "day":
                    current = DayRef(block.key, i)
                    out.append(current)
            elif block.kind == "entry" and current is not None:
                current.entries.append(i)
        return out

    def find_entry(self, day: str, original: str, occurrence: int) -> int:
        matches = [
            i
            for ref in self.days()
            if ref.key == day
            for i in ref.entries
            if self.block_text(i) == original
        ]
        if not isinstance(occurrence, int) or not 0 <= occurrence < len(matches):
            raise Conflict(day)
        return matches[occurrence]

    def has_entry(self, day: str, text: str) -> bool:
        return any(
            self.block_text(i) == text for ref in self.days() if ref.key == day for i in ref.entries
        )

    def entry_at(self, index: int) -> dict:
        """An entry as the client names it: its text, and its position among
        identical entries of its day."""
        text = self.block_text(index)
        ref = next(ref for ref in self.days() if index in ref.entries)
        before = [i for r in self.days() if r.key == ref.key for i in r.entries if i < index]
        return {"text": text, "occurrence": sum(self.block_text(i) == text for i in before)}

    # -- changes --

    def add_entry(self, date: dt.date, text: str) -> int:
        """Append an entry to the end of its day, adding month and day headings
        in date order if they are missing. Returns the new block's index."""
        lines = split_lines(prepare_entry(text, self.newline, new=True), self.newline)
        key = date.isoformat()
        existing = [i for i, b in enumerate(self.blocks) if b.kind == "day" and b.key == key]
        day = existing[-1] if existing else self._insert_day(date)
        position = self._section_end(day)
        self._insert(position, Block(lines, 3, "entry"))
        return position

    def replace_entry(self, day: str, original: str, occurrence: int, new_text: str) -> int:
        index = self.find_entry(day, original, occurrence)
        text = prepare_entry(new_text, self.newline)
        if not self.blocks[index].lines[-1].endswith(self.newline):
            text = text[: -len(self.newline)]  # it was the file's last line, unterminated
        self.blocks[index] = Block(split_lines(text, self.newline), 3, "entry")
        return index

    def delete_entry(self, day: str, original: str, occurrence: int) -> None:
        del self.blocks[self.find_entry(day, original, occurrence)]

    def toggle(self, day: str, original: str, occurrence: int, now: dt.datetime) -> int:
        self.find_entry(day, original, occurrence)
        return self.replace_entry(day, original, occurrence, toggle_todo(original, now))

    def _section_end(self, index: int) -> int:
        level = self.blocks[index].level
        for j in range(index + 1, len(self.blocks)):
            if 1 <= self.blocks[j].level <= level:
                return j
        return len(self.blocks)

    def _insert(self, position: int, block: Block) -> None:
        # The line before the insertion point must be terminated, or the new
        # heading would join it. Only an unterminated last line of the file
        # can need this.
        for j in range(position - 1, -1, -1):
            if self.blocks[j].lines:
                last = self.blocks[j].lines[-1]
                if not last.endswith(self.newline):
                    self.blocks[j].lines[-1] = last + self.newline
                break
        self.blocks.insert(position, block)

    def _insert_day(self, date: dt.date) -> int:
        key, month_key = date.isoformat(), f"{date:%Y-%m}"
        months = [i for i, b in enumerate(self.blocks) if b.kind == "month" and b.key == month_key]
        month = months[-1] if months else self._insert_month(date)
        end = self._section_end(month)
        position = next(
            (j for j in range(month + 1, end)
             if self.blocks[j].kind == "day" and self.blocks[j].key > key),
            end,
        )
        heading = f"** {key} {WEEKDAYS[date.weekday()]}{self.newline}"
        self._insert(position, Block([heading], 2, "day", key))
        return position

    def _insert_month(self, date: dt.date) -> int:
        key = f"{date:%Y-%m}"
        position = next(
            (j for j, b in enumerate(self.blocks) if b.kind == "month" and b.key > key),
            len(self.blocks),
        )
        heading = f"* {key} {MONTHS[date.month - 1]}{self.newline}"
        self._insert(position, Block([heading], 1, "month", key))
        return position


# --- Files -------------------------------------------------------------------


def _decode(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def _encode(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


def atomic_write(path: str, data: bytes, like: os.stat_result | None, mode: int = 0o644) -> None:
    """Write via a temp file in the same directory, fsync, then os.replace.

    Keeps the permissions (and, where allowed, owner) of the file it replaces.
    The temp name ends in "~", which the Syncthing folder already ignores.
    """
    directory, name = os.path.split(path)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=f".{name}.", suffix=".tmp~")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if like is not None:
            os.chmod(tmp, stat.S_IMODE(like.st_mode))
            if (like.st_uid, like.st_gid) != (os.getuid(), os.getgid()):
                with contextlib.suppress(PermissionError):
                    os.chown(tmp, like.st_uid, like.st_gid)
        else:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def _digest(text: str) -> str:
    """Tells whether two texts are the same, without keeping the text."""
    return hashlib.sha256(_encode(text)).hexdigest()


def _same_file_state(path: str, before: os.stat_result | None) -> bool:
    try:
        now = os.stat(path)
    except FileNotFoundError:
        return before is None
    if before is None:
        return False
    return (now.st_ino, now.st_size, now.st_mtime_ns) == (
        before.st_ino, before.st_size, before.st_mtime_ns,
    )


class Journal:
    """Yearly journal files in one directory, plus the app's own state.

    state_dir holds the write lock and the recent entry IDs. Keep it outside
    the Syncthing folder.
    """

    def __init__(
        self,
        directory: str,
        state_dir: str,
        pattern: str = "personal-{year}.org",
        header: str = "#+STARTUP: show2levels\n\n",
        new_file_newline: str = "\n",
        new_file_mode: int = 0o644,
    ):
        self.directory = directory
        self.state_dir = state_dir
        self.pattern = pattern
        self.header = header
        self.new_file_newline = new_file_newline
        self.new_file_mode = new_file_mode
        os.makedirs(state_dir, exist_ok=True)

    def path(self, year: int) -> str:
        # Resolve symlinks so a write replaces the target, not the link.
        return os.path.realpath(os.path.join(self.directory, self.pattern.format(year=year)))

    def years(self) -> list[int]:
        """Years that have a journal file, oldest first."""
        name = re.compile(re.escape(self.pattern).replace(re.escape("{year}"), r"(\d{4})"))
        try:
            names = os.listdir(self.directory)
        except FileNotFoundError:
            return []
        return sorted(int(m.group(1)) for n in names if (m := name.fullmatch(n)))

    def conflict_files(self) -> list[str]:
        """Syncthing conflict copies of journal files, e.g.
        personal-2027.sync-conflict-20270104-101010-ABCDEFG.org. Not resolved here."""
        stem, dot, ext = self.pattern.rpartition(".")
        if not dot:
            stem, ext = self.pattern, ""
        name = re.compile(
            re.escape(stem).replace(re.escape("{year}"), r"\d{4}")
            + r"\.sync-conflict-[^/]+"
            + (re.escape("." + ext) if ext else "")
        )
        try:
            names = os.listdir(self.directory)
        except FileNotFoundError:
            return []
        return sorted(n for n in names if name.fullmatch(n))

    def read(self, year: int) -> Document | None:
        try:
            with open(self.path(year), "rb") as f:
                return Document(_decode(f.read()), self.new_file_newline)
        except FileNotFoundError:
            return None

    # -- writes --

    def create_entry(self, entry_id: str, date: dt.date, text: str) -> str:
        """Add an entry. Returns "created", or "duplicate" if this entry ID
        was already saved (a retry). Raises Conflict if the ID was saved with
        other text, or discarded: this text is not in the journal."""
        if not isinstance(entry_id, str) or not _ENTRY_ID.fullmatch(entry_id):
            raise EntryError("The entry ID is missing or malformed.")
        normalized = prepare_entry(text, "\n", new=True)
        day = date.isoformat()
        with self._locked():
            ids = self._load_ids()
            record = ids.get(entry_id)
            if record and record["state"] == "discarded":
                raise Conflict(day)
            if record and record["state"] == "done":
                # Records from before digests were kept have none.
                if record.get("digest", _digest(normalized)) != _digest(normalized):
                    raise Conflict(day)
                return "duplicate"
            if record is None:
                # Remember the ID before writing. If we die between writing the
                # journal and marking the ID done, a retry finds the entry
                # already in its day and does not add it twice.
                ids[entry_id] = {"state": "pending", "day": day, "text": normalized, "t": time.time()}
                self._save_ids(ids)

            def change(doc: Document) -> str:
                if record is not None and doc.has_entry(day, normalized):
                    return "duplicate"
                if record is not None and doc.has_entry(record["day"], record["text"]):
                    raise Conflict(day)
                doc.add_entry(date, text)
                return "created"

            result = self._modify(date.year, change, create=True)
            ids[entry_id] = {"state": "done", "digest": _digest(normalized), "t": time.time()}
            self._save_ids(ids)
            return result

    def discard_entry(self, entry_id: str, date: dt.date, original: str | None, occurrence: int) -> None:
        """Remove an entry the client created and no longer wants. Its ID is
        remembered, so that a late retry does not bring it back.

        Without `original`, the client does not know if its create arrived:
        remove what was saved under the ID, if anything was.
        """
        if not isinstance(entry_id, str) or not _ENTRY_ID.fullmatch(entry_id):
            raise EntryError("The entry ID is missing or malformed.")
        day = date.isoformat()
        with self._locked():
            ids = self._load_ids()
            record = ids.get(entry_id)
            if record and record["state"] == "discarded":
                return

            def change(doc: Document) -> None:
                if original is not None:
                    return doc.delete_entry(day, original, occurrence)
                saved = [
                    e for i in (i for ref in doc.days() if ref.key == day for i in ref.entries)
                    if _digest((e := doc.entry_at(i))["text"])
                    == (record.get("digest") or _digest(record.get("text", "")))
                ]
                if saved:
                    doc.delete_entry(day, saved[-1]["text"], saved[-1]["occurrence"])
                elif record["state"] == "done":
                    raise Conflict(day)

            if original is not None or record is not None:
                try:
                    self._modify(date.year, change)
                except FileNotFoundError:
                    raise Conflict(day) from None
            ids[entry_id] = {"state": "discarded", "t": time.time()}
            self._save_ids(ids)

    def edit_entry(self, date: dt.date, original: str, occurrence: int, new_text: str) -> dict:
        """Replace an entry. Returns it as saved: {text, occurrence}."""
        prepare_entry(new_text, "\n")  # reject bad text before taking the lock
        day = date.isoformat()
        with self._locked():
            try:
                return self._modify(
                    date.year,
                    lambda doc: doc.entry_at(doc.replace_entry(day, original, occurrence, new_text)),
                )
            except FileNotFoundError:
                raise Conflict(day) from None

    def toggle_todo(self, date: dt.date, original: str, occurrence: int, now: dt.datetime) -> None:
        day = date.isoformat()
        with self._locked():
            try:
                self._modify(date.year, lambda doc: doc.toggle(day, original, occurrence, now))
            except FileNotFoundError:
                raise Conflict(day) from None

    def _modify(self, year: int, change, create: bool = False):
        """Read the file, apply change(doc), write the result atomically.

        Call with the lock held. Emacs and Syncthing do not take our lock, so
        if the file changed between our read and our write, start over.
        """
        path = self.path(year)
        for _ in range(5):
            try:
                with open(path, "rb") as f:
                    before = os.fstat(f.fileno())
                    data = f.read()
            except FileNotFoundError:
                if not create:
                    raise
                before, data = None, None
            if data is None:
                text = self.header.replace("\n", self.new_file_newline)
            else:
                text = _decode(data)
            doc = Document(text, self.new_file_newline)
            result = change(doc)
            out = _encode(doc.text())
            if out == data:
                return result
            if not _same_file_state(path, before):
                continue
            atomic_write(path, out, before, self.new_file_mode)
            return result
        raise Busy("The journal file kept changing while saving. Try again.")

    @contextlib.contextmanager
    def _locked(self):
        # Created here too, not only at startup, in case it was removed while running.
        os.makedirs(self.state_dir, exist_ok=True)
        with open(os.path.join(self.state_dir, "write.lock"), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    # -- recent entry IDs --

    def _ids_path(self) -> str:
        return os.path.join(self.state_dir, "recent-ids.json")

    def _load_ids(self) -> dict:
        try:
            with open(self._ids_path(), "rb") as f:
                ids = json.loads(f.read())
        except FileNotFoundError:
            return {}
        except ValueError:
            log.exception("recent-ids.json is unreadable; starting a fresh list")
            return {}
        cutoff = time.time() - ID_RETENTION_SECONDS
        return {k: v for k, v in ids.items() if v.get("t", 0) >= cutoff}

    def _save_ids(self, ids: dict) -> None:
        atomic_write(self._ids_path(), json.dumps(ids).encode(), None, 0o600)
