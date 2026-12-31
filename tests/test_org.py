"""Tests for the journal parser and writer.

The round-trip and edit tests can also run against a copy of a real journal:
set STENO_SAMPLE to its path. The original is only ever read; the tests
work on a copy in a temp directory. Without it, those tests are skipped.
"""

import datetime as dt
import json
import multiprocessing
import os
import shutil
import stat
import tempfile
import threading
import unittest

from steno.org import (
    Conflict,
    Document,
    EntryError,
    Journal,
    detect_newline,
    entry_template,
    heading_level,
    toggle_todo,
)

REAL_SAMPLE = os.environ.get("STENO_SAMPLE", "")

SAMPLE_LINES = [
    "#+STARTUP: show2levels",
    "",
    "* 2027-01 January",
    "** 2027-01-04 Monday",
    "Note under the day, before any entry.",
    "*** First entry",
    "[2027-01-04 Mon 08:14]",
    "Body line with trailing spaces   ",
    "**** A sub-heading",
    "more",
    "*** TODO Call the bank",
    "** 2027-01-06 Wednesday",
    "*** Later entry",
    "[2027-01-06 Wed 09:00]",
    "* 2027-03 March",
    "** 2027-03-01 Monday",
    "*** March entry",
]


def sample(newline="\n"):
    return newline.join(SAMPLE_LINES) + newline


def remove_once(haystack: str, needle: str) -> str:
    """haystack with exactly one occurrence of needle removed."""
    assert haystack.count(needle) >= 1, f"{needle!r} not found"
    i = haystack.index(needle)
    return haystack[:i] + haystack[i + len(needle):]


class TempJournal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.dir = os.path.join(self.tmp, "sync")
        os.mkdir(self.dir)
        self.journal = Journal(self.dir, os.path.join(self.tmp, "state"))

    def write(self, year, text, mode=None):
        path = os.path.join(self.dir, f"personal-{year}.org")
        with open(path, "wb") as f:
            f.write(text.encode("utf-8", "surrogateescape") if isinstance(text, str) else text)
        if mode is not None:
            os.chmod(path, mode)
        return path

    def read(self, year):
        with open(os.path.join(self.dir, f"personal-{year}.org"), "rb") as f:
            return f.read().decode("utf-8", "surrogateescape")


# --- Parsing -----------------------------------------------------------------


class ParseTests(unittest.TestCase):
    @unittest.skipUnless(REAL_SAMPLE and os.path.exists(REAL_SAMPLE), "set STENO_SAMPLE to test a real journal")
    def test_real_journal_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = shutil.copy(REAL_SAMPLE, tmp)
            with open(copy, "rb") as f:
                data = f.read()
        doc = Document(data.decode("utf-8", "surrogateescape"))
        self.assertEqual(doc.text().encode("utf-8", "surrogateescape"), data)
        lines = doc.text().split(doc.newline)
        self.assertEqual(
            sum(b.kind == "entry" for b in doc.blocks),
            sum(heading_level(line) == 3 for line in lines),
        )

    def test_variants_round_trip(self):
        texts = [
            sample("\n"), sample("\r\n"), sample("\r"),
            sample("\n").rstrip("\n"),  # no final newline
            "", "\n\n", "#+STARTUP: show2levels\n",
            "* 2027-01 January\r\n** 2027-01-01 Friday\n*** mixed\r\n",
            "*** entry before any month\n**** deep\n* 2027-01 x\n",
            "no headings at all\n  *** indented is not a heading\n***not a heading\n",
            b"*** bad bytes \xff\xfe\n".decode("utf-8", "surrogateescape"),
        ]
        for text in texts:
            with self.subTest(text=text[:40]):
                self.assertEqual(Document(text).text(), text)

    def test_newline_detection(self):
        self.assertEqual(detect_newline(sample("\r")), "\r")
        self.assertEqual(detect_newline(sample("\r\n")), "\r\n")
        self.assertEqual(detect_newline(sample("\n")), "\n")
        self.assertEqual(detect_newline("", "\r"), "\r")

    def test_structure(self):
        doc = Document(sample("\r"))
        days = doc.days()
        self.assertEqual([d.key for d in days], ["2027-01-04", "2027-01-06", "2027-03-01"])
        self.assertEqual(doc.day_pre_text(days[0]), "Note under the day, before any entry.\n")
        first, todo = days[0].entries
        self.assertEqual(
            doc.block_text(first),
            "*** First entry\n[2027-01-04 Mon 08:14]\nBody line with trailing spaces   \n"
            "**** A sub-heading\nmore\n",
        )
        self.assertEqual(doc.block_text(todo), "*** TODO Call the bank\n")

    def test_non_date_day_is_kept_but_not_listed(self):
        text = "* 2026-01 January\n** 2026-01 Undated\n*** loose\n** 2026-01-15 Thursday\n*** a\n"
        doc = Document(text)
        self.assertEqual([d.key for d in doc.days()], ["2026-01-15"])
        self.assertEqual(doc.text(), text)


