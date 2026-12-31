"""Steno, the journal web app: a JSON API over steno.org plus one static page.

Configuration comes from environment variables:

  STENO_DIR          directory holding the yearly journal files (required)
  STENO_PATTERN      file name pattern, default personal-{year}.org
  STENO_STATE_DIR    lock and recent entry IDs; keep it outside the Syncthing
                     folder. Default ~/.local/state/steno
  STENO_ORIGINS      extra allowed origins for writes, comma separated, e.g.
                     https://host.tailnet.ts.net (needed behind a proxy that
                     rewrites the Host header)
  STENO_ALLOWED_LOGINS
                     Tailscale logins allowed in, comma separated. Everyone
                     else gets 403. Reads the Tailscale-User-Login header, so
                     the app must be reachable only through tailscale serve,
                     which sets that header and drops any the client sent.
                     Unset means no check.
  STENO_NAME         page title and name of the installed app, default Steno
  STENO_HOST         default 127.0.0.1
  STENO_PORT         default 8765
"""

from __future__ import annotations

import datetime as dt
import html
import os
import re
from urllib.parse import urlsplit

from flask import Flask, abort, jsonify, request, send_from_directory

from .org import Busy, Conflict, Document, EntryError, Journal

RECENT_DAYS = 7
TODO = re.compile(r"\*\*\* TODO(?=[ \t\n]|$)")


def app_name() -> str:
    return os.environ.get("STENO_NAME") or "Steno"


def has_content(day: dict) -> bool:
    return bool(day["entries"]) or bool(day["pre_text"].strip())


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


