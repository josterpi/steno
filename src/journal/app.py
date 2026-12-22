"""The journal web app: a JSON API over journal.org plus one static page.

Configuration comes from environment variables:

  JOURNAL_DIR        directory holding the yearly journal files (required)
  JOURNAL_PATTERN    file name pattern, default personal-{year}.org
  JOURNAL_STATE_DIR  lock and recent entry IDs; keep it outside the Syncthing
                     folder. Default ~/.local/state/journal
  JOURNAL_ORIGINS    extra allowed origins for writes, comma separated, e.g.
                     https://host.tailnet.ts.net (needed behind a proxy that
                     rewrites the Host header)
  JOURNAL_HOST       default 127.0.0.1
  JOURNAL_PORT       default 8765
"""

from __future__ import annotations

import datetime as dt
import os
from urllib.parse import urlsplit

from flask import Flask, abort, jsonify, request, send_from_directory

from .org import Busy, Conflict, Document, EntryError, Journal

RECENT_DAYS = 7


def day_payloads(doc: Document | None) -> dict[str, dict]:
    """Days by key, in file order. A date with two headings becomes one day,
    with entries in file order, so occurrence counts match Document.find_entry."""
    days: dict[str, dict] = {}
    if doc is None:
        return days
    for ref in doc.days():
        day = days.setdefault(ref.key, {"key": ref.key, "pre_text": "", "entries": []})
        day["pre_text"] += doc.day_pre_text(ref)
        seen: dict[str, int] = {}
        for e in day["entries"]:
            seen[e["text"]] = seen.get(e["text"], 0) + 1
        for i in ref.entries:
            text = doc.block_text(i)
            day["entries"].append({"text": text, "occurrence": seen.get(text, 0)})
            seen[text] = seen.get(text, 0) + 1
    return days


def empty_day(key: str) -> dict:
    return {"key": key, "pre_text": "", "entries": []}


def parse_date(value) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        abort(400, description="A date like 2027-01-04 is required.")


def create_app(journal: Journal | None = None, origins: list[str] | None = None) -> Flask:
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    if journal is None:
        directory = os.environ.get("JOURNAL_DIR")
        if not directory:
            raise SystemExit("Set JOURNAL_DIR to the directory holding the journal files.")
        journal = Journal(
            directory,
            os.environ.get("JOURNAL_STATE_DIR", os.path.expanduser("~/.local/state/journal")),
            pattern=os.environ.get("JOURNAL_PATTERN", "personal-{year}.org"),
        )
    if origins is None:
        origins = [o.strip().rstrip("/") for o in os.environ.get("JOURNAL_ORIGINS", "").split(",") if o.strip()]

    @app.before_request
    def check_writes():
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return None
        origin = (request.headers.get("Origin") or "").rstrip("/")
        if not origin or (urlsplit(origin).netloc != request.host and origin not in origins):
            abort(403, description="Writes are only accepted from the app's own page.")
        if not request.is_json:
            abort(415, description="Send JSON.")
        return None

    @app.after_request
    def headers(response):
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.setdefault("Cache-Control", "no-cache")
        return response

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(415)
    def json_error(error):
        return jsonify(error=error.description), error.code

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/api/journal")
    def recent():
        """The most recent days that have entries, plus today."""
        today = parse_date(request.args.get("today") or dt.date.today().isoformat())
        days = day_payloads(journal.read(today.year))
        with_entries = sorted(
            (d for d in days.values() if d["entries"] and d["key"] <= today.isoformat()),
            key=lambda d: d["key"],
        )
        recent_days = with_entries[-RECENT_DAYS:]
        if not recent_days or recent_days[-1]["key"] != today.isoformat():
            recent_days.append(days.get(today.isoformat(), empty_day(today.isoformat())))
        return jsonify(today=today.isoformat(), days=recent_days)

    @app.post("/api/entries")
    def create():
        body = request.get_json(silent=True) or {}
        date = parse_date(body.get("date"))
        try:
            status = journal.create_entry(body.get("id"), date, body.get("text"))
        except EntryError as e:
            return jsonify(error=str(e)), 400
        except Busy as e:
            return jsonify(error=str(e)), 503
        return jsonify(status=status, day=current_day(date)), 201 if status == "created" else 200

    @app.put("/api/entries")
    def edit():
        """Replace an entry, found by its day, original text and occurrence."""
        body = request.get_json(silent=True) or {}
        date = parse_date(body.get("date"))
        original, occurrence = entry_ref(body)
        return write(date, lambda: journal.edit_entry(date, original, occurrence, body.get("text")))

    @app.post("/api/entries/toggle")
    def toggle():
        """TODO -> DONE (adding a CLOSED line) or back. "now" is the client's local time."""
        body = request.get_json(silent=True) or {}
        date = parse_date(body.get("date"))
        original, occurrence = entry_ref(body)
        try:
            now = dt.datetime.fromisoformat(body.get("now"))
        except (TypeError, ValueError):
            abort(400, description="The local time is missing.")
        return write(date, lambda: journal.toggle_todo(date, original, occurrence, now))

    def current_day(date: dt.date) -> dict:
        key = date.isoformat()
        return day_payloads(journal.read(date.year)).get(key, empty_day(key))

    def write(date: dt.date, change):
        """Run an edit. On a conflict, send the day as it is now, so the client
        can show it beside the unsaved text."""
        try:
            change()
        except EntryError as e:
            return jsonify(error=str(e)), 400
        except Conflict:
            return jsonify(
                error="This entry changed since it was loaded. Nothing was saved.",
                day=current_day(date),
            ), 409
        except Busy as e:
            return jsonify(error=str(e)), 503
        return jsonify(day=current_day(date))

    return app


def entry_ref(body: dict) -> tuple[str, int]:
    original, occurrence = body.get("original"), body.get("occurrence")
    if not isinstance(original, str) or type(occurrence) is not int:
        abort(400, description="Which entry to change is missing.")
    return original, occurrence


def main() -> None:
    app = create_app()
    app.run(
        host=os.environ.get("JOURNAL_HOST", "127.0.0.1"),
        port=int(os.environ.get("JOURNAL_PORT", "8765")),
        threaded=True,
    )