# --- Creating entries --------------------------------------------------------


class CreateTests(TempJournal):
    def create(self, date, text, entry_id=None):
        entry_id = entry_id or f"id{abs(hash((date, text, os.urandom(4))))}"
        return self.journal.create_entry(entry_id, date, text)

    def test_appends_to_end_of_existing_day(self):
        self.write(2027, sample())
        self.create(dt.date(2027, 1, 4), "*** New\n[2027-01-04 Mon 10:00]\n")
        lines = SAMPLE_LINES[:11] + ["*** New", "[2027-01-04 Mon 10:00]"] + SAMPLE_LINES[11:]
        self.assertEqual(self.read(2027), "\n".join(lines) + "\n")

    def test_late_entry_for_earlier_existing_day(self):
        self.write(2027, sample())
        self.create(dt.date(2027, 1, 4), "*** Late\n")
        after = self.read(2027)
        self.assertLess(after.index("*** Late"), after.index("** 2027-01-06"))
        self.assertEqual(remove_once(after, "*** Late\n"), sample())

    def test_first_entry_of_new_day_between_days(self):
        self.write(2027, sample())
        self.create(dt.date(2027, 1, 5), "*** Tuesday thing\n")
        after = self.read(2027)
        self.assertEqual(
            remove_once(after, "** 2027-01-05 Tuesday\n*** Tuesday thing\n"), sample()
        )
        self.assertLess(after.index("*** TODO Call"), after.index("** 2027-01-05"))
        self.assertLess(after.index("** 2027-01-05"), after.index("** 2027-01-06"))

    def test_first_entry_of_new_day_at_end(self):
        self.write(2027, sample())
        self.create(dt.date(2027, 3, 2), "*** Next day\n")
        self.assertEqual(self.read(2027), sample() + "** 2027-03-02 Tuesday\n*** Next day\n")

    def test_first_entry_of_new_month_at_end(self):
        self.write(2027, sample())
        self.create(dt.date(2027, 4, 1), "*** April\n")
        self.assertEqual(
            self.read(2027), sample() + "* 2027-04 April\n** 2027-04-01 Thursday\n*** April\n"
        )

    def test_late_entry_for_missing_earlier_month(self):
        self.write(2027, sample())
        self.create(dt.date(2027, 2, 14), "*** Valentine\n")
        after = self.read(2027)
        added = "* 2027-02 February\n** 2027-02-14 Sunday\n*** Valentine\n"
        self.assertEqual(remove_once(after, added), sample())
        self.assertEqual(after.index(added), sample().index("* 2027-03 March"))

    def test_first_entry_of_new_year_creates_file(self):
        self.create(dt.date(2028, 1, 1), "*** New year\n[2028-01-01 Sat 00:05]\n")
        self.assertEqual(
            self.read(2028),
            "#+STARTUP: show2levels\n\n* 2028-01 January\n** 2028-01-01 Saturday\n"
            "*** New year\n[2028-01-01 Sat 00:05]\n",
        )
        path = os.path.join(self.dir, "personal-2028.org")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)

    def test_uses_the_files_line_ending(self):
        for newline in ("\r", "\r\n"):
            with self.subTest(newline=repr(newline)):
                self.write(2027, sample(newline))
                self.create(dt.date(2027, 3, 1), "*** One\nbody\n")
                self.create(dt.date(2027, 3, 3), "*** Two\r\n")
                self.assertEqual(
                    self.read(2027),
                    sample(newline)
                    + newline.join(["*** One", "body", "** 2027-03-03 Wednesday", "*** Two"])
                    + newline,
                )

    def test_unterminated_last_line_gets_terminated(self):
        self.write(2027, sample().rstrip("\n"))
        self.create(dt.date(2027, 3, 1), "*** Two\n")
        self.assertEqual(self.read(2027), sample() + "*** Two\n")

    def test_duplicate_day_heading_uses_the_last(self):
        text = "* 2026-03 March\n** 2026-03-03 Monday\n*** a\n** 2026-03-03 Tuesday\n*** b\n"
        self.write(2026, text)
        self.create(dt.date(2026, 3, 3), "*** c\n")
        self.assertEqual(self.read(2026), text + "*** c\n")

    def test_day_pre_text_preserved(self):
        self.write(2027, sample())
        self.create(dt.date(2027, 1, 4), "*** x\n")
        self.assertIn("** 2027-01-04 Monday\nNote under the day, before any entry.\n", self.read(2027))

    def test_trailing_blank_lines_trimmed_but_not_trailing_spaces(self):
        self.write(2027, sample())
        self.create(dt.date(2027, 3, 1), "*** x  \nbody  \n\n  \n")
        self.assertEqual(self.read(2027), sample() + "*** x  \nbody  \n")

    def test_rejects_bad_entries_and_changes_nothing(self):
        path = self.write(2027, sample())
        before = os.stat(path)
        bad = [
            "no heading\n",
            "** level two\n",
            "**** level four\n",
            "*** ok\n** sneaky day\n",
            "*** ok\n* sneaky month\n",
            "*** one\n*** two\n",
            "*** \n[2027-01-04 Mon 08:14]\n",
            "*** TODO \n",
            "",
        ]
        for text in bad:
            with self.subTest(text=text):
                with self.assertRaises(EntryError):
                    self.create(dt.date(2027, 1, 4), text)
        self.assertEqual(self.read(2027), sample())
        self.assertEqual(os.stat(path).st_mtime_ns, before.st_mtime_ns)

    def test_templates(self):
        now = dt.datetime(2026, 12, 22, 14, 5)
        self.assertEqual(entry_template(now), ("*** \n[2026-12-22 Tue 14:05]\n", 4))
        self.assertEqual(entry_template(now, todo=True), ("*** TODO \n", 9))


