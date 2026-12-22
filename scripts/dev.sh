#!/bin/sh
# Run the app against a development copy of the work journal.
# The original is only read, to make the copy; the app never sees it.
set -eu
cd "$(dirname "$0")/.."
mkdir -p dev-data
if [ ! -f dev-data/journal-2026.org ]; then
  cp "${JOURNAL_SAMPLE:-$HOME/org/journal-2026.org}" dev-data/journal-2026.org
fi
export JOURNAL_DIR="$PWD/dev-data"
export JOURNAL_PATTERN="journal-{year}.org"
export JOURNAL_STATE_DIR="$PWD/dev-data/.state"
exec uv run journal
