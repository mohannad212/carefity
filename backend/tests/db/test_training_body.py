"""
training and body (M1 S5).

prd/14 §3: DB-1 (constraints), DB-2 (row-level security), DB-3 (composite foreign keys) and
DB-9 (one active plan), plus the SET NULL links, the target -> plan foreign key, what the
read-only role may not see, and the photo clean-up trigger.
"""

import threading
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.core.uuid7 import new_id
from app.db.queries.training import activate_plan


@pytest.fixture
def conn(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


def _act_as(conn: Connection, role: str, user_id: uuid.UUID | None) -> None:
    conn.execute(text(f"SET LOCAL ROLE {role}"))
    if user_id is not None:
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})


def _catalogue(conn: Connection) -> dict[str, uuid.UUID]:
    ids = {"exercise": new_id(), "template": new_id()}
    conn.execute(
        text("""INSERT INTO training.exercise (id, slug, name, pattern, primary_muscle, mechanic,
                level, is_bodyweight, instructions, source, licence)
                VALUES (:id, :slug, 'Squat', 'squat', 'quads', 'compound', 'beginner', false,
                        'Sit back.', 'in_house', 'in-house')"""),
        {"id": ids["exercise"], "slug": f"squat_{ids['exercise'].hex[:8]}"},
    )
    conn.execute(
        text("""INSERT INTO training.program_template (id, slug, version, goal, level,
                days_per_week, location, weeks, author, status, body)
                VALUES (:id, :slug, 1, 'strength', 'beginner', 3, 'gym', 8, 'coach',
                        'published', '{}')"""),
        {"id": ids["template"], "slug": f"fb_{ids['template'].hex[:8]}"},
    )
    return ids


def _plan(
    conn: Connection, user_id: uuid.UUID, template_id: uuid.UUID, status: str = "draft"
) -> uuid.UUID:
    plan_id = new_id()
    conn.execute(
        text("""INSERT INTO training.plan (user_id, id, status, kind, template_id, starts_on,
                ends_on, generated_by, engine_version, snapshot)
                VALUES (:u, :id, :status, 'starter', :t, '2026-11-02', '2026-12-28', 'engine',
                        '1.0', '{}')"""),
        {"u": user_id, "id": plan_id, "status": status, "t": template_id},
    )
    return plan_id


def _user_with_everything(conn: Connection, email: str, cat: dict) -> dict[str, uuid.UUID]:
    user = new_id()
    ids = {
        "user": user,
        **{k: new_id() for k in ("session", "workout", "weight", "inbody", "checkin")},
    }
    conn.execute(
        text("""INSERT INTO identity.app_user (id, email, display_name, birth_date)
                VALUES (:id, :email, 'Test', '1990-01-01')"""),
        {"id": user, "email": email},
    )
    ids["plan"] = _plan(conn, user, cat["template"], status="active")
    params = {**ids, "u": user, "ex": cat["exercise"]}
    for statement in (
        """INSERT INTO training.plan_session (user_id, id, plan_id, week_no, day_no,
           scheduled_on, title) VALUES (:u, :session, :plan, 1, 1, '2026-11-02', 'Day A')""",
        """INSERT INTO training.plan_exercise (user_id, id, plan_session_id, position,
           exercise_id, sets, rep_min, rep_max)
           VALUES (:u, gen_random_uuid(), :session, 0, :ex, 3, 8, 12)""",
        """INSERT INTO training.workout (user_id, id, plan_session_id, started_at, local_date,
           source) VALUES (:u, :workout, :session, now(), '2026-11-02', 'app')""",
        """INSERT INTO training.workout_set (user_id, id, workout_id, exercise_id, set_no,
           reps, load_kg, completed_at)
           VALUES (:u, gen_random_uuid(), :workout, :ex, 1, 10, 60, now())""",
        """INSERT INTO training.exercise_progress (user_id, exercise_id, last_performed_at)
           VALUES (:u, :ex, now())""",
        """INSERT INTO body.weight_entry (user_id, id, measured_at, local_date, weight_kg,
           source) VALUES (:u, :weight, now(), '2026-11-02', 80.4, 'manual')""",
        """INSERT INTO body.trend_daily (user_id, local_date, intake_days)
           VALUES (:u, '2026-11-02', 5)""",
        """INSERT INTO body.inbody_result (user_id, id, measured_at, local_date, source,
           weight_kg, lean_body_mass_kg, body_fat_mass_kg, raw_extraction, source_object_key)
           VALUES (:u, :inbody, now(), '2026-11-02', 'photo_extract', 80.0, 64.0, 16.0,
                   '{"weight": 80}', 'u/' || :u || '/inbody.jpg')""",
        """INSERT INTO body.checkin (user_id, id, taken_at, local_date, sequence_no,
           weight_entry_id, inbody_result_id, status)
           VALUES (:u, :checkin, now(), '2026-11-02', 1, :weight, :inbody, 'complete')""",
        """INSERT INTO body.photo (user_id, id, checkin_id, view, object_key, thumb_object_key,
           width, height, capture_meta, nudity_score, face_redacted)
           VALUES (:u, gen_random_uuid(), :checkin, 'front', 'u/' || :u || '/front.jpg',
                   'u/' || :u || '/front_t.jpg', 1080, 1920, '{}', 0.01, true)""",
        """INSERT INTO nutrition.target (user_id, effective_from, kcal, protein_g, carbs_g,
           fat_g, method, inputs, plan_id)
           VALUES (:u, '2026-11-02', 2400, 160, 250, 75, 'mifflin_st_jeor', '{}', :plan)""",
    ):
        conn.execute(text(statement), params)
    return ids


