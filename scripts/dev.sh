#!/bin/sh
# Run the app against a fictional sample journal in dev-data/.
# The sample is generated on first run; delete dev-data/ to start over.
# Any JOURNAL_* variable already set (such as JOURNAL_HOST) is kept.
set -eu
cd "$(dirname "$0")/.."
if ! ls dev-data/personal-*.org >/dev/null 2>&1; then
  uv run python -m journal.sample dev-data
fi
export JOURNAL_DIR="$PWD/dev-data"
export JOURNAL_PATTERN="personal-{year}.org"
export JOURNAL_STATE_DIR="$PWD/dev-data/.state"
exec uv run journal
