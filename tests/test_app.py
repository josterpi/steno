import os
import shutil
import tempfile
import unittest

from journal.app import create_app
from journal.org import Journal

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


class AppTests(unittest.TestCase):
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

    def test_recent_days_plus_today(self):
        data = self.client.get("/api/journal?today=2027-01-20").get_json()
        keys = [d["key"] for d in data["days"]]
        # 7 most recent days with entries (01-11 has none), then today.
        self.assertEqual(keys, ["2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08",
                                "2027-01-09", "2027-01-10", "2027-01-12", "2027-01-20"])
        self.assertEqual(data["days"][-1]["entries"], [])
        same = data["days"][-2]["entries"]
        self.assertEqual([(e["text"], e["occurrence"]) for e in same],
                         [("*** Same\n", 0), ("*** Same\n", 1), ("*** <b>not html</b>\n", 0)])

    def test_today_with_entries_not_repeated(self):
        keys = [d["key"] for d in self.client.get("/api/journal?today=2027-01-12").get_json()["days"]]
        self.assertEqual(keys[-1], "2027-01-12")
        self.assertEqual(len(keys), 7)

    def test_today_with_only_pre_text_is_shown(self):
        day = self.client.get("/api/journal?today=2027-01-11").get_json()["days"][-1]
        self.assertEqual(day, {"key": "2027-01-11", "pre_text": "Pre-text only, no entries.\n", "entries": []})

    def test_missing_year_file(self):
        data = self.client.get("/api/journal?today=2028-01-01").get_json()
        self.assertEqual(data["days"], [{"key": "2028-01-01", "pre_text": "", "entries": []}])

    def test_create_and_retry(self):
        body = {"id": "abc123", "date": "2027-01-11", "text": "*** Hello\n[2027-01-11 Mon 08:00]\n"}
        r = self.post(body)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["day"]["entries"][0]["text"], "*** Hello\n[2027-01-11 Mon 08:00]\n")
        r = self.post(body)
        self.assertEqual((r.status_code, r.get_json()["status"]), (200, "duplicate"))
        self.assertEqual(self.read().count("*** Hello"), 1)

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


if __name__ == "__main__":
    unittest.main()