@pytest.fixture
def world(conn: Connection) -> dict:
    cat = _catalogue(conn)
    return {
        **cat,
        "a": _user_with_everything(conn, "a@example.com", cat),
        "b": _user_with_everything(conn, "b@example.com", cat),
    }


# ---- DB-1: constraints ----

BAD_ROWS = {
    "exercise slug format": """INSERT INTO training.exercise (id, slug, name, pattern,
        primary_muscle, mechanic, level, is_bodyweight, instructions, source, licence)
        VALUES (:new, 'Back Squat', 'X', 'p', 'm', 'compound', 'beginner', false, 'i', 's', 'l')""",
    "mechanic": """UPDATE training.exercise SET mechanic = 'hybrid' WHERE id = :ex""",
    "template slug and version are unique": """INSERT INTO training.program_template (id, slug,
        version, goal, level, days_per_week, location, weeks, author, status, body)
        SELECT :new, slug, version, goal, level, days_per_week, location, weeks, author,
               status, body FROM training.program_template WHERE id = :tpl""",
    "1..7 training days a week": """UPDATE training.program_template SET days_per_week = 8
        WHERE id = :tpl""",
    "a plan ends after it starts": """UPDATE training.plan SET ends_on = '2026-11-01'
        WHERE id = :a_plan""",
    "plan status": """UPDATE training.plan SET status = 'paused' WHERE id = :a_plan""",
    "one session per plan slot": """INSERT INTO training.plan_session (user_id, id, plan_id,
        week_no, day_no, title) VALUES (:a, :new, :a_plan, 1, 1, 'Again')""",
    "rep_max >= rep_min": """UPDATE training.plan_exercise SET rep_min = 12, rep_max = 8
        WHERE user_id = :a""",
    "rest 15..600 s": """UPDATE training.plan_exercise SET rest_seconds = 5 WHERE user_id = :a""",
    "a workout ends after it starts": """UPDATE training.workout
        SET ended_at = started_at - interval '1 minute' WHERE user_id = :a""",
    "workout source": """UPDATE training.workout SET source = 'strava' WHERE user_id = :a""",
    "set number 1..50": """UPDATE training.workout_set SET set_no = 51 WHERE user_id = :a""",
    "load 0..600 kg": """UPDATE training.workout_set SET load_kg = 600.1 WHERE user_id = :a""",
    "weight 25..350 kg": """UPDATE body.weight_entry SET weight_kg = 24.99 WHERE user_id = :a""",
    "a Health import isn't stored twice": """INSERT INTO body.weight_entry (user_id, id,
        measured_at, local_date, weight_kg, source, external_id)
        VALUES (:a, :new, now(), '2026-11-02', 80, 'healthkit', 'hk-1'),
               (:a, gen_random_uuid(), now(), '2026-11-02', 80, 'healthkit', 'hk-1')""",
    "InBody: fat is less than weight": """UPDATE body.inbody_result
        SET body_fat_mass_kg = 80, lean_body_mass_kg = NULL WHERE user_id = :a""",
    "InBody: lean + fat = weight (within 0.5 kg)": """UPDATE body.inbody_result
        SET lean_body_mass_kg = 63.4 WHERE user_id = :a""",
    "ECW/TBW 0.300..0.450": """UPDATE body.inbody_result SET ecw_tbw_ratio = 0.5
        WHERE user_id = :a""",
    "one check-in per sequence number": """INSERT INTO body.checkin (user_id, id, taken_at,
        local_date, sequence_no, status) VALUES (:a, :new, now(), '2026-11-03', 1, 'capturing')""",
    "one photo per view per check-in": """INSERT INTO body.photo (user_id, id, checkin_id, view,
        object_key, thumb_object_key, width, height, capture_meta, nudity_score, face_redacted)
        VALUES (:a, :new, :a_checkin, 'front', 'k', 'kt', 1, 1, '{}', 0, true)""",
    "photo view": """UPDATE body.photo SET view = 'top' WHERE user_id = :a""",
    "a workout can't use another user's session (DB-3)": """INSERT INTO training.workout
        (user_id, id, plan_session_id, started_at, local_date, source)
        VALUES (:a, :new, :b_session, now(), '2026-11-02', 'app')""",
    "a check-in can't use another user's weight (DB-3)": """INSERT INTO body.checkin (user_id,
        id, taken_at, local_date, sequence_no, weight_entry_id, status)
        VALUES (:a, :new, now(), '2026-11-03', 2, :b_weight, 'complete')""",
    "a target can't use another user's plan (DB-3)": """INSERT INTO nutrition.target (user_id,
        effective_from, kcal, protein_g, carbs_g, fat_g, method, inputs, plan_id)
        VALUES (:a, '2026-12-01', 2000, 150, 200, 60, 'manual', '{}', :b_plan)""",
}