def create_app(
    journal: Journal | None = None,
    origins: list[str] | None = None,
    allowed_logins: list[str] | None = None,
) -> Flask:
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    if journal is None:
        directory = os.environ.get("STENO_DIR")
        if not directory:
            raise SystemExit("Set STENO_DIR to the directory holding the journal files.")
        journal = Journal(
            directory,
            os.environ.get("STENO_STATE_DIR", os.path.expanduser("~/.local/state/steno")),
            pattern=os.environ.get("STENO_PATTERN", "personal-{year}.org"),
        )
    if origins is None:
        origins = [o.strip().rstrip("/") for o in os.environ.get("STENO_ORIGINS", "").split(",") if o.strip()]

    if allowed_logins is None and "STENO_ALLOWED_LOGINS" in os.environ:
        allowed_logins = os.environ["STENO_ALLOWED_LOGINS"].split(",")
        if not any(login.strip() for login in allowed_logins):
            raise SystemExit("STENO_ALLOWED_LOGINS is set but names nobody.")
    allowed = None if allowed_logins is None else {s.strip().lower() for s in allowed_logins if s.strip()}

    @app.before_request
    def check_login():
        # Covers every route, static files included. Tagged devices have no
        # login, so they are refused too.
        if allowed is not None and request.headers.get("Tailscale-User-Login", "").lower() not in allowed:
            abort(403, description="This journal is private.")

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
        with open(os.path.join(app.static_folder, "index.html"), encoding="utf-8") as f:
            page = f.read()
        return page.replace("<title>Steno</title>", f"<title>{html.escape(app_name())}</title>", 1)

    @app.get("/manifest.webmanifest")
    def manifest():
        name = app_name()
        icons = [("icon-192.png", "192x192", "any"), ("icon-512.png", "512x512", "any"),
                 ("icon-maskable-512.png", "512x512", "maskable")]
        response = jsonify(
            id="/", start_url="/", scope="/", display="standalone",
            name=name, short_name=name,
            background_color="#f7f5f0", theme_color="#f7f5f0",
            icons=[{"src": f"/static/{file}", "sizes": sizes, "type": "image/png", "purpose": purpose}
                   for file, sizes, purpose in icons],
            # Lists the app in the phone's share sheet. A GET: the page reads the
            # share from its own address (share.js).
            share_target={"action": "/", "method": "GET",
                          "params": {"title": "title", "text": "text", "url": "url"}},
        )
        response.mimetype = "application/manifest+json"
        return response

    @app.get("/sw.js")
    def service_worker():
        # At the root, so that it covers the whole app.
        return send_from_directory(app.static_folder, "sw.js")

    # -- reading --
    #
    # Days are listed if they have entries or text under the day heading.
    # A day is read from its own year's file, the one writes go to.

    def year_days(year: int) -> list[dict]:
        days = day_payloads(journal.read(year)).values()
        return sorted(
            (d for d in days if d["key"].startswith(f"{year}-") and has_content(d)),
            key=lambda d: d["key"],
        )

    def days_before(key: str, count: int) -> tuple[list[dict], bool]:
        """The last `count` days before key, and whether there are earlier ones."""
        found: list[dict] = []
        for year in reversed([y for y in journal.years() if y <= int(key[:4])]):
            found = [d for d in year_days(year) if d["key"] < key] + found
            if len(found) > count:
                break
        return found[-count:] if count else [], len(found) > count

    def days_after(key: str, count: int) -> tuple[list[dict], bool]:
        """The first `count` days after key, and whether there are later ones."""
        found: list[dict] = []
        for year in [y for y in journal.years() if y >= int(key[:4])]:
            found += [d for d in year_days(year) if d["key"] > key]
            if len(found) > count:
                break
        return found[:count], len(found) > count

    def count_arg() -> int:
        try:
            return max(1, min(int(request.args.get("count", RECENT_DAYS)), 100))
        except ValueError:
            abort(400, description="count must be a number.")

    @app.get("/api/journal")
    def recent():
        """The most recent days that have entries, plus today. Continues into
        the previous year's file early in January."""
        today = parse_date(request.args.get("today") or dt.date.today().isoformat())
        key = today.isoformat()
        days, more_before = days_before(key, RECENT_DAYS)
        today_day = next((d for d in year_days(today.year) if d["key"] == key), empty_day(key))
        return jsonify(today=key, days=days + [today_day], more_before=more_before, more_after=False,
                       conflicts=journal.conflict_files())

    @app.get("/api/conflicts")
    def conflicts():
        """Syncthing conflict files for the journal, for the banner."""
        return jsonify(conflicts=journal.conflict_files())

    @app.get("/api/days")
    def more_days():
        """Days before ?before=KEY or after ?after=KEY, for scrolling."""
        count = count_arg()
        if request.args.get("before"):
            key = parse_date(request.args["before"]).isoformat()
            days, more = days_before(key, count)
            return jsonify(days=days, more_before=more)
        if request.args.get("after"):
            key = parse_date(request.args["after"]).isoformat()
            days, more = days_after(key, count)
            return jsonify(days=days, more_after=more)
        abort(400, description="Give before or after.")

    @app.get("/api/months")
    def months():
        """Every month with days in it, oldest first, for the month picker."""
        counts: dict[str, int] = {}
        for year in journal.years():
            for day in year_days(year):
                counts[day["key"][:7]] = counts.get(day["key"][:7], 0) + 1
        return jsonify(months=[{"month": m, "days": n} for m, n in sorted(counts.items())])

    @app.get("/api/month")
    def month():
        """All days of ?month=YYYY-MM."""
        value = request.args.get("month") or ""
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
            abort(400, description="A month like 2027-01 is required.")
        days = [d for d in year_days(int(value[:4])) if d["key"].startswith(value + "-")]
        return jsonify(
            days=days,
            more_before=days_before(f"{value}-01", 1)[0] != [],
            more_after=days_after(f"{value}-32", 1)[0] != [],
        )

    @app.get("/api/todos")
    def todos():
        """Open todos from this year's and last year's files, oldest first."""
        today = parse_date(request.args.get("today") or dt.date.today().isoformat())
        found = []
        for year in (today.year - 1, today.year):
            for day in year_days(year):
                for entry in day["entries"]:
                    if TODO.match(entry["text"]):
                        found.append({"key": day["key"], **entry})
        return jsonify(todos=found)

    @app.post("/api/entries")
    def create():
        body = request.get_json(silent=True) or {}
        date = parse_date(body.get("date"))
        try:
            status = journal.create_entry(body.get("id"), date, body.get("text"))
        except EntryError as e:
            return jsonify(error=str(e)), 400
        except Conflict:
            return jsonify(
                error="This entry was already saved with other text, or discarded. Nothing was saved.",
                day=current_day(date),
            ), 409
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

    @app.post("/api/entries/discard")
    def discard():
        """Remove an entry created with this ID. Leave out "original" if it is
        not known whether the create arrived."""
        body = request.get_json(silent=True) or {}
        date = parse_date(body.get("date"))
        original, occurrence = entry_ref(body) if "original" in body else (None, 0)
        return write(date, lambda: journal.discard_entry(body.get("id"), date, original, occurrence))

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
            entry = change()
        except EntryError as e:
            return jsonify(error=str(e)), 400
        except Conflict:
            return jsonify(
                error="This entry changed since it was loaded. Nothing was saved.",
                day=current_day(date),
            ), 409
        except Busy as e:
            return jsonify(error=str(e)), 503
        return jsonify(day=current_day(date), entry=entry)

    return app


def entry_ref(body: dict) -> tuple[str, int]:
    original, occurrence = body.get("original"), body.get("occurrence")
    if not isinstance(original, str) or type(occurrence) is not int:
        abort(400, description="Which entry to change is missing.")
    return original, occurrence


def main() -> None:
    app = create_app()
    app.run(
        host=os.environ.get("STENO_HOST", "127.0.0.1"),
        port=int(os.environ.get("STENO_PORT", "8765")),
        threaded=True,
    )
