#!/usr/bin/env bash
# Lint every migration's SQL with squawk (prd/01 §18, prd/11 §5.1).
#
# Alembic prints the SQL offline (no database needed). Alembic's own bookkeeping
# table, alembic_version, is cut out first: it's Alembic's VARCHAR, not ours, and
# keeping it would mean switching off prefer-text-field, which our tables need.
set -euo pipefail
cd "$(dirname "$0")/.."
sql="$(mktemp -t carefity-migrations.XXXXXX).sql"
trap 'rm -f "$sql"' EXIT
alembic upgrade head --sql 2>/dev/null \
  | awk '/^CREATE TABLE alembic_version/ {skip=1} skip && /^\);/ {skip=0; next} !skip' > "$sql"
grep -q 'Running upgrade' "$sql" || { echo "no migration SQL was generated" >&2; exit 1; }
squawk --config .squawk.toml "$sql"