# --- Editing entries ---------------------------------------------------------


class EditTests(TempJournal):
    def test_edit_changes_no_other_bytes(self):
        for newline in ("\n", "\r", "\r\n"):
            with self.subTest(newline=repr(newline)):
                self.write(2027, sample(newline))
                original = (
                    "*** First entry\n[2027-01-04 Mon 08:14]\nBody line with trailing spaces   \n"
                    "**** A sub-heading\nmore\n"
                )
                self.journal.edit_entry(dt.date(2027, 1, 4), original, 0, "*** Changed\nnew body \n")
                before = sample(newline)
                old = original.replace("\n", newline)
                start = before.index(old)
                self.assertEqual(
                    self.read(2027),
                    before[:start] + f"*** Changed{newline}new body {newline}" + before[start + len(old):],
                )

    @unittest.skipUnless(REAL_SAMPLE and os.path.exists(REAL_SAMPLE), "set STENO_SAMPLE to test a real journal")
    def test_edit_real_journal_copy_changes_no_other_bytes(self):
        with open(REAL_SAMPLE, "rb") as f:
            doc = Document(f.read().decode("utf-8", "surrogateescape"))
        year = doc.days()[0].key[:4]  # edits go to the file named for the day's year
        path = shutil.copy(REAL_SAMPLE, os.path.join(self.dir, f"sample-{year}.org"))
        journal = Journal(self.dir, os.path.join(self.tmp, "state"), pattern="sample-{year}.org")
        days = [d for d in doc.days() if d.entries]
        for day in (days[0], days[len(days) // 2], days[-1]):
            with self.subTest(day=day.key):
                with open(path, "rb") as f:
                    before = f.read()
                doc = Document(before.decode("utf-8", "surrogateescape"))
                ref = next(d for d in doc.days() if d.key == day.key)
                index = ref.entries[-1]
                original = doc.block_text(index)
                # Which of the identical entries this is (usually 0).
                occurrence = [doc.block_text(i) for i in ref.entries
                              if i < index].count(original)
                new_text = original.rstrip("\n") + "\nAdded by test\n"
                journal.edit_entry(dt.date.fromisoformat(day.key), original, occurrence, new_text)
                with open(path, "rb") as f:
                    after = f.read()
                old = "".join(doc.blocks[index].lines).encode("utf-8", "surrogateescape")
                start = sum(len("".join(b.lines).encode("utf-8", "surrogateescape"))
                            for b in doc.blocks[:index])
                self.assertEqual(before[start:start + len(old)], old)
                new = new_text.replace("\n", doc.newline).encode("utf-8", "surrogateescape")
                self.assertEqual(after, before[:start] + new + before[start + len(old):])

    def test_stale_edit_is_a_conflict_and_changes_nothing(self):
        path = self.write(2027, sample())
        before = os.stat(path)
        cases = [
            ("2027-01-04", "*** First entry\n", 0),  # text no longer matches
            ("2027-01-06", "*** TODO Call the bank\n", 0),  # wrong day
            ("2027-01-04", "*** TODO Call the bank\n", 1),  # no second copy
        ]
        for day, original, occurrence in cases:
            with self.subTest(original=original, occurrence=occurrence):
                with self.assertRaises(Conflict):
                    self.journal.edit_entry(dt.date.fromisoformat(day), original, occurrence, "*** new\n")
        self.assertEqual(self.read(2027), sample())
        self.assertEqual(os.stat(path).st_mtime_ns, before.st_mtime_ns)

    def test_edit_in_missing_year_file_is_a_conflict(self):
        with self.assertRaises(Conflict):
            self.journal.edit_entry(dt.date(2030, 1, 1), "*** x\n", 0, "*** y\n")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "personal-2030.org")))

    def test_identical_entries_right_one_edited(self):
        text = "* 2027-01 January\n** 2027-01-04 Monday\n*** Same\n*** Other\n*** Same\n*** End\n"
        self.write(2027, text)
        self.journal.edit_entry(dt.date(2027, 1, 4), "*** Same\n", 1, "*** Second\n")
        self.assertEqual(
            self.read(2027),
            "* 2027-01 January\n** 2027-01-04 Monday\n*** Same\n*** Other\n*** Second\n*** End\n",
        )
        self.journal.edit_entry(dt.date(2027, 1, 4), "*** Same\n", 0, "*** First\n")
        self.assertIn("*** First\n*** Other\n*** Second\n", self.read(2027))

    def test_rejected_edit_changes_nothing(self):
        self.write(2027, sample())
        for new_text in ("** day\n", "*** a\n** b\n", "*** a\n*** b\n", "plain text\n"):
            with self.subTest(new_text=new_text), self.assertRaises(EntryError):
                self.journal.edit_entry(dt.date(2027, 1, 4), "*** TODO Call the bank\n", 0, new_text)
        self.assertEqual(self.read(2027), sample())

    def test_edit_last_entry_without_final_newline(self):
        self.write(2027, sample().rstrip("\n"))
        self.journal.edit_entry(dt.date(2027, 3, 1), "*** March entry", 0, "*** March, edited\n")
        self.assertEqual(self.read(2027), sample().replace("March entry\n", "March, edited"))

    def test_permissions_and_symlink_preserved(self):
        real_dir = os.path.join(self.tmp, "real")
        os.mkdir(real_dir)
        real = os.path.join(real_dir, "personal-2027.org")
        with open(real, "w") as f:
            f.write(sample())
        os.chmod(real, 0o600)
        link = os.path.join(self.dir, "personal-2027.org")
        os.symlink(real, link)
        self.journal.edit_entry(dt.date(2027, 3, 1), "*** March entry\n", 0, "*** M\n")
        self.assertTrue(os.path.islink(link))
        self.assertEqual(stat.S_IMODE(os.stat(real).st_mode), 0o600)
        with open(real) as f:
            self.assertTrue(f.read().endswith("*** M\n"))
        self.assertEqual([n for n in os.listdir(real_dir)], ["personal-2027.org"])  # no temp left


