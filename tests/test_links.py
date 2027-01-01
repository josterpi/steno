"""Check how links.js finds org links in journal text.

Skipped if Node is not installed.
"""

import json
import os
import shutil
import subprocess
import unittest

NODE = shutil.which("node")
STATIC = os.path.join(os.path.dirname(__file__), "..", "src", "steno", "static")
URL = "https://example.com/talk"


@unittest.skipUnless(NODE, "Node is not installed")
class LinkTests(unittest.TestCase):
    def check(self, text, *pieces):
        """Pieces are strings, or (text, href) for links."""
        script = ""
        for name in ("share.js", "links.js"):
            with open(os.path.join(STATIC, name)) as f:
                script += f.read()
        script += f"\nconsole.log(JSON.stringify(orgLinks({json.dumps(text)})));"
        out = subprocess.run([NODE, "-"], input=script, capture_output=True, text=True, check=True, timeout=10)
        self.assertEqual(json.loads(out.stdout),
                         [{"text": p} if isinstance(p, str) else {"text": p[0], "href": p[1]} for p in pieces])

    def test_descriptions(self):
        self.check(f"See [[{URL}][A talk]], or [[{URL}?b][another [1] talk]].",
                   "See ", ("A talk", URL), ", or ", ("another [1] talk", f"{URL}?b"), ".")

    def test_no_description(self):
        self.check(f"[[{URL}]]", (URL, URL))

    def test_description_wrapped_over_lines(self):
        self.check(f"[[{URL}][A\n  talk]]", ("A\n  talk", URL))
        self.check(f"[[{URL}][A\n\ntalk]]", f"[[{URL}][A\n\ntalk]]")

    def test_escaped_brackets(self):
        self.check(rf"[[{URL}?a\[\]=1][T]]", ("T", f"{URL}?a%5B%5D=1"))

    def test_other_links_stay_as_written(self):
        for text in ("[[javascript:alert(1)][T]]", "[[file:notes.org][Notes]]", "[[*Heading]]",
                     "- [ ] item", "if [[ -f x ]]; then", f"[[{URL}][T]", URL):
            with self.subTest(text):
                self.check(text, text)

    def test_long_text_is_quick(self):
        text = "[[" + "\\" * 5000
        self.check(text, text)

    def test_nothing(self):
        self.check("")


if __name__ == "__main__":
    unittest.main()
