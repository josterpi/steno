"""Check the entries share.js makes from what other apps share.

Skipped if Node is not installed.
"""

import json
import os
import shutil
import subprocess
import unittest

NODE = shutil.which("node")
SHARE_JS = os.path.join(os.path.dirname(__file__), "..", "src", "steno", "static", "share.js")
STAMP = "[2027-01-04 Mon 08:14]"
URL = "https://example.com/talk"


@unittest.skipUnless(NODE, "Node is not installed")
class ShareTests(unittest.TestCase):
    def share(self, **share):
        with open(SHARE_JS) as f:
            script = f.read()
        script += f"\nconsole.log(JSON.stringify(shareEntry({json.dumps(share)}, {json.dumps(STAMP)})));"
        out = subprocess.run([NODE, "-"], input=script, capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def check(self, share, heading, *body):
        entry = self.share(**share)
        self.assertEqual(entry["text"], "\n".join([f"*** {heading}", STAMP, *body]) + "\n")
        return entry

    def test_url_in_its_own_field(self):
        entry = self.check({"title": "A talk", "url": URL}, "A talk :read:", f"[[{URL}][A talk]]")
        self.assertEqual(entry["cursor"], len(entry["text"]))

    def test_url_in_the_text(self):
        for text in (URL, f"A talk {URL}", f"A talk - {URL}", f"  {URL}\n"):
            with self.subTest(text):
                self.check({"title": "A talk", "text": text, "url": ""}, "A talk :read:", f"[[{URL}][A talk]]")

    def test_other_words_are_kept(self):
        self.check({"title": "A talk", "text": f"* A quotation\n** from it {URL}"},
                   "A talk :read:", f"[[{URL}][A talk]]", " * A quotation ** from it")

    def test_words_serve_as_a_missing_title(self):
        self.check({"text": f"Watch this: {URL}"}, "Watch this :read:", f"[[{URL}][Watch this]]")

    def test_no_title_at_all(self):
        entry = self.check({"text": URL}, " :read:", f"[[{URL}]]")
        self.assertEqual(entry["cursor"], 4)

    def test_punctuation_around_the_url(self):
        wiki = "https://example.com/Org_(mode)"
        for text, url in ((f"See {URL}.", URL), (f"See ({URL}).", URL), (f"See {wiki}!", wiki),
                          (f"See ({wiki})", wiki)):
            with self.subTest(text):
                self.assertIn(f"[[{url}][T]]\n", self.share(title="T", text=text)["text"])

    def test_title_cannot_add_headings(self):
        self.check({"title": "One\n* Two\r\n** Three", "url": URL},
                   "One * Two ** Three :read:", f"[[{URL}][One * Two ** Three]]")

    def test_brackets_cannot_break_the_link(self):
        self.check({"title": "[Video] A]] talk", "url": f"{URL}?a[]=1"},
                   "[Video] A]] talk :read:", f"[[{URL}?a%5B%5D=1][(Video) A)) talk]]")

    def test_only_web_addresses_become_links(self):
        self.check({"title": "T", "url": "javascript:alert(1)"}, "T :read:", "javascript:alert(1)")
        self.check({"title": "T", "text": URL, "url": "javascript:alert(1)"}, "T :read:", f"[[{URL}][T]]")

    def test_no_url(self):
        self.check({"text": "Just a\nthought"}, "Just a thought :read:")
        self.check({"title": "T", "text": "Just a thought"}, "T :read:", "Just a thought")

    def test_nothing_shared(self):
        self.assertIsNone(self.share())
        self.assertIsNone(self.share(title=" ", text="\n", url=""))


if __name__ == "__main__":
    unittest.main()