# --- TODO toggle --------------------------------------------------------------


class ToggleTests(TempJournal):
    now = dt.datetime(2027, 1, 5, 14, 9)

    def test_toggle_function(self):
        self.assertEqual(
            toggle_todo("*** TODO Call\nbody\n", self.now),
            "*** DONE Call\nCLOSED: [2027-01-05 Tue 14:09]\nbody\n",
        )
        self.assertEqual(
            toggle_todo("*** DONE Call\nCLOSED: [2027-01-05 Tue 14:09]\nbody\n", self.now),
            "*** TODO Call\nbody\n",
        )
        self.assertEqual(toggle_todo("*** DONE Call\nbody\n", self.now), "*** TODO Call\nbody\n")
        self.assertEqual(
            toggle_todo("*** TODO X\nSCHEDULED: <2027-01-06 Wed>\n", self.now),
            "*** DONE X\nCLOSED: [2027-01-05 Tue 14:09] SCHEDULED: <2027-01-06 Wed>\n",
        )
        self.assertEqual(
            toggle_todo("*** DONE X\nCLOSED: [2027-01-05 Tue 14:09] SCHEDULED: <2027-01-06 Wed>\n", self.now),
            "*** TODO X\nSCHEDULED: <2027-01-06 Wed>\n",
        )
        with self.assertRaises(EntryError):
            toggle_todo("*** TODOS are not keywords\n", self.now)

    def test_toggle_in_file_round_trip(self):
        self.write(2027, sample("\r"))
        day = dt.date(2027, 1, 4)
        self.journal.toggle_todo(day, "*** TODO Call the bank\n", 0, self.now)
        self.assertEqual(
            self.read(2027),
            sample("\r").replace(
                "*** TODO Call the bank\r", "*** DONE Call the bank\rCLOSED: [2027-01-05 Tue 14:09]\r"
            ),
        )
        self.journal.toggle_todo(day, "*** DONE Call the bank\nCLOSED: [2027-01-05 Tue 14:09]\n", 0, self.now)
        self.assertEqual(self.read(2027), sample("\r"))


