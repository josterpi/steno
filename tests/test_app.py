import json
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

from steno.app import create_app
from steno.org import Journal

ORIGIN = "http://localhost"

TEXT = "\n".join([
    "#+STARTUP: show2levels",
    "",
    "* 2027-01 January",
    *[f"** 2027-01-{d:02d} Day\n*** Entry {d}" for d in range(1, 11)],
    "** 2027-01-11 Monday",
    "Pre-text only, no entries.",
    "** 2027-01-12 Tuesday",
    "*** Same",
    "*** Same",
    "*** <b>not html</b>",
]) + "\n"


class AppBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        with open(os.path.join(self.tmp, "personal-2027.org"), "w") as f:
            f.write(TEXT)
        journal = Journal(self.tmp, os.path.join(self.tmp, ".state"))
        self.client = create_app(journal, origins=[]).test_client()

    def read(self):
        with open(os.path.join(self.tmp, "personal-2027.org")) as f:
            return f.read()

    def post(self, body, origin=ORIGIN, **kw):
        headers = {"Origin": origin} if origin else {}
        return self.client.post("/api/entries", json=body, headers=headers, **kw)


class InstallTests(AppBase):
    def test_manifest_names_the_instance_and_its_icons_exist(self):
        with mock.patch.dict(os.environ, {"STENO_NAME": "Scratch"}):
            response = self.client.get("/manifest.webmanifest")
        self.assertEqual(response.mimetype, "application/manifest+json")
        data = response.get_json()
        self.assertEqual((data["name"], data["display"]), ("Scratch", "standalone"))
        for icon in data["icons"]:
            with self.client.get(icon["src"]) as r:
                self.assertEqual((r.status_code, r.mimetype), (200, "image/png"))

    def test_page_title_names_the_instance(self):
        for name, title in [("Scratch", "Scratch"), ("R&D <x>", "R&amp;D &lt;x&gt;"), ("", "Steno")]:
            with self.subTest(name=name), mock.patch.dict(os.environ, {"STENO_NAME": name}):
                response = self.client.get("/")
                self.assertEqual(response.mimetype, "text/html")
                self.assertIn(f"<title>{title}</title>", response.get_data(as_text=True))

    def test_manifest_accepts_shares(self):
        target = self.client.get("/manifest.webmanifest").get_json()["share_target"]
        # A form POST would be refused by check_writes().
        self.assertEqual((target["action"], target["method"]), ("/", "GET"))
        self.assertEqual(target["params"], {"title": "title", "text": "text", "url": "url"})

    def test_service_worker_is_at_the_root_and_its_files_exist(self):
        with self.client.get("/sw.js") as r:
            self.assertEqual((r.status_code, r.mimetype), (200, "text/javascript"))
            shell = re.search(r"SHELL = (\[.*?\])", r.get_data(as_text=True), re.S).group(1)
        for path in json.loads(shell):
            with self.client.get(path) as r:
                self.assertEqual(r.status_code, 200, path)


class LoginTests(AppBase):
    def setUp(self):
        super().setUp()
        journal = Journal(self.tmp, os.path.join(self.tmp, ".state"))
        self.client = create_app(journal, origins=[], allowed_logins=["Me@example.com"]).test_client()

    def get(self, path, login=None):
        headers = {"Tailscale-User-Login": login} if login is not None else {}
        with self.client.get(path, headers=headers) as response:
            return response.status_code

    def test_only_the_allowed_login_gets_in(self):
        for path in ("/", "/static/app.js", "/api/journal"):
            self.assertEqual(self.get(path, "me@example.com"), 200)
            for login in (None, "", "you@example.com", "me@example.com.evil.test"):
                self.assertEqual(self.get(path, login), 403, (path, login))

    def test_writes_by_others_change_nothing(self):
        body = {"id": "abcdefgh-1234", "date": "2027-01-12", "text": "*** Hi"}
        self.assertEqual(self.post(body).status_code, 403)
        self.assertEqual(self.read(), TEXT)

    def test_empty_setting_refuses_to_start(self):
        with mock.patch.dict(os.environ, {"STENO_ALLOWED_LOGINS": " , "}):
            with self.assertRaises(SystemExit):
                create_app(Journal(self.tmp, os.path.join(self.tmp, ".state")), origins=[])


