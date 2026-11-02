"""Carefity baseline schema (prd/01).

Built up across the M1 steps, and frozen when M1 closes; every later change is a new
migration.

This file sets up the frame (M1 S2): the extensions, the four roles and their timeouts, the
eight domain schemas, and the helper functions every table relies on. The tables, policies
and grants are plain SQL, one file per domain in `alembic/baseline/`, run in file-name order
as app_owner (M1 S3 onwards).

Revision ID: 0001_baseline
Revises:
Create Date: 2026-11-02
"""

import json
from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0001_baseline"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BASELINE_SQL = Path(__file__).resolve().parents[1] / "baseline"
FOOD101_LABELS = Path(__file__).resolve().parents[2] / "models" / "labels_food101.json"

SCHEMAS = ("identity", "coach", "nutrition", "training", "body", "billing", "ml", "ops")
APP_ROLES = ("app_api", "app_worker", "app_readonly")

# Role-level timeouts (prd/01 §17.4). The migration role's lock_timeout is set per session
# by alembic/env.py, with retries.
ROLE_TIMEOUTS = {
    "app_api": {
        "statement_timeout": "3s",
        "lock_timeout": "1s",
        "idle_in_transaction_session_timeout": "10s",
    },
    "app_worker": {
        "statement_timeout": "60s",
        "lock_timeout": "5s",
        "idle_in_transaction_session_timeout": "60s",
    },
    "app_owner": {"idle_in_transaction_session_timeout": "60s"},
}


def _create_role(name: str, options: str) -> None:
    # Roles belong to the whole server, not to this database, so another database on the
    # same server (a test database, say) may already have made them. The attributes are set
    # either way, so an existing role always ends up exactly as specified.
    op.execute(f"""
        DO $$ BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{name}') THEN
            CREATE ROLE {name};
          END IF;
        END $$
        """)
    op.execute(f"ALTER ROLE {name} {options}")


def upgrade() -> None:
    # ---- Extensions (prd/01 §3.1); created by the connecting role, before SET ROLE ----
    for extension in ("citext", "pg_trgm", "unaccent", "pg_stat_statements"):
        op.execute(f"CREATE EXTENSION IF NOT EXISTS {extension}")

    # ---- Roles (prd/01 §16.1). No LOGIN: deployments grant them to login users. ----
    _create_role("app_owner", "NOLOGIN NOBYPASSRLS")
    _create_role("app_api", "NOLOGIN NOBYPASSRLS")
    _create_role("app_worker", "NOLOGIN BYPASSRLS")
    # Read-only debugging and analytics read across users, so the owner policies would hide
    # every row from them (Resolved questions, 2026-11-02). Its table and column grants are
    # what keep body photos and raw extractions out of reach.
    _create_role("app_readonly", "NOLOGIN BYPASSRLS")
    for role, timeouts in ROLE_TIMEOUTS.items():
        for setting, value in timeouts.items():
            op.execute(f"ALTER ROLE {role} SET {setting} = '{value}'")

    # app_owner owns every schema and object (prd/01 §16.1), so the rest of the baseline
    # runs as app_owner. It needs CREATE on this database to make the schemas.
    op.execute("""
        DO $$ BEGIN
          EXECUTE format('GRANT CREATE ON DATABASE %I TO app_owner', current_database());
        END $$
        """)
    op.execute("GRANT app_owner TO CURRENT_USER")
    op.execute("SET LOCAL ROLE app_owner")

    # ---- Schemas by domain (prd/01 §2.1) ----
    for schema in SCHEMAS:
        op.execute(f"CREATE SCHEMA {schema}")
        op.execute(f"GRANT USAGE ON SCHEMA {schema} TO {', '.join(APP_ROLES)}")

    # ---- Helpers (prd/01 §3.1) ----
    # unaccent() is STABLE, so it can't be used in a generated column or an index directly.
    # Naming the dictionary explicitly makes the wrapper safely IMMUTABLE.
    op.execute("""
        CREATE FUNCTION ops.f_unaccent(text) RETURNS text
          LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
          RETURN public.unaccent('public.unaccent'::regdictionary, $1)
        """)
    op.execute("""
        CREATE FUNCTION ops.touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN NEW.updated_at := now(); RETURN NEW; END $$
        """)

    # Monthly partitions (prd/01 §14), used where pg_partman isn't offered. Creates the
    # current month's partition and the next `months_ahead`, named <table>_pYYYYMM, with
    # UTC month bounds. Returns how many it created, so a daily job can log the number.
    # There's no DEFAULT partition on purpose: a missing month must fail loudly.
    # SECURITY DEFINER: the daily job runs as app_worker, but the partitions must belong to
    # app_owner like their parent, and only app_owner may create tables in the schemas.
    op.execute("""
        CREATE FUNCTION ops.ensure_partitions(parent regclass, months_ahead integer DEFAULT 3)
          RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, pg_temp AS $$
        DECLARE
          parent_schema text;
          parent_name   text;
          first_month   date := date_trunc('month', now() AT TIME ZONE 'UTC')::date;
          month_start   date;
          partition     text;
          created       integer := 0;
        BEGIN
          SELECT n.nspname, c.relname INTO parent_schema, parent_name
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE c.oid = parent;
          IF NOT EXISTS (SELECT 1 FROM pg_partitioned_table WHERE partrelid = parent) THEN
            RAISE EXCEPTION '% is not a partitioned table', parent;
          END IF;
          FOR i IN 0..months_ahead LOOP
            month_start := (first_month + make_interval(months => i))::date;
            partition := format('%s_p%s', parent_name, to_char(month_start, 'YYYYMM'));
            IF to_regclass(format('%I.%I', parent_schema, partition)) IS NULL THEN
              EXECUTE format(
                'CREATE TABLE %I.%I PARTITION OF %s FOR VALUES FROM (%L) TO (%L)',
                parent_schema, partition, parent,
                month_start::text || ' 00:00:00+00',
                (month_start + interval '1 month')::date::text || ' 00:00:00+00');
              created := created + 1;
            END IF;
          END LOOP;
          RETURN created;
        END $$
        """)
    op.execute("REVOKE EXECUTE ON FUNCTION ops.ensure_partitions(regclass, integer) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION ops.ensure_partitions(regclass, integer) TO app_worker")

    # ---- Tables, policies and grants, one file per domain ----
    for sql_file in sorted(BASELINE_SQL.glob("*.sql")):
        op.execute(sql_file.read_text())

    _seed_food101_labels()

    op.execute("RESET ROLE")


def _seed_food101_labels() -> None:
    """The classifier's Food-101 vocabulary (prd/01 §6.2), from the committed label map."""
    names = sorted(json.loads(FOOD101_LABELS.read_text()).values())
    rows = ",\n".join(
        f"('food101/{name}', 'food101', '{name.replace('_', ' ').capitalize()}')" for name in names
    )
    op.execute(f"INSERT INTO ml.label (key, taxonomy, display_name) VALUES\n{rows}")


def downgrade() -> None:
    # Roles and extensions stay: roles belong to the server and may serve other databases,
    # and the extensions are harmless and re-created with IF NOT EXISTS.
    for schema in reversed(SCHEMAS):
        op.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    op.execute("""
        DO $$ BEGIN
          EXECUTE format('REVOKE CREATE ON DATABASE %I FROM app_owner', current_database());
        END $$
        """)
