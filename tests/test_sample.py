import contextlib
import datetime as dt
import io
import os
import tempfile
import unittest

from journal import sample
from journal.org import Document, heading_level


class SampleTests(unittest.TestCase):
    def test_sample_journal_is_valid_and_spans_two_years(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(sample.main([tmp, "--newline", "cr"]), 0)
            names = sorted(os.listdir(tmp))
            last_year = dt.date.today().year - 1
            self.assertEqual(names[0], f"personal-{last_year}.org")
            for name in names:
                with open(os.path.join(tmp, name), "rb") as f:
                    data = f.read()
                text = data.decode()
                self.assertNotIn("\n", text)  # CR only, as asked
                doc = Document(text)
                self.assertEqual(doc.text(), text)
                keys = [d.key for d in doc.days()]
                self.assertEqual(keys, sorted(keys))
                self.assertTrue(all(k.startswith(name[9:13]) for k in keys))
                for d in doc.days():
                    for i in d.entries:
                        lines = doc.block_text(i).split("\n")
                        self.assertEqual(heading_level(lines[0]), 3)
            self.assertIn("*** TODO", text + "".join(open(os.path.join(tmp, n)).read() for n in names))
            # Never overwrites.
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(sample.main([tmp]), 1)


if __name__ == "__main__":
    unittest.main()