@pytest.mark.parametrize("statement", BAD_ROWS.values(), ids=BAD_ROWS.keys())
def test_db1_constraint_rejects_a_bad_row(conn: Connection, world, statement):
    params = {
        "new": new_id(),
        "ex": world["exercise"],
        "tpl": world["template"],
        "a": world["a"]["user"],
        "a_plan": world["a"]["plan"],
        "a_checkin": world["a"]["checkin"],
        "b_session": world["b"]["session"],
        "b_weight": world["b"]["weight"],
        "b_plan": world["b"]["plan"],
    }
    with pytest.raises(IntegrityError):
        with conn.begin_nested():
            conn.execute(text(statement), params)


# ---- DB-2: row-level security ----

OWNED = (
    "training.plan",
    "training.plan_session",
    "training.plan_exercise",
    "training.workout",
    "training.workout_set",
    "training.exercise_progress",
    "body.weight_entry",
    "body.trend_daily",
    "body.inbody_result",
    "body.checkin",
    "body.photo",
)


@pytest.mark.parametrize("table", OWNED)
def test_db2_each_user_sees_and_changes_only_their_own_rows(conn: Connection, world, table):
    a, b = world["a"]["user"], world["b"]["user"]
    _act_as(conn, "app_api", a)
    assert set(conn.execute(text(f"SELECT user_id FROM {table}")).scalars()) == {a}
    if table == "body.trend_daily":
        return  # read-only for the API; covered below
    assert (
        conn.execute(
            text(f"UPDATE {table} SET user_id = user_id WHERE user_id = :b"), {"b": b}
        ).rowcount
        == 0
    )
    assert conn.execute(text(f"DELETE FROM {table} WHERE user_id = :b"), {"b": b}).rowcount == 0


@pytest.mark.parametrize("table", OWNED)
def test_db2_with_no_user_set_nothing_is_visible(conn: Connection, world, table):
    _act_as(conn, "app_api", None)
    assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0


FORBIDDEN_FOR_API = {
    "the trend is written by the engine": "UPDATE body.trend_daily SET intake_days = 0",
    "the exercise catalogue is read-only": "UPDATE training.exercise SET name = 'X'",
    "templates are read-only": "DELETE FROM training.program_template",
}


@pytest.mark.parametrize("statement", FORBIDDEN_FOR_API.values(), ids=FORBIDDEN_FOR_API.keys())
def test_the_api_lacks_privileges_it_should_not_have(conn: Connection, world, statement):
    _act_as(conn, "app_api", world["a"]["user"])
    with pytest.raises(ProgrammingError, match="permission denied"):
        with conn.begin_nested():
            conn.execute(text(statement))


# ---- What the read-only role may not see (prd/01 §16.1) ----


def test_the_readonly_role_never_sees_body_photos(conn: Connection, world):
    _act_as(conn, "app_readonly", None)
    with pytest.raises(ProgrammingError, match="permission denied"):
        with conn.begin_nested():
            conn.execute(text("SELECT count(*) FROM body.photo"))


def test_the_readonly_role_sees_inbody_numbers_but_not_the_raw_extraction(conn: Connection, world):
    conn.execute(text("SET LOCAL ROLE app_readonly"))
    count = conn.execute(text("SELECT count(weight_kg) FROM body.inbody_result")).scalar()
    assert count == 2  # it reads across users (BYPASSRLS), unlike the API
    with pytest.raises(ProgrammingError, match="permission denied"):
        with conn.begin_nested():
            conn.execute(text("SELECT raw_extraction FROM body.inbody_result"))


# ---- SET NULL links ----


