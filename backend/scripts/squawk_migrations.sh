#!/usr/bin/env bash
# Lint every migration's SQL with squawk (prd/01 §18, prd/11 §5.1).
#
# Alembic prints each migration's SQL offline (no database needed), one file per revision, so
# squawk judges every migration on its own: run together, the later migrations would make it
# treat the baseline's one transaction as a re-runnable script. Alembic's own bookkeeping
# table, alembic_version, is cut out first: it's Alembic's VARCHAR, not ours, and keeping it
# would mean switching off prefer-text-field, which our tables need.
set -euo pipefail
cd "$(dirname "$0")/.."
dir="$(mktemp -d -t carefity-migrations.XXXXXX)"
trap 'rm -rf "$dir"' EXIT
previous=base
for revision in $(alembic history 2>/dev/null | awk '{print $3}' | tr -d ',' | awk '{l[NR]=$0} END {for (i = NR; i > 0; i--) print l[i]}'); do
  alembic upgrade "$previous:$revision" --sql 2>/dev/null \
    | awk '/^CREATE TABLE alembic_version/ {skip=1} skip && /^\);/ {skip=0; next} !skip' \
    > "$dir/$revision.sql"
  grep -q 'Running upgrade' "$dir/$revision.sql" || { echo "no SQL for $revision" >&2; exit 1; }
  previous=$revision
done
squawk --config .squawk.toml "$dir"/*.sql
