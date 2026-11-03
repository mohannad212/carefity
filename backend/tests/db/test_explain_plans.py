"""
DB-12: every named query's plan on a realistic volume (prd/01 §13, prd/14 §3).

The volume seed (`scripts/seed_volume.py`) builds 50,000 users plus one target user with two
years of heavy history. Each catalogue statement then runs as `EXPLAIN (ANALYZE, BUFFERS,
FORMAT JSON)` for the target user, as the role that runs it in production, and fails if:

- any plan node is a `Seq Scan` on a table with more than 10,000 rows;
- it reads more shared buffers than its budget;
- it takes longer than its budget (20 ms unless stated).

Writes are measured inside a transaction that is rolled back. Seeding takes about a minute,
so this module runs only with `VOLUME_TESTS=1` (CI always sets it).
"""

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, TextClause, create_engine, text

from alembic import command
from app.db.queries import billing, body, coach, foods, identity, jobs, meals, ml, ops, sync
from app.db.queries import training as training_q
from app.db.queries.catalogue import CATALOGUE
from app.db.rls import set_request_user
from scripts.seed_volume import SERVING_MODEL, TARGET_EXERCISE, TARGET_USER, seed
from tests.db.conftest import alembic_config, scratch_database

pytestmark = pytest.mark.skipif(
    os.environ.get("VOLUME_TESTS") != "1", reason="set VOLUME_TESTS=1 to seed and run DB-12"
)

SEQ_SCAN_ROW_LIMIT = 10_000
DEFAULT_MS = 20.0
DEFAULT_BUFFERS = 1_000


@dataclass
class Budget:
    role: str = "app_api"
    ms: float = DEFAULT_MS
    buffers: int = DEFAULT_BUFFERS
    note: str = ""


# Only the exceptions are listed; everything else runs as app_api within 20 ms / 1,000 buffers.
BUDGETS: dict[str, Budget] = {
    "Q20": Budget(
        ms=30.0,
        buffers=2_000,
        note="typed food search: a trigram GIN scan reads many short posting pages; "
        "measured 13-25 ms and ~1,240 buffers (all cache hits) on the seed",
    ),
    "Q25": Budget(role="app_worker"),
    "Q26": Budget(role="app_worker"),
    "Q27": Budget(role="app_worker"),
    "Q29": Budget(role="app_worker"),
    "Q31": Budget(role="app_worker"),
    "Q32": Budget(
        role="app_worker",
        ms=100.0,
        buffers=5_000,
        note="offline evaluation job: one day of one version's events",
    ),
}


@dataclass
class Sample:
    """Parameters that make a statement do its realistic work for the target user."""

    values: dict[str, Any] = field(default_factory=dict)


@pytest.fixture(scope="module")
def volume_engine() -> Iterator[Engine]:
    with scratch_database() as url:
        command.upgrade(alembic_config(url), "head")
        eng = create_engine(url)
        with eng.begin() as conn:
            seed(conn)
        yield eng
        eng.dispose()


