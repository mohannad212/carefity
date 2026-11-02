"""
Baseline migration, part 1 (M1 S2): extensions, roles, schemas and helper functions.

Covers DB-14 (migrations up/down/up) and the first half of DB-13 (`ensure_partitions`
creates the months ahead) from prd/14 §3, plus the prd/01 §3.1, §16.1 and §17.4 details.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from alembic import command
from tests.db.conftest import alembic_config, scratch_database

SCHEMAS = {"identity", "coach", "nutrition", "training", "body", "billing", "ml", "ops"}

# Every schema object the migration owns, so up/down/up can be compared exactly.
SNAPSHOT_SQL = text("""
    SELECT 'schema', n.nspname, pg_get_userbyid(n.nspowner)
      FROM pg_namespace n WHERE n.nspname = ANY(:schemas)
    UNION ALL
    SELECT 'function',
           format('%s.%s(%s)', n.nspname, p.proname, pg_get_function_identity_arguments(p.oid)),
           pg_get_userbyid(p.proowner)
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = ANY(:schemas)
    UNION ALL
    SELECT c.relkind::text, n.nspname || '.' || c.relname, pg_get_userbyid(c.relowner)
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = ANY(:schemas)
    ORDER BY 1, 2
    """)


def _snapshot(url: str) -> list[tuple[str, str, str]]:
    eng = create_engine(url)
    try:
        with eng.connect() as conn:
            rows = conn.execute(SNAPSHOT_SQL, {"schemas": list(SCHEMAS)}).all()
            return [tuple(row) for row in rows]
    finally:
        eng.dispose()


@pytest.fixture
def conn(engine: Engine):
    """A connection whose work is rolled back after the test."""
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


# ---- DB-14: up, down, up ----


def test_migrations_go_up_down_and_up_to_the_same_schema():
    with scratch_database() as url:
        config = alembic_config(url)
        command.upgrade(config, "head")
        first = _snapshot(url)
        command.downgrade(config, "base")
        assert _snapshot(url) == []
        command.upgrade(config, "head")
        assert _snapshot(url) == first
    assert {name for kind, name, _ in first if kind == "schema"} == SCHEMAS


# ---- Schemas, ownership, extensions ----


def test_every_schema_and_helper_is_owned_by_app_owner(migrated_url):
    owners = {owner for _, _, owner in _snapshot(migrated_url)}
    assert owners == {"app_owner"}


def test_the_extensions_are_installed(conn: Connection):
    installed = set(conn.execute(text("SELECT extname FROM pg_extension")).scalars())
    assert {"citext", "pg_trgm", "unaccent", "pg_stat_statements"} <= installed


# ---- Roles and timeouts (prd/01 §16.1, §17.4) ----


def test_roles_exist_without_login_and_only_the_cross_user_roles_bypass_rls(conn: Connection):
    rows = conn.execute(text("""
        SELECT rolname, rolcanlogin, rolbypassrls FROM pg_roles
         WHERE rolname IN ('app_owner', 'app_api', 'app_worker', 'app_readonly')
        """)).all()
    assert {name: (login, bypass) for name, login, bypass in rows} == {
        "app_owner": (False, False),
        "app_api": (False, False),
        "app_worker": (False, True),
        "app_readonly": (False, True),
    }


def test_role_timeouts_match_the_spec(conn: Connection):
    rows = conn.execute(text("""
        SELECT r.rolname, unnest(s.setconfig)
          FROM pg_db_role_setting s JOIN pg_roles r ON r.oid = s.setrole
         WHERE s.setdatabase = 0 AND r.rolname LIKE 'app_%'
        """)).all()
    settings: dict[str, set[str]] = {}
    for role, setting in rows:
        settings.setdefault(role, set()).add(setting)
    assert settings == {
        "app_api": {
            "statement_timeout=3s",
            "lock_timeout=1s",
            "idle_in_transaction_session_timeout=10s",
        },
        "app_worker": {
            "statement_timeout=60s",
            "lock_timeout=5s",
            "idle_in_transaction_session_timeout=60s",
        },
        "app_owner": {"idle_in_transaction_session_timeout=60s"},
    }


# ---- Helpers (prd/01 §3.1) ----


def test_f_unaccent_strips_accents_and_can_back_an_index(conn: Connection):
    assert conn.execute(text("SELECT ops.f_unaccent('Crème brûlée à la Señora')")).scalar() == (
        "Creme brulee a la Senora"
    )
    conn.execute(text("CREATE TEMP TABLE dish (name text)"))
    conn.execute(text("CREATE INDEX ON dish (ops.f_unaccent(name))"))


def test_touch_updated_at_moves_the_timestamp_on_update(engine: Engine):
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE ops.touch_probe (id int, updated_at timestamptz)"))
        conn.execute(text("""
            CREATE TRIGGER trg_touch_probe_touch BEFORE UPDATE ON ops.touch_probe
            FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at()
            """))
        conn.execute(text("INSERT INTO ops.touch_probe VALUES (1, '2000-01-01T00:00:00Z')"))
    try:
        with engine.begin() as conn:
            conn.execute(text("UPDATE ops.touch_probe SET id = 2"))
            touched = conn.execute(text("SELECT updated_at FROM ops.touch_probe")).scalar()
        assert abs(touched - datetime.now(UTC)).total_seconds() < 60
    finally:
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE ops.touch_probe"))


# ---- DB-13 (part 1): ensure_partitions ----


def _month_starts(conn: Connection, count: int) -> list[str]:
    return list(
        conn.execute(
            text("""
        SELECT to_char(date_trunc('month', now() AT TIME ZONE 'UTC') + make_interval(months => i),
                       'YYYYMM')
          FROM generate_series(0, :last) AS i
        """),
            {"last": count - 1},
        ).scalars()
    )


def test_ensure_partitions_creates_this_month_and_three_ahead_with_utc_bounds(conn: Connection):
    conn.execute(text("SET LOCAL ROLE app_owner"))  # real partitioned tables belong to it
    conn.execute(text("""
        CREATE TABLE ops.event_probe (created_at timestamptz NOT NULL)
          PARTITION BY RANGE (created_at)
        """))

    assert conn.execute(text("SELECT ops.ensure_partitions('ops.event_probe')")).scalar() == 4

    parts = conn.execute(text("""
        SELECT c.relname, pg_get_expr(c.relpartbound, c.oid)
          FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
         WHERE i.inhparent = 'ops.event_probe'::regclass ORDER BY 1
        """)).all()
    assert [name for name, _ in parts] == [f"event_probe_p{m}" for m in _month_starts(conn, 4)]
    first, second = _month_starts(conn, 2)
    conn.execute(text("SET LOCAL TIME ZONE 'UTC'"))
    bound = conn.execute(
        text("SELECT pg_get_expr(relpartbound, oid) FROM pg_class WHERE relname = :name"),
        {"name": f"event_probe_p{first}"},
    ).scalar()
    assert bound == (
        f"FOR VALUES FROM ('{first[:4]}-{first[4:]}-01 00:00:00+00') "
        f"TO ('{second[:4]}-{second[4:]}-01 00:00:00+00')"
    )


def test_ensure_partitions_is_idempotent_and_fills_only_gaps(conn: Connection):
    conn.execute(text("SET LOCAL ROLE app_owner"))  # real partitioned tables belong to it
    conn.execute(text("""
        CREATE TABLE ops.gap_probe (created_at timestamptz NOT NULL) PARTITION BY RANGE (created_at)
        """))
    assert conn.execute(text("SELECT ops.ensure_partitions('ops.gap_probe', 1)")).scalar() == 2
    assert conn.execute(text("SELECT ops.ensure_partitions('ops.gap_probe', 1)")).scalar() == 0
    assert conn.execute(text("SELECT ops.ensure_partitions('ops.gap_probe', 3)")).scalar() == 2


def test_a_row_outside_every_partition_fails_loudly(conn: Connection):
    conn.execute(text("SET LOCAL ROLE app_owner"))  # real partitioned tables belong to it
    conn.execute(text("""
        CREATE TABLE ops.edge_probe (created_at timestamptz NOT NULL)
          PARTITION BY RANGE (created_at)
        """))
    conn.execute(text("SELECT ops.ensure_partitions('ops.edge_probe', 0)"))
    with pytest.raises(DBAPIError, match="no partition of relation"):
        with conn.begin_nested():
            conn.execute(text("INSERT INTO ops.edge_probe VALUES ('1999-01-01T00:00:00Z')"))


def test_ensure_partitions_refuses_a_plain_table(conn: Connection):
    conn.execute(text("SET LOCAL ROLE app_owner"))
    conn.execute(text("CREATE TABLE ops.plain_probe (created_at timestamptz)"))
    with pytest.raises(DBAPIError, match="is not a partitioned table"):
        with conn.begin_nested():
            conn.execute(text("SELECT ops.ensure_partitions('ops.plain_probe')"))
