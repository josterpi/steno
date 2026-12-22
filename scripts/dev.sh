#!/bin/sh
# Run the app against a fictional sample journal in dev-data/.
# The sample is generated on first run; delete dev-data/ to start over.
# Any STENO_* variable already set (such as STENO_HOST) is kept.
set -eu
cd "$(dirname "$0")/.."
if ! ls dev-data/personal-*.org >/dev/null 2>&1; then
  uv run python -m steno.sample dev-data
fi
export STENO_DIR="$PWD/dev-data"
export STENO_PATTERN="personal-{year}.org"
export STENO_STATE_DIR="$PWD/dev-data/.state"
exec uv run steno