@pytest.fixture(scope="module")
def samples(volume_engine: Engine) -> dict[str, dict[str, Any]]:
    """Real keys from the seeded data, so every statement finds rows."""
    with volume_engine.connect() as conn:
        one = lambda sql: conn.execute(text(sql), {"u": TARGET_USER}).scalar()  # noqa: E731
        meal_ids = list(
            conn.execute(
                text("""SELECT id FROM nutrition.meal WHERE user_id = :u
                                             ORDER BY local_date DESC LIMIT 20"""),
                {"u": TARGET_USER},
            ).scalars()
        )
        last_meal = conn.execute(
            text("""SELECT local_date, occurred_at, id FROM nutrition.meal
            WHERE user_id = :u ORDER BY local_date DESC, occurred_at DESC, id DESC
            OFFSET 19 LIMIT 1"""),
            {"u": TARGET_USER},
        ).one()
        last_workout = conn.execute(
            text("""SELECT local_date, started_at FROM training.workout
            WHERE user_id = :u ORDER BY local_date DESC, started_at DESC OFFSET 19 LIMIT 1"""),
            {"u": TARGET_USER},
        ).one()
        plan_id = one("SELECT id FROM training.plan WHERE user_id = :u AND status = 'active'")
        session_ids = list(
            conn.execute(
                text("""SELECT id FROM training.plan_session
            WHERE user_id = :u AND plan_id = :p"""),
                {"u": TARGET_USER, "p": plan_id},
            ).scalars()
        )
        today = date.today()
        now = datetime.now(UTC)
        gtin = one("SELECT gtin FROM nutrition.food_barcode ORDER BY gtin LIMIT 1")
        label = one("SELECT label_key FROM nutrition.label_food_map ORDER BY 1 LIMIT 1")
    user = {"user_id": TARGET_USER}
    return {
        "Q1": {**user, "day": today},
        "Q2": {**user, "first_day": today - timedelta(days=6), "last_day": today},
        "Q3": {**user, "day": today},
        "Q4": {
            **user,
            "page_size": 20,
            "after_day": last_meal.local_date,
            "after_at": last_meal.occurred_at,
            "after_id": last_meal.id,
        },
        "Q5": {**user, "meal_ids": meal_ids},
        "Q6": user,
        "Q7": {**user, "feature": "coach_message", "period": today, "limit": 5},
        "Q8": user,
        "Q9": {**user, "token_hash": bytes.fromhex(uuid.UUID(str(TARGET_USER)).hex)},
        "Q10": {**user, "window": timedelta(days=30), "limit": 40},
        "Q11": user,
        "Q12": user,
        "Q13": {**user, "day": today},
        "Q14": {**user, "plan_id": plan_id, "session_ids": session_ids},
        "Q15": {**user, "exercise_id": TARGET_EXERCISE, "limit": 5},
        "Q16": {**user, "exercise_id": TARGET_EXERCISE},
        "Q17": {
            **user,
            "page_size": 20,
            "after_day": last_workout.local_date,
            "after_at": last_workout.started_at,
        },
        "Q18": {**user, "window": timedelta(days=90)},
        "Q19": user,
        "Q20": {**user, "query": "chicken grilled", "prefix": "my"},
        "Q21": {"gtin": gtin},
        "Q22": {"label_key": label, "cooking_method": "grilled"},
        "Q23": {**user, "limit": 20},
        "Q24": user,
        "Q25": {"worker": "explain", "batch": 25, "kinds": ["seed"]},
        "Q26": {"batch": 50},
        "Q27": {**user, "today": today},
        "Q28": {**user, "since": now - timedelta(days=7)},
        "Q29": {
            "provider": "revenuecat",
            "event_id": "evt-new",
            "event_type": "RENEWAL",
            "event_at": now,
            "app_user_id": TARGET_USER,
            "payload": "{}",
            "batch": 25,
        },
        "Q30": {**user, "since": now - timedelta(days=1)},
        "Q31": {},
        "Q32": {"version_id": SERVING_MODEL, "since": now - timedelta(days=1), "until": now},
        "Q33": {"bucket": "login:ip:198.51.100.1", "window_start": now.replace(second=0)},
        "Q34": user,
        "Q35": user,
    }