# --- Retries -----------------------------------------------------------------


class RetryTests(TempJournal):
    def test_retried_create_produces_one_entry(self):
        self.write(2027, sample())
        day = dt.date(2027, 3, 1)
        self.assertEqual(self.journal.create_entry("abc", day, "*** Once\n"), "created")
        self.assertEqual(self.journal.create_entry("abc", day, "*** Once\n"), "duplicate")
        # After a restart, too.
        again = Journal(self.dir, os.path.join(self.tmp, "state"))
        self.assertEqual(again.create_entry("abc", day, "*** Once\n"), "duplicate")
        self.assertEqual(self.read(2027).count("*** Once"), 1)

    def test_crash_after_write_before_marking_done(self):
        self.write(2027, sample() + "*** Written\n")
        ids_path = os.path.join(self.tmp, "state", "recent-ids.json")
        import time

        with open(ids_path, "w") as f:
            json.dump({"abc": {"state": "pending", "day": "2027-03-01",
                               "text": "*** Written\n", "t": time.time()}}, f)
        self.assertEqual(self.journal.create_entry("abc", dt.date(2027, 3, 1), "*** Written\n"), "duplicate")
        self.assertEqual(self.read(2027).count("*** Written"), 1)

    def test_reused_id_with_other_text_is_a_conflict(self):
        self.write(2027, sample())
        day = dt.date(2027, 3, 1)
        self.journal.create_entry("abc", day, "*** One\n")
        before = self.read(2027)
        with self.assertRaises(Conflict):
            self.journal.create_entry("abc", day, "*** Two\n")
        self.assertEqual(self.read(2027), before)

    def test_discard_removes_only_that_entry_for_good(self):
        self.write(2027, sample() + "*** Same\n")
        before, day = self.read(2027), dt.date(2027, 3, 1)
        self.journal.create_entry("abc", day, "*** Same\n")
        self.journal.discard_entry("abc", day, "*** Same\n", 1)
        self.assertEqual(self.read(2027), before)
        self.journal.discard_entry("abc", day, "*** Same\n", 1)  # a retry
        with self.assertRaises(Conflict):
            self.journal.create_entry("abc", day, "*** Same\n")  # a late create
        self.assertEqual(self.read(2027), before)

    def test_discard_without_knowing_if_the_create_arrived(self):
        self.write(2027, sample())
        before, day = self.read(2027), dt.date(2027, 3, 1)
        self.journal.create_entry("arrived", day, "*** One\n\n")
        self.journal.discard_entry("arrived", day, None, 0)
        self.journal.discard_entry("lost", day, None, 0)
        self.assertEqual(self.read(2027), before)
        self.journal.create_entry("edited", day, "*** Two\n")
        self.journal.edit_entry(day, "*** Two\n", 0, "*** Two, edited in Emacs\n")
        with self.assertRaises(Conflict):
            self.journal.discard_entry("edited", day, None, 0)
        self.assertIn("*** Two, edited in Emacs\n", self.read(2027))

    def test_edit_names_the_entry_it_saved(self):
        self.write(2027, sample() + "*** a\n*** b\n*** c")
        day = dt.date(2027, 3, 1)
        self.assertEqual(self.journal.edit_entry(day, "*** b\n", 0, "*** a\n"),
                         {"text": "*** a\n", "occurrence": 1})
        self.assertEqual(self.journal.edit_entry(day, "*** c", 0, "*** d\n"),
                         {"text": "*** d", "occurrence": 0})  # the file's last line, unterminated

    def test_crash_before_write(self):
        self.write(2027, sample())
        ids_path = os.path.join(self.tmp, "state", "recent-ids.json")
        import time

        with open(ids_path, "w") as f:
            json.dump({"abc": {"state": "pending", "day": "2027-03-01",
                               "text": "*** Lost\n", "t": time.time()}}, f)
        self.assertEqual(self.journal.create_entry("abc", dt.date(2027, 3, 1), "*** Lost\n"), "created")
        self.assertEqual(self.read(2027).count("*** Lost"), 1)

    def test_retry_keeps_the_written_time(self):
        # The client puts the time in the text and sends the date; a retry
        # sent hours later still goes to the original day with the original time.
        self.write(2027, sample())
        text = "*** Late night\n[2027-01-04 Mon 23:58]\n"
        self.journal.create_entry("late", dt.date(2027, 1, 4), text)
        self.assertIn("** 2027-01-04 Monday\n", self.read(2027))
        self.assertLess(self.read(2027).index("*** Late night"), self.read(2027).index("** 2027-01-06"))

    def test_state_dir_removed_while_running(self):
        self.write(2027, sample())
        shutil.rmtree(os.path.join(self.tmp, "state"))
        self.assertEqual(self.journal.create_entry("s1", dt.date(2027, 3, 1), "*** Still saves\n"), "created")
        self.assertEqual(self.journal.create_entry("s1", dt.date(2027, 3, 1), "*** Still saves\n"), "duplicate")
        self.assertEqual(self.read(2027), sample() + "*** Still saves\n")

    def test_bad_ids_rejected(self):
        for bad in ("", "has space", "x" * 101, None, "../etc"):
            with self.subTest(bad=bad), self.assertRaises(EntryError):
                self.journal.create_entry(bad, dt.date(2027, 1, 1), "*** x\n")