class AppTests(AppBase):
    def test_recent_days_plus_today(self):
        data = self.client.get("/api/journal?today=2027-01-20").get_json()
        keys = [d["key"] for d in data["days"]]
        # 7 most recent days with content (01-11 has only pre-text), then today.
        self.assertEqual(keys, ["2027-01-06", "2027-01-07", "2027-01-08", "2027-01-09",
                                "2027-01-10", "2027-01-11", "2027-01-12", "2027-01-20"])
        self.assertTrue(data["more_before"])
        self.assertFalse(data["more_after"])
        self.assertEqual(data["days"][-1]["entries"], [])
        same = data["days"][-2]["entries"]
        self.assertEqual([(e["text"], e["occurrence"]) for e in same],
                         [("*** Same\n", 0), ("*** Same\n", 1), ("*** <b>not html</b>\n", 0)])

    def test_today_with_entries_comes_last_once(self):
        keys = [d["key"] for d in self.client.get("/api/journal?today=2027-01-12").get_json()["days"]]
        self.assertEqual(keys[-1], "2027-01-12")
        self.assertEqual(keys.count("2027-01-12"), 1)
        self.assertEqual(len(keys), 8)

    def test_today_with_only_pre_text_is_shown(self):
        day = self.client.get("/api/journal?today=2027-01-11").get_json()["days"][-1]
        self.assertEqual(day, {"key": "2027-01-11", "pre_text": "Pre-text only, no entries.\n", "entries": []})

    def test_new_year_continues_into_last_years_file(self):
        data = self.client.get("/api/journal?today=2028-01-01").get_json()
        keys = [d["key"] for d in data["days"]]
        self.assertEqual(keys, ["2027-01-06", "2027-01-07", "2027-01-08", "2027-01-09",
                                "2027-01-10", "2027-01-11", "2027-01-12", "2028-01-01"])

    def test_create_and_retry(self):
        body = {"id": "abc123", "date": "2027-01-11", "text": "*** Hello\n[2027-01-11 Mon 08:00]\n"}
        r = self.post(body)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["day"]["entries"][0]["text"], "*** Hello\n[2027-01-11 Mon 08:00]\n")
        r = self.post(body)
        self.assertEqual((r.status_code, r.get_json()["status"]), (200, "duplicate"))
        self.assertEqual(self.read().count("*** Hello"), 1)

    def test_reused_id_with_other_text_is_409_with_the_day(self):
        body = {"id": "abc123", "date": "2027-01-11", "text": "*** Hello\n"}
        self.post(body)
        r = self.post({**body, "text": "*** Other\n"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual([e["text"] for e in r.get_json()["day"]["entries"]], ["*** Hello\n"])

    def test_discard(self):
        body = {"id": "abc123", "date": "2027-01-11"}
        self.post({**body, "text": "*** Hello\n"})
        url, headers = "/api/entries/discard", {"Origin": ORIGIN}
        self.assertEqual(self.client.post(url, json=body, headers={"Origin": "http://evil.test"}).status_code, 403)
        r = self.client.post(url, json={**body, "original": "*** Hello\n", "occurrence": 0}, headers=headers)
        self.assertEqual((r.status_code, r.get_json()["day"]["entries"]), (200, []))
        self.assertEqual(self.read(), TEXT)

    def test_bad_entry_is_400_with_message(self):
        r = self.post({"id": "x1", "date": "2027-01-11", "text": "** not an entry"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("level-3 heading", r.get_json()["error"])
        self.assertEqual(self.read(), TEXT)

    def test_bad_date_is_400(self):
        for date in (None, "yesterday", "2027-13-01"):
            r = self.post({"id": "x1", "date": date, "text": "*** x"})
            self.assertEqual(r.status_code, 400, date)
        self.assertEqual(self.read(), TEXT)

    def test_writes_need_own_origin_and_json(self):
        body = {"id": "x1", "date": "2027-01-11", "text": "*** x"}
        self.assertEqual(self.post(body, origin=None).status_code, 403)
        self.assertEqual(self.post(body, origin="https://evil.example").status_code, 403)
        r = self.client.post("/api/entries", data="id=x1", headers={"Origin": ORIGIN},
                             content_type="application/x-www-form-urlencoded")
        self.assertEqual(r.status_code, 415)
        self.assertEqual(self.read(), TEXT)

    def test_configured_origin_allowed(self):
        journal = Journal(self.tmp, os.path.join(self.tmp, ".state"))
        client = create_app(journal, origins=["https://box.tailnet.ts.net"]).test_client()
        r = client.post("/api/entries", json={"id": "x2", "date": "2027-01-11", "text": "*** x"},
                        headers={"Origin": "https://box.tailnet.ts.net"})
        self.assertEqual(r.status_code, 201)

    def test_page_and_security_headers(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"+ Entry", r.data)
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        r.close()


class EditAndToggleTests(AppBase):
    def put(self, body, origin=ORIGIN):
        return self.client.put("/api/entries", json=body, headers={"Origin": origin})

    def toggle(self, body, origin=ORIGIN):
        return self.client.post("/api/entries/toggle", json=body, headers={"Origin": origin})

    def test_edit(self):
        r = self.put({"date": "2027-01-12", "original": "*** Same\n", "occurrence": 1,
                      "text": "*** Second Same\nwith a body"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([e["text"] for e in r.get_json()["day"]["entries"]],
                         ["*** Same\n", "*** Second Same\nwith a body\n", "*** <b>not html</b>\n"])
        self.assertEqual(self.read(), TEXT.replace("*** Same\n*** Same\n",
                                                   "*** Same\n*** Second Same\nwith a body\n"))

    def test_stale_edit_is_409_with_current_day(self):
        r = self.put({"date": "2027-01-12", "original": "*** Gone\n", "occurrence": 0, "text": "*** New"})
        self.assertEqual(r.status_code, 409)
        data = r.get_json()
        self.assertIn("changed", data["error"])
        self.assertEqual(len(data["day"]["entries"]), 3)
        self.assertEqual(self.read(), TEXT)

    def test_bad_edits_are_400(self):
        bodies = [
            {"date": "2027-01-12", "original": "*** Same\n", "occurrence": 0, "text": "** day"},
            {"date": "2027-01-12", "original": "*** Same\n", "occurrence": True, "text": "*** x"},
            {"date": "2027-01-12", "original": None, "occurrence": 0, "text": "*** x"},
            {"date": "2027-01-12", "original": "*** Same\n", "occurrence": "0", "text": "*** x"},
        ]
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(self.put(body).status_code, 400)
        self.assertEqual(self.read(), TEXT)

    def test_edits_need_own_origin(self):
        body = {"date": "2027-01-12", "original": "*** Same\n", "occurrence": 0, "text": "*** x"}
        self.assertEqual(self.put(body, origin="https://evil.example").status_code, 403)
        self.assertEqual(self.toggle(dict(body, now="2027-01-12T10:00"), origin="https://evil.example").status_code, 403)
        self.assertEqual(self.read(), TEXT)

    def test_toggle_round_trip(self):
        self.post({"id": "t1", "date": "2027-01-12", "text": "*** TODO Buy milk\n"})
        r = self.toggle({"date": "2027-01-12", "original": "*** TODO Buy milk\n", "occurrence": 0,
                         "now": "2027-01-12T18:05"})
        self.assertEqual(r.status_code, 200)
        done = "*** DONE Buy milk\nCLOSED: [2027-01-12 Tue 18:05]\n"
        self.assertEqual(r.get_json()["day"]["entries"][-1]["text"], done)
        self.assertTrue(self.read().endswith(done))
        r = self.toggle({"date": "2027-01-12", "original": done, "occurrence": 0, "now": "2027-01-12T18:06"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.read(), TEXT + "*** TODO Buy milk\n")

    def test_toggle_errors(self):
        base = {"date": "2027-01-12", "original": "*** Same\n", "occurrence": 0, "now": "2027-01-12T10:00"}
        self.assertEqual(self.toggle(base).status_code, 400)  # not a TODO
        self.assertEqual(self.toggle(dict(base, now=None)).status_code, 400)
        r = self.toggle(dict(base, original="*** TODO gone\n"))
        self.assertEqual(r.status_code, 409)
        self.assertIn("day", r.get_json())
        self.assertEqual(self.read(), TEXT)

    def test_page_has_todo_button(self):
        r = self.client.get("/")
        self.assertIn(b"+ Todo", r.data)
        r.close()


class ConflictFileTests(AppBase):
    def test_conflict_files_reported(self):
        self.assertEqual(self.client.get("/api/conflicts").get_json(), {"conflicts": []})
        names = [
            "personal-2027.sync-conflict-20270104-101010-ABCDEFG.org",
            "personal-2026.sync-conflict-20261201-090000-ZZZZZZZ.org",
        ]
        others = ["personal-2027.org~", "notes.sync-conflict-20270104-101010-ABCDEFG.org",
                  "personal-2027.sync-conflict-x.org.tmp~"]
        for name in names + others:
            open(os.path.join(self.tmp, name), "w").close()
        self.assertEqual(self.client.get("/api/conflicts").get_json()["conflicts"], sorted(names))
        data = self.client.get("/api/journal?today=2027-01-20").get_json()
        self.assertEqual(data["conflicts"], sorted(names))
        # The journal itself is unaffected.
        self.assertEqual(self.read(), TEXT)


LAST_YEAR = "\n".join([
    "* 2026-11 November",
    "** 2026-11-30 Monday",
    "*** TODO Old open todo",
    "** 2026-11-02 Monday",  # out of order in the file: listed in date order
    "*** November entry",
    "* 2026-12 December",
    "** 2026-12-30 Wednesday",
    "*** DONE Closed one",
    "CLOSED: [2026-12-30 Wed 10:00]",
    "*** TODO Year-end todo",
    "** 2026-12-31 Thursday",
    "** 2027-01-01 Friday",  # misplaced day: belongs to the 2027 file
    "*** misplaced",
]) + "\n"


class BrowseTests(AppBase):
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.tmp, "personal-2026.org"), "w") as f:
            f.write(LAST_YEAR)
        with open(os.path.join(self.tmp, "personal-notes.org"), "w") as f:
            f.write("* not a journal\n")

    def get(self, url):
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        return r.get_json()

    def keys(self, data):
        return [d["key"] for d in data["days"]]

    def test_before_crosses_into_last_year(self):
        data = self.get("/api/days?before=2027-01-02&count=4")
        # Empty 2026-12-31 has no content, and the misplaced 2027 day in the 2026 file is skipped.
        self.assertEqual(self.keys(data), ["2026-11-02", "2026-11-30", "2026-12-30", "2027-01-01"])
        self.assertFalse(data["more_before"])
        data = self.get("/api/days?before=2027-01-02&count=2")
        self.assertEqual(self.keys(data), ["2026-12-30", "2027-01-01"])
        self.assertTrue(data["more_before"])

    def test_before_start_of_journal(self):
        data = self.get("/api/days?before=2026-11-02")
        self.assertEqual((data["days"], data["more_before"]), ([], False))

    def test_after(self):
        data = self.get("/api/days?after=2026-11-30&count=3")
        self.assertEqual(self.keys(data), ["2026-12-30", "2027-01-01", "2027-01-02"])
        self.assertTrue(data["more_after"])
        data = self.get("/api/days?after=2027-01-10")
        self.assertEqual(self.keys(data), ["2027-01-11", "2027-01-12"])
        self.assertFalse(data["more_after"])

    def test_days_needs_a_direction(self):
        self.assertEqual(self.client.get("/api/days").status_code, 400)
        self.assertEqual(self.client.get("/api/days?before=nope").status_code, 400)

    def test_months(self):
        self.assertEqual(self.get("/api/months")["months"], [
            {"month": "2026-11", "days": 2}, {"month": "2026-12", "days": 1},
            {"month": "2027-01", "days": 12},
        ])

    def test_month(self):
        data = self.get("/api/month?month=2026-12")
        self.assertEqual(self.keys(data), ["2026-12-30"])
        self.assertTrue(data["more_before"])
        self.assertTrue(data["more_after"])
        data = self.get("/api/month?month=2026-11")
        self.assertEqual(self.keys(data), ["2026-11-02", "2026-11-30"])
        self.assertFalse(data["more_before"])
        data = self.get("/api/month?month=2027-01")
        self.assertFalse(data["more_after"])
        for bad in ("", "2027-13", "2027-1", "x"):
            self.assertEqual(self.client.get(f"/api/month?month={bad}").status_code, 400)

    def test_open_todos_this_year_and_last(self):
        self.post({"id": "t1", "date": "2027-01-12", "text": "*** TODO New todo :tag:\nbody"})
        todos = self.get("/api/todos?today=2027-01-20")["todos"]
        self.assertEqual([(t["key"], t["text"], t["occurrence"]) for t in todos], [
            ("2026-11-30", "*** TODO Old open todo\n", 0),
            ("2026-12-30", "*** TODO Year-end todo\n", 0),
            ("2027-01-12", "*** TODO New todo :tag:\nbody\n", 0),
        ])
        # Two years on, last year's file is out of range.
        self.assertEqual(self.get("/api/todos?today=2028-06-01")["todos"][0]["key"], "2027-01-12")
        self.assertEqual(len(self.get("/api/todos?today=2028-06-01")["todos"]), 1)


if __name__ == "__main__":
    unittest.main()