def _walk(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield node
    for child in node.get("Plans", []):
        yield from _walk(child)


def _explain(
    conn: Connection, statement: TextClause, role: str, params: dict[str, Any]
) -> dict[str, Any]:
    conn.execute(text(f"SET LOCAL ROLE {role}"))
    if role == "app_api":
        set_request_user(conn, TARGET_USER)
    sql = "EXPLAIN (ANALYZE, BUFFERS, VERBOSE, FORMAT JSON) " + str(statement.compile())
    bound = {k: v for k, v in params.items() if f":{k}" in statement.text}
    plan = conn.execute(text(sql), bound).scalar_one()[0]
    conn.execute(text("RESET ROLE"))
    return plan


def _big_seq_scans(conn: Connection, plan: dict[str, Any]) -> list[str]:
    found = []
    for node in _walk(plan["Plan"]):
        if node["Node Type"] == "Seq Scan":
            relation = f"{node['Schema']}.{node['Relation Name']}"
            rows = conn.execute(
                text("SELECT reltuples FROM pg_class WHERE oid = CAST(:r AS regclass)"),
                {"r": relation},
            ).scalar()
            if rows > SEQ_SCAN_ROW_LIMIT:
                found.append(f"{relation} ({int(rows)} rows)")
    return found


def _cases() -> list[tuple[str, int]]:
    return [(number, i) for number, statements in CATALOGUE.items() for i in range(len(statements))]


@pytest.mark.parametrize(("number", "index"), _cases(), ids=[f"{n}.{i}" for n, i in _cases()])
def test_db12_query_plan_is_indexed_and_within_budget(volume_engine, samples, number, index):
    statement = CATALOGUE[number][index]
    budget = BUDGETS.get(number, Budget())
    with volume_engine.connect() as conn:
        with conn.begin() as tx:
            _explain(conn, statement, budget.role, samples[number])  # warm the cache once
            plan = _explain(conn, statement, budget.role, samples[number])
            scans = _big_seq_scans(conn, plan)
            tx.rollback()
    top = plan["Plan"]
    buffers = top.get("Shared Hit Blocks", 0) + top.get("Shared Read Blocks", 0)
    ms = plan["Execution Time"]
    print(f"{number}.{index}: {ms:.2f} ms, {buffers} buffers")
    assert not scans, f"{number}: Seq Scan on {', '.join(scans)}"
    assert buffers <= budget.buffers, f"{number}: {buffers} buffers > {budget.buffers}"
    assert ms <= budget.ms, f"{number}: {ms:.1f} ms > {budget.ms} ms"


def test_db12_control_a_missing_index_is_caught(volume_engine, samples):
    """Without ix_job__ready, taking jobs has no index to use and must be flagged."""
    with volume_engine.connect() as conn:
        with conn.begin() as tx:
            conn.execute(text("DROP INDEX ops.ix_job__ready"))
            plan = _explain(conn, CATALOGUE["Q25"][0], "app_worker", samples["Q25"])
            scans = _big_seq_scans(conn, plan)
            tx.rollback()
    assert scans == ["ops.job (50000 rows)"]


def test_db12_every_catalogue_number_has_a_sample(samples):
    assert set(samples) == set(CATALOGUE)


def test_db4_deleting_the_heavy_target_user_takes_under_five_seconds(volume_engine):
    """prd/14 DB-4: two years of history (meals, sets, messages, recognitions) gone in < 5 s."""
    import time

    from app.db.queries.jobs import ClaimedJob
    from app.db.session import Database
    from app.identity.deletion import delete_account
    from app.worker import WorkerContext

    with volume_engine.connect() as conn:
        before = conn.execute(
            text("SELECT count(*) FROM nutrition.meal WHERE user_id = :u"), {"u": TARGET_USER}
        ).scalar()
    assert before > 2000
    job = ClaimedJob(uuid.uuid4(), "delete_account", {"user_id": str(TARGET_USER)}, None, 1)
    started = time.perf_counter()
    delete_account(WorkerContext(Database(volume_engine)), job)
    elapsed = time.perf_counter() - started
    with volume_engine.connect() as conn:
        tables = conn.execute(text("""SELECT table_schema || '.' || table_name
            FROM information_schema.columns WHERE column_name = 'user_id'
             AND table_schema IN ('identity','coach','nutrition','training','body','billing',
                                  'ml','ops')""")).scalars().all()
        left = {
            t: n
            for t in tables
            if (
                n := conn.execute(
                    text(f"SELECT count(*) FROM {t} WHERE user_id = :u"), {"u": TARGET_USER}
                ).scalar()
            )
        }
    print(f"DB-4: deleted the target user in {elapsed:.2f} s")
    assert left == {}
    assert elapsed < 5.0


def test_db14_migrations_go_down_and_up_on_the_seeded_database(volume_engine):
    url = volume_engine.url.render_as_string(hide_password=False)
    config = alembic_config(url)
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    with volume_engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM ml.label")).scalar() == 101


# Keep the imports the samples rely on referenced, so a renamed query fails loudly here.
_QUERY_MODULES = (billing, body, coach, foods, identity, jobs, meals, ml, ops, sync, training_q)