# --- Concurrency -------------------------------------------------------------


def _writer(directory, state_dir, worker, count):
    journal = Journal(directory, state_dir)
    for n in range(count):
        journal.create_entry(f"w{worker}-{n}", dt.date(2027, 1, 4 + n % 3), f"*** worker {worker} entry {n}\n")


class ConcurrencyTests(TempJournal):
    def test_simultaneous_writes_all_survive(self):
        self.write(2027, sample())
        state = os.path.join(self.tmp, "state")
        processes = [
            multiprocessing.get_context("fork").Process(target=_writer, args=(self.dir, state, w, 15))
            for w in range(4)
        ]
        threads = [threading.Thread(target=_writer, args=(self.dir, state, w, 15)) for w in range(4, 7)]
        for p in processes + threads:
            p.start()
        for p in processes + threads:
            p.join()
        self.assertTrue(all(p.exitcode == 0 for p in processes))
        after = self.read(2027)
        for w in range(7):
            for n in range(15):
                self.assertEqual(after.count(f"*** worker {w} entry {n}\n"), 1, (w, n))
        # Everything that was there is still there, in order.
        doc = Document(after)
        kept = "".join(
            "".join(b.lines) for b in doc.blocks if not b.lines[0].startswith("*** worker")
        )
        self.assertEqual(kept.replace("** 2027-01-05 Tuesday\n", ""), sample())

    def test_outside_change_during_save_is_not_lost(self):
        # Emacs or Syncthing writes the file while we work: start over.
        path = self.write(2027, sample())
        calls = []

        def change(doc):
            if not calls:
                with open(path, "a") as f:
                    f.write("*** From Emacs\n")
            calls.append(1)
            doc.add_entry(dt.date(2027, 3, 1), "*** From app\n")

        with self.journal._locked():
            self.journal._modify(2027, change)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.read(2027), sample() + "*** From Emacs\n*** From app\n")


if __name__ == "__main__":
    unittest.main()
