"""
Named queries Q1-Q17 (M1 S7, prd/01 §12.2).

Each query runs as `app_api`, scoped to user A, over data that also holds user B's rows, and
must return exactly the rows the screen needs, in the right order. Whether each one uses its
index on a realistic volume is DB-12 (M1 S9).
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Connection, Engine, text

from app.core.uuid7 import new_id
from app.db.queries import billing, coach, identity, meals, training
from app.db.queries.catalogue import CATALOGUE
from app.db.queries.identity import RotationOutcome
from app.db.rls import set_request_user

MONDAY = date(2026, 11, 2)


@pytest.fixture
def conn(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


def _as_api(conn: Connection, user_id: uuid.UUID | None = None) -> None:
    conn.execute(text("SET LOCAL ROLE app_api"))
    if user_id is not None:
        set_request_user(conn, user_id)


def _user(conn: Connection, email: str) -> uuid.UUID:
    user_id = new_id()
    conn.execute(
        text("""INSERT INTO identity.app_user (id, email, display_name, birth_date,
        password_hash) VALUES (:id, :e, 'T', '1990-01-01', 'argon2-hash')"""),
        {"id": user_id, "e": email},
    )
    return user_id


def _food(conn: Connection) -> uuid.UUID:
    food_id = new_id()
    conn.execute(
        text("""INSERT INTO nutrition.food (id, source, name, kcal, protein_g, carbs_g,
        fat_g, quality) VALUES (:id, 'usda_foundation', 'Oats', 380, 13, 66, 7, 'lab')"""),
        {"id": food_id},
    )
    return food_id


def _log_meal(
    conn: Connection, user_id, food_id, day: date, hour: int, kcal: int, items: int = 1
) -> uuid.UUID:
    """A meal saved through the real write path (lock, write, recompute)."""
    meal_id = new_id()
    meals.lock_days(conn, user_id, [day])
    conn.execute(
        text("""INSERT INTO nutrition.meal (user_id, id, occurred_at, local_date,
        meal_type, source) VALUES (:u, :id, :at, :d, 'snack', 'search')"""),
        {
            "u": user_id,
            "id": meal_id,
            "d": day,
            "at": datetime(day.year, day.month, day.day, hour, tzinfo=UTC),
        },
    )
    for position in range(items):
        conn.execute(
            text("""INSERT INTO nutrition.meal_item (user_id, id, meal_id, food_id,
            display_name, quantity_g, kcal, protein_g, carbs_g, fat_g, position)
            VALUES (:u, :id, :m, :f, 'Oats', 50, :k, 6, 33, 3, :p)"""),
            {"u": user_id, "id": new_id(), "m": meal_id, "f": food_id, "k": kcal, "p": position},
        )
    meals.recompute_meal(conn, user_id, meal_id)
    meals.recompute_days(conn, user_id, [day])
    return meal_id


# ---- The catalogue ----


def test_the_catalogue_lists_q1_to_q17_and_q25():
    assert set(CATALOGUE) == {f"Q{n}" for n in range(1, 18)} | {"Q25"}


# ---- Q1-Q5: dashboard and history ----


@pytest.fixture
def diary(conn: Connection) -> dict:
    food = _food(conn)
    a, b = _user(conn, "a@example.com"), _user(conn, "b@example.com")
    ids = {"a": a, "b": b, "meals": {}}
    for offset, day_kcals in enumerate(([300, 500], [], [250, 250, 400])):
        day = MONDAY + timedelta(days=offset)
        ids["meals"][day] = [
            _log_meal(conn, a, food, day, hour=8 + 4 * i, kcal=k, items=i + 1)
            for i, k in enumerate(day_kcals)
        ]
    ids["b_meal"] = _log_meal(conn, b, food, MONDAY, hour=9, kcal=999)
    return ids


def test_q1_todays_totals(conn: Connection, diary):
    _as_api(conn, diary["a"])
    row = meals.day_totals(conn, diary["a"], MONDAY)
    assert (row.kcal, row.meal_count) == (Decimal(1300), 2)  # 300x1 item + 500x2 items
    assert meals.day_totals(conn, diary["a"], MONDAY + timedelta(days=1)) is None


def test_q2_the_week_returns_only_days_with_entries(conn: Connection, diary):
    _as_api(conn, diary["a"])
    rows = meals.week(conn, diary["a"], MONDAY, MONDAY + timedelta(days=6))
    assert [(r.local_date, r.kcal) for r in rows] == [
        (MONDAY, Decimal(1300)),
        (MONDAY + timedelta(days=2), Decimal(1950)),
    ]


def test_q3_todays_meals_newest_first_and_only_mine(conn: Connection, diary):
    _as_api(conn, diary["a"])
    rows = meals.day_meals(conn, diary["a"], MONDAY)
    assert [r.id for r in rows] == list(reversed(diary["meals"][MONDAY]))


def test_q4_history_pages_are_stable_and_complete(conn: Connection, diary):
    _as_api(conn, diary["a"])
    first = meals.meal_history(conn, diary["a"], page_size=3)
    last = first[-1]
    # A meal logged on an older day between page loads must not shift or repeat rows.
    conn.execute(text("RESET ROLE"))
    late = _log_meal(conn, diary["a"], _food(conn), MONDAY - timedelta(days=5), 12, 100)
    _as_api(conn, diary["a"])
    second = meals.meal_history(
        conn, diary["a"], page_size=3, after=(last.local_date, last.occurred_at, last.id)
    )
    expected = [
        m for d in sorted(diary["meals"], reverse=True) for m in reversed(diary["meals"][d])
    ] + [late]
    assert [r.id for r in first + second] == expected[:6]
    assert not {r.id for r in first} & {r.id for r in second}


def test_q5_items_for_a_page_of_meals_in_one_query(conn: Connection, diary):
    _as_api(conn, diary["a"])
    day = MONDAY + timedelta(days=2)
    grouped = meals.items_for_meals(conn, diary["a"], diary["meals"][day])
    assert [len(grouped[m]) for m in diary["meals"][day]] == [1, 2, 3]
    assert all(
        [i.position for i in items] == sorted(i.position for i in items)
        for items in grouped.values()
    )
    assert meals.items_for_meals(conn, diary["a"], []) == {}
    # Another user's meal returns no items, even when its id is asked for directly.
    assert meals.items_for_meals(conn, diary["a"], [diary["b_meal"]]) == {diary["b_meal"]: []}


# ---- Q6: is this user Pro? ----


@pytest.mark.parametrize(
    ("tier", "status", "expires_in", "expected"),
    [
        ("free", "none", None, False),
        ("pro", "active", timedelta(days=20), True),
        ("pro", "trialing", None, True),
        ("pro", "grace", -timedelta(minutes=30), True),  # within the hour's slack
        ("pro", "active", -timedelta(hours=2), False),  # a missed expiry webhook
    ],
)
def test_q6_is_pro(conn: Connection, tier, status, expires_in, expected):
    user = _user(conn, "p@example.com")
    conn.execute(
        text("""INSERT INTO billing.entitlement (user_id, tier, status, expires_at)
        VALUES (:u, :t, :s, now() + :e)"""),
        {"u": user, "t": tier, "s": status, "e": expires_in},
    )
    _as_api(conn, user)
    assert billing.is_pro(conn, user) is expected


def test_q6_no_entitlement_row_means_free(conn: Connection):
    user = _user(conn, "n@example.com")
    _as_api(conn, user)
    assert billing.is_pro(conn, user) is False


# ---- Q8 and Q9: before sign-in ----


def test_q8_login_finds_the_user_ignoring_case_and_scopes_the_transaction(conn: Connection):
    user = _user(conn, "Mixed.Case@Example.com")
    _user(conn, "other@example.com")
    _as_api(conn)
    row = identity.login_row(conn, "mixed.case@example.COM")
    assert (row.id, row.password_hash, row.status, row.failed_login_count) == (
        user,
        "argon2-hash",
        "active",
        0,
    )
    assert conn.execute(text("SELECT count(*) FROM identity.app_user")).scalar() == 1
    assert identity.login_row(conn, "nobody@example.com") is None


def _refresh_token(conn: Connection, user, family, token: bytes, expires_in: timedelta) -> None:
    conn.execute(
        text("""INSERT INTO identity.refresh_token (user_id, id, family_id, token_hash,
        expires_at) VALUES (:u, :id, :f, :h, now() + :e)"""),
        {"u": user, "id": new_id(), "f": family, "h": token, "e": expires_in},
    )


def test_q9_a_token_rotates_once_and_its_reuse_revokes_the_family(conn: Connection):
    user, family = _user(conn, "r@example.com"), new_id()
    _refresh_token(conn, user, family, b"first", timedelta(days=30))
    _refresh_token(conn, user, family, b"second", timedelta(days=30))  # the rotated-to token
    _as_api(conn)

    rotated = identity.rotate_refresh_token(conn, b"first")
    assert (rotated.outcome, rotated.user_id, rotated.family_id) == (
        RotationOutcome.ROTATED,
        user,
        family,
    )

    reused = identity.rotate_refresh_token(conn, b"first")
    assert reused.outcome is RotationOutcome.REUSED
    live = conn.execute(
        text("""SELECT count(*) FROM identity.refresh_token
                                WHERE family_id = :f AND revoked_at IS NULL"""),
        {"f": family},
    )
    assert live.scalar() == 0  # the thief's newer token is dead too
    assert identity.rotate_refresh_token(conn, b"second").outcome is RotationOutcome.INVALID


def test_q9_expired_and_unknown_tokens_are_invalid(conn: Connection):
    user = _user(conn, "x@example.com")
    _refresh_token(conn, user, new_id(), b"old", -timedelta(minutes=1))
    _as_api(conn)
    assert identity.rotate_refresh_token(conn, b"old").outcome is RotationOutcome.INVALID
    assert identity.rotate_refresh_token(conn, b"never").outcome is RotationOutcome.INVALID


# ---- Q10 and Q11: coach context ----


def _past_partitions(conn: Connection, parent: str, months: int) -> None:
    conn.execute(text("SET LOCAL ROLE app_owner"))
    for i in range(1, months + 1):
        start = conn.execute(
            text("""SELECT (date_trunc('month', now() AT TIME ZONE 'UTC')
                                     - make_interval(months => :i))::date"""),
            {"i": i},
        ).scalar()
        end = conn.execute(text("SELECT (:s + interval '1 month')::date"), {"s": start}).scalar()
        schema, table = parent.split(".")
        conn.execute(text(f"""CREATE TABLE IF NOT EXISTS {schema}.{table}_p{start:%Y%m}
                    PARTITION OF {parent}
                    FOR VALUES FROM ('{start} 00:00:00+00') TO ('{end} 00:00:00+00')"""))
    conn.execute(text("RESET ROLE"))


def test_q10_the_last_40_messages_within_30_days_oldest_first(conn: Connection):
    _past_partitions(conn, "coach.message", months=2)
    a, b = _user(conn, "a@example.com"), _user(conn, "b@example.com")
    now = datetime.now(UTC)
    for user, count in ((a, 45), (b, 5)):
        for i in range(count):
            conn.execute(
                text("""INSERT INTO coach.message (user_id, created_at, id, role, content)
                VALUES (:u, :t, :id, 'user', :c)"""),
                {"u": user, "t": now - timedelta(hours=i), "id": new_id(), "c": f"m{i}"},
            )
    for days in (31, 40, 50):  # outside the window, however recent the count
        conn.execute(
            text("""INSERT INTO coach.message (user_id, created_at, id, role, content)
            VALUES (:u, now() - make_interval(days => :d), gen_random_uuid(), 'user', 'old')"""),
            {"u": a, "d": days},
        )
    _as_api(conn, a)
    rows = coach.recent_messages(conn, a)
    assert len(rows) == 40
    assert [r.content for r in rows] == [f"m{i}" for i in range(39, -1, -1)]
    assert [r.content for r in coach.recent_messages(conn, a, limit=100)][0] == "m44"
    assert "old" not in {r.content for r in coach.recent_messages(conn, a, limit=100)}


def test_q11_only_facts_still_in_force(conn: Connection):
    a = _user(conn, "a@example.com")
    for kind, content, superseded in (
        ("schedule", "Trains at 6", True),
        ("schedule", "Trains at 7", False),
        ("constraint", "No jumping", False),
    ):
        conn.execute(
            text("""INSERT INTO coach.memory_fact (user_id, id, kind, content,
            superseded_at) VALUES (:u, gen_random_uuid(), :k, :c,
            CASE WHEN :s THEN now() END)"""),
            {"u": a, "k": kind, "c": content, "s": superseded},
        )
    _as_api(conn, a)
    assert [(r.kind, r.content) for r in coach.active_facts(conn, a)] == [
        ("constraint", "No jumping"),
        ("schedule", "Trains at 7"),
    ]


# ---- Q12-Q17: training ----


@pytest.fixture
def training_log(conn: Connection) -> dict:
    a, b = _user(conn, "a@example.com"), _user(conn, "b@example.com")
    ids: dict = {"a": a, "b": b, "exercise": new_id(), "template": new_id()}
    conn.execute(
        text("""INSERT INTO training.exercise (id, slug, name, pattern, primary_muscle,
        mechanic, level, is_bodyweight, instructions, source, licence)
        VALUES (:id, 'bench_press', 'Bench press', 'push', 'chest', 'compound', 'beginner',
                false, 'Press.', 'in_house', 'in-house')"""),
        {"id": ids["exercise"]},
    )
    conn.execute(
        text("""INSERT INTO training.program_template (id, slug, version, goal, level,
        days_per_week, location, weeks, author, status, body)
        VALUES (:id, 'fb3', 1, 'strength', 'beginner', 3, 'gym', 8, 'coach', 'published', '{}')"""),
        {"id": ids["template"]},
    )
    for user, status in ((a, "superseded"), (a, "active"), (b, "active")):
        plan = new_id()
        conn.execute(
            text(
                """INSERT INTO training.plan (user_id, id, status, kind, template_id,
            starts_on, ends_on, generated_by, engine_version, snapshot)
            VALUES (:u, :id, :s, 'starter', :t, '2026-11-02', '2026-12-28', 'engine', '1', '{}')"""
            ),
            {"u": user, "id": plan, "s": status, "t": ids["template"]},
        )
        ids[f"{'a' if user == a else 'b'}_{status}"] = plan
        for week_no, day_no in ((1, 1), (1, 3), (2, 1)):
            session = new_id()
            conn.execute(
                text("""INSERT INTO training.plan_session (user_id, id, plan_id,
                week_no, day_no, scheduled_on, title)
                VALUES (:u, :id, :p, :w, :d, :on, :t)"""),
                {
                    "u": user,
                    "id": session,
                    "p": plan,
                    "w": week_no,
                    "d": day_no,
                    "on": MONDAY + timedelta(days=7 * (week_no - 1) + day_no - 1),
                    "t": f"W{week_no}D{day_no}",
                },
            )
            for position in (1, 0):
                conn.execute(
                    text("""INSERT INTO training.plan_exercise (user_id, id,
                    plan_session_id, position, exercise_id, sets, rep_min, rep_max)
                    VALUES (:u, gen_random_uuid(), :s, :p, :e, 3, 8, 12)"""),
                    {"u": user, "s": session, "p": position, "e": ids["exercise"]},
                )
    for user in (a, b):
        for day in range(4):
            workout = new_id()
            started = datetime(2026, 11, 2 + day, 18, tzinfo=UTC)
            conn.execute(
                text("""INSERT INTO training.workout (user_id, id, started_at,
                local_date, source) VALUES (:u, :id, :s, :d, 'app')"""),
                {"u": user, "id": workout, "s": started, "d": started.date()},
            )
            for set_no, (reps, load, warmup) in enumerate(
                ((10, 20, True), (8, 60 + day, False), (8, 62 + day, False)), start=1
            ):
                conn.execute(
                    text("""INSERT INTO training.workout_set (user_id, id, workout_id,
                    exercise_id, set_no, reps, load_kg, is_warmup, completed_at)
                    VALUES (:u, gen_random_uuid(), :w, :e, :n, :r, :l, :wu, :at)"""),
                    {
                        "u": user,
                        "w": workout,
                        "e": ids["exercise"],
                        "n": set_no,
                        "r": reps,
                        "l": load,
                        "wu": warmup,
                        "at": started + timedelta(minutes=set_no),
                    },
                )
        conn.execute(
            text("""INSERT INTO training.exercise_progress (user_id, exercise_id,
            last_performed_at, last_top_load_kg, sessions_count)
            VALUES (:u, :e, now(), 65, 4)"""),
            {"u": user, "e": ids["exercise"]},
        )
    return ids


def test_q12_the_active_plan_only(conn: Connection, training_log):
    a = training_log["a"]
    _as_api(conn, a)
    assert training.active_plan(conn, a).id == training_log["a_active"]


def test_q13_todays_session_comes_from_the_active_plan(conn: Connection, training_log):
    a = training_log["a"]
    _as_api(conn, a)
    session = training.session_on(conn, a, MONDAY + timedelta(days=2))
    assert (session.plan_id, session.title) == (training_log["a_active"], "W1D3")
    assert training.session_on(conn, a, MONDAY + timedelta(days=1)) is None


def test_q14_sessions_in_schedule_order_with_exercises_in_position_order(conn, training_log):
    a = training_log["a"]
    _as_api(conn, a)
    loaded = training.plan_sessions(conn, a, training_log["a_active"])
    assert [s.title for s, _ in loaded] == ["W1D1", "W1D3", "W2D1"]
    assert all([e.position for e in exercises] == [0, 1] for _, exercises in loaded)
    assert training.plan_sessions(conn, a, training_log["b_active"]) == []  # not mine


def test_q15_last_working_sets_newest_first_without_warmups(conn: Connection, training_log):
    a = training_log["a"]
    _as_api(conn, a)
    rows = training.last_sets(conn, a, training_log["exercise"], limit=3)
    assert [(r.reps, r.load_kg) for r in rows] == [
        (8, Decimal(65)),
        (8, Decimal(63)),
        (8, Decimal(64)),
    ]


def test_q16_progress_summary(conn: Connection, training_log):
    a = training_log["a"]
    _as_api(conn, a)
    row = training.progress(conn, a, training_log["exercise"])
    assert (row.last_top_load_kg, row.sessions_count) == (Decimal(65), 4)


def test_q17_workout_history_pages(conn: Connection, training_log):
    a = training_log["a"]
    _as_api(conn, a)
    first = training.workout_history(conn, a, page_size=3)
    second = training.workout_history(
        conn, a, page_size=3, after=(first[-1].local_date, first[-1].started_at)
    )
    days = [r.local_date.day for r in first + second]
    assert days == [5, 4, 3, 2]
