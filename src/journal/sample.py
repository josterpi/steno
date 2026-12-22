"""Write a fictional sample journal, for development and demos.

    uv run python -m journal.sample DIR [--days N] [--newline cr|lf|crlf]

Creates personal-{year}.org files in DIR covering the N days up to yesterday
(default: from 1 January last year), so scrolling back crosses a year file.
Refuses to overwrite existing files. The content is made up.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import random
import sys

from .org import MONTHS, WEEKDAYS, org_timestamp

HEADINGS = [
    "Coffee with Sam", "Walked the river trail", "Fixed the bike's back brake",
    "Read on the porch", "Grocery run", "Called Mom", "Planning the garden",
    "Rainy morning", "Bread experiment", "Library visit", "Long run",
    "Thinking about the trip", "Cleaned out the garage", "Dinner with friends",
    "Started a new book", "Dentist", "Fixed the leaky tap", "Notes from the talk",
    "Birdwatching at the lake", "Movie night",
]
BODIES = [
    "Better than expected.",
    "Need to remember to do this again next month.",
    "It took twice as long as I planned, which is about right.",
    "Quiet, which was what I needed.",
    "Sam recommended a book about rivers. Writing it down before I forget.",
    "The sourdough rose this time. Longer proof, warmer spot.",
]
LISTS = [
    ["eggs", "flour", "apples", "coffee"],
    ["check tyre pressure", "oil the chain", "new bell"],
    ["tomatoes", "basil", "beans", "marigolds by the fence"],
]
TODOS = [
    "Renew library card", "Book the campsite", "Return the drill to Pat",
    "Order seeds", "Back up the laptop", "Write to Aunt June",
]


def entry(rng: random.Random, when: dt.datetime) -> list[str]:
    roll = rng.random()
    if roll < 0.12:
        lines = [f"*** TODO {rng.choice(TODOS)}"]
        if rng.random() < 0.5:
            lines.append(rng.choice(BODIES))
        return lines
    if roll < 0.2:
        closed = when + dt.timedelta(hours=rng.randint(1, 6))
        return [f"*** DONE {rng.choice(TODOS)}", f"CLOSED: {org_timestamp(closed)}"]
    heading = f"*** {rng.choice(HEADINGS)}"
    if rng.random() < 0.1:
        heading = f"{heading:<46} :{rng.choice(['family', 'outside', 'home'])}:"
    lines = [heading, org_timestamp(when)]
    if rng.random() < 0.6:
        lines.append(rng.choice(BODIES))
    if rng.random() < 0.2:
        items = rng.choice(LISTS)
        box = rng.random() < 0.5
        lines += [f"- [{'X' if box and rng.random() < 0.5 else ' '}] {i}" if box else f"- {i}" for i in items]
    if rng.random() < 0.05:
        lines += ["**** Later", "Came back to this in the evening."]
    return lines


def journal_lines(start: dt.date, end: dt.date, seed: int = 7) -> dict[int, list[str]]:
    rng = random.Random(seed)
    files: dict[int, list[str]] = {}
    month = None
    day = start
    while day <= end:
        lines = files.setdefault(day.year, ["#+STARTUP: show2levels", ""])
        busy = 0.55 if day.weekday() >= 5 else 0.8
        if rng.random() < busy:
            if (day.year, day.month) != month:
                month = (day.year, day.month)
                lines.append(f"* {day:%Y-%m} {MONTHS[day.month - 1]}")
            lines.append(f"** {day.isoformat()} {WEEKDAYS[day.weekday()]}")
            if rng.random() < 0.04:
                lines.append("Slept badly. Short day.")
            when = dt.datetime.combine(day, dt.time(7, rng.randint(0, 59)))
            for _ in range(rng.randint(1, 4)):
                lines += entry(rng, when)
                when += dt.timedelta(minutes=rng.randint(40, 200))
        day += dt.timedelta(days=1)
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("directory")
    parser.add_argument("--days", type=int, help="days of journal (default: since 1 January last year)")
    parser.add_argument("--newline", choices=["lf", "cr", "crlf"], default="lf")
    args = parser.parse_args(argv)

    end = dt.date.today() - dt.timedelta(days=1)
    start = end - dt.timedelta(days=args.days - 1) if args.days else dt.date(end.year - 1, 1, 1)
    newline = {"lf": "\n", "cr": "\r", "crlf": "\r\n"}[args.newline]
    files = journal_lines(start, end)

    os.makedirs(args.directory, exist_ok=True)
    paths = {year: os.path.join(args.directory, f"personal-{year}.org") for year in files}
    existing = [p for p in paths.values() if os.path.exists(p)]
    if existing:
        print(f"Not overwriting: {', '.join(existing)}", file=sys.stderr)
        return 1
    for year, lines in files.items():
        with open(paths[year], "w", newline="") as f:
            f.write(newline.join(lines) + newline)
        print(paths[year])
    return 0


if __name__ == "__main__":
    sys.exit(main())