def test_deleting_linked_rows_clears_only_the_links(conn: Connection, world):
    a = world["a"]
    conn.execute(text("DELETE FROM training.plan_session WHERE id = :s"), {"s": a["session"]})
    conn.execute(text("DELETE FROM body.weight_entry WHERE id = :w"), {"w": a["weight"]})
    conn.execute(
        text("UPDATE training.plan SET status = 'superseded' WHERE id = :p"), {"p": a["plan"]}
    )
    conn.execute(text("DELETE FROM training.plan WHERE id = :p"), {"p": a["plan"]})
    links = conn.execute(
        text("""
        SELECT (SELECT plan_session_id FROM training.workout WHERE id = :wo),
               (SELECT weight_entry_id FROM body.checkin WHERE id = :c),
               (SELECT inbody_result_id FROM body.checkin WHERE id = :c),
               (SELECT plan_id FROM nutrition.target WHERE user_id = :u)
        """),
        {"wo": a["workout"], "c": a["checkin"], "u": a["user"]},
    ).one()
    assert links == (None, None, a["inbody"], None)


def test_deleting_a_user_queues_their_photos_and_inbody_sheet(conn: Connection, world):
    a = world["a"]["user"]
    conn.execute(text("DELETE FROM identity.app_user WHERE id = :a"), {"a": a})
    queued = set(conn.execute(text("SELECT object_key FROM ops.object_gc")).scalars())
    assert queued == {f"u/{a}/front.jpg", f"u/{a}/front_t.jpg", f"u/{a}/inbody.jpg"}


# ---- DB-9: one active plan ----


def test_db9_the_database_refuses_a_second_active_plan(conn: Connection, world):
    with pytest.raises(IntegrityError, match="ux_plan__one_active"):
        with conn.begin_nested():
            _plan(conn, world["a"]["user"], world["template"], status="active")


def test_db9_activating_supersedes_the_previous_plan(conn: Connection, world):
    a = world["a"]
    new_plan = _plan(conn, a["user"], world["template"])
    _act_as(conn, "app_api", a["user"])
    assert activate_plan(conn, a["user"], new_plan)
    statuses = dict(conn.execute(text("SELECT id, status FROM training.plan")).all())
    assert statuses == {a["plan"]: "superseded", new_plan: "active"}


def test_db9_a_finished_plan_cannot_be_reactivated(conn: Connection, world):
    a = world["a"]
    conn.execute(
        text("UPDATE training.plan SET status = 'completed' WHERE id = :p"), {"p": a["plan"]}
    )
    assert not activate_plan(conn, a["user"], a["plan"])


@pytest.fixture
def committed_drafts(engine: Engine) -> Iterator[tuple[uuid.UUID, list[uuid.UUID]]]:
    with engine.begin() as conn:
        cat = _catalogue(conn)
        user = new_id()
        conn.execute(
            text("""INSERT INTO identity.app_user (id, email, display_name, birth_date)
                             VALUES (:id, :e, 'T', '1990-01-01')"""),
            {"id": user, "e": f"{user.hex[:8]}@race.example"},
        )
        drafts = [_plan(conn, user, cat["template"]) for _ in range(2)]
    yield user, drafts
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM identity.app_user WHERE id = :u"), {"u": user})
        conn.execute(
            text("DELETE FROM training.program_template WHERE id = :t"), {"t": cat["template"]}
        )
        conn.execute(text("DELETE FROM training.exercise WHERE id = :e"), {"e": cat["exercise"]})


def test_db9_two_parallel_activations_leave_exactly_one_active_plan(
    engine: Engine, committed_drafts
):
    user, drafts = committed_drafts
    start = threading.Barrier(2, timeout=15)
    errors: list[BaseException] = []

    def activate(plan_id: uuid.UUID) -> None:
        try:
            with engine.begin() as conn:
                _act_as(conn, "app_api", user)
                start.wait()
                activate_plan(conn, user, plan_id)
        except BaseException as exc:  # reported below
            errors.append(exc)

    threads = [threading.Thread(target=activate, args=(p,)) for p in drafts]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    with engine.connect() as conn:
        active = list(
            conn.execute(
                text("""SELECT id FROM training.plan
                                           WHERE user_id = :u AND status = 'active'"""),
                {"u": user},
            ).scalars()
        )
    assert len(active) == 1
    # The loser either lost the race on the unique index (and the API retries it) or ran
    # after the winner committed and superseded it; never two active plans.
    assert all(isinstance(e, IntegrityError) and "ux_plan__one_active" in str(e) for e in errors)
    assert len(errors) <= 1

    # The API's retry of the loser supersedes the winner.
    loser = next(p for p in drafts if p not in active)
    with engine.begin() as conn:
        _act_as(conn, "app_api", user)
        assert activate_plan(conn, user, loser)
    with engine.connect() as conn:
        statuses = dict(
            conn.execute(
                text("SELECT id, status FROM training.plan WHERE user_id = :u"), {"u": user}
            ).all()
        )
    assert statuses == {active[0]: "superseded", loser: "active"}
