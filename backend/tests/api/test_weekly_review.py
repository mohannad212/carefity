"""
M5 S8 against Postgres 17: the Sunday-night job, its undo, the review API and the block end
(prd/06 §8, §3.6, §10, §12; prd/05 §10; prd/02 §5.9).

The dates are fixed (a plan generated on Wednesday 4 November 2026 starts Monday the 9th), so
the data is written straight into the tables rather than through routes that check it
against the real clock. The user is in America/Chicago.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from app.core.uuid7 import new_id
from app.db.session import WORKER_ROLE, Database
from app.engine import service
from app.engine.blocks import run_block_ends
from app.engine.weekly_job import run_weekly, week_end_for
from tests.api.test_plans import PROFILE

GENERATED = datetime(2026, 11, 4, 18, 0, tzinfo=UTC)  # Wednesday, noon in Chicago
STARTS = date(2026, 11, 9)
SUNDAY = date(2026, 11, 22)  # the end of the plan's week 2
JOB_RUNS = datetime(2026, 11, 23, 4, 0, tzinfo=UTC)  # Sunday 22:00 in Chicago


def worker(db: Database) -> Database:
    return Database(db.engine, WORKER_ROLE)


def _setup(person, *, pro: bool = False, kcal: float = 2000.0, kg_per_week: float = 0.0):  # type: ignore[no-untyped-def]
    """Profile, 35 days of weigh-ins and food logs to SUNDAY, and an active plan."""
    client, headers, user_id, db = person
    assert client.put("/v1/me/profile", headers=headers, json=PROFILE).status_code == 201
    with db.engine.begin() as conn:
        for i in range(35):
            day = SUNDAY - timedelta(days=34 - i)
            conn.execute(
                text("""INSERT INTO body.weight_entry (user_id, id, measured_at, local_date,
                                                       weight_kg, source)
                        VALUES (:u, :id, :at, :day, :kg, 'manual')"""),
                {
                    "u": user_id,
                    "id": new_id(),
                    "day": day,
                    "kg": 70.0 + kg_per_week * i / 7,
                    "at": datetime(day.year, day.month, day.day, 13, 0, tzinfo=UTC),
                },
            )
            conn.execute(
                text("""INSERT INTO nutrition.daily_summary (user_id, local_date, kcal, meal_count)
                        VALUES (:u, :day, :kcal, 3)"""),
                {"u": user_id, "day": day, "kcal": kcal},
            )
        if pro:
            conn.execute(
                text("""UPDATE billing.entitlement SET tier = 'pro', status = 'active',
                               source = 'promo' WHERE user_id = :u"""),
                {"u": user_id},
            )
    with worker(db).transaction() as conn:
        _, plan_id = service.generate_plan(conn, user_id, "free", "onboarding", GENERATED)
        service.activate_plan(conn, user_id, plan_id, GENERATED)
    return client, headers, user_id, db, plan_id


def _targets(db: Database, user_id: uuid.UUID) -> list[tuple[date, int, str]]:
    with db.engine.begin() as conn:
        rows = conn.execute(
            text("""SELECT effective_from, kcal, method FROM nutrition.target WHERE user_id = :u
                     ORDER BY effective_from"""),
            {"u": user_id},
        ).all()
    return [(r.effective_from, int(r.kcal), r.method) for r in rows]


def _hard_workouts(db: Database, user_id: uuid.UUID, plan_id: uuid.UUID) -> None:
    """Weeks 1 and 2 done at RIR 0 against a target of 2+, effort 10: two grinding weeks."""
    with db.engine.begin() as conn:
        sessions = conn.execute(
            text("""SELECT s.id, s.scheduled_on, pe.exercise_id FROM training.plan_session s
                      JOIN training.plan_exercise pe ON pe.user_id = s.user_id
                           AND pe.plan_session_id = s.id
                     WHERE s.user_id = :u AND s.plan_id = :p AND s.week_no <= 2"""),
            {"u": user_id, "p": plan_id},
        ).all()
        by_session: dict[uuid.UUID, tuple[date, list[uuid.UUID]]] = {}
        for s in sessions:
            by_session.setdefault(s.id, (s.scheduled_on, []))[1].append(s.exercise_id)
        for session_id, (day, exercises) in by_session.items():
            workout = new_id()
            start = datetime(day.year, day.month, day.day, 23, 0, tzinfo=UTC)
            conn.execute(
                text("""INSERT INTO training.workout (user_id, id, plan_session_id, started_at,
                            ended_at, local_date, perceived_effort, source)
                        VALUES (:u, :id, :s, :start, :end, :day, 10, 'app')"""),
                {
                    "u": user_id,
                    "id": workout,
                    "s": session_id,
                    "start": start,
                    "end": start + timedelta(minutes=50),
                    "day": day,
                },
            )
            for n, exercise in enumerate(exercises):
                conn.execute(
                    text("""INSERT INTO training.workout_set (user_id, id, workout_id, exercise_id,
                                set_no, reps, load_kg, rir, completed_at)
                            VALUES (:u, :id, :w, :e, 1, 8, 20, 0, :at)"""),
                    {
                        "u": user_id,
                        "id": new_id(),
                        "w": workout,
                        "e": exercise,
                        "at": start + timedelta(minutes=n),
                    },
                )


def test_the_week_ends_on_the_latest_sunday() -> None:
    assert week_end_for(date(2026, 11, 22)) == date(2026, 11, 22)
    assert week_end_for(date(2026, 11, 23)) == date(2026, 11, 22)
    assert week_end_for(date(2026, 11, 28)) == date(2026, 11, 22)


def test_a_free_user_gets_the_metrics_and_a_template_review_but_no_changes(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, _ = _setup(person)
    before = _targets(db, user_id)
    with worker(db).transaction() as conn:
        assert run_weekly(conn, JOB_RUNS) == {"reviews": 1, "skipped": 0, "with_changes": 0}
    with worker(db).transaction() as conn:  # a re-run writes nothing twice
        assert run_weekly(conn, JOB_RUNS)["reviews"] == 0
    assert _targets(db, user_id) == before

    reviews = client.get("/v1/coach/weekly-reviews", headers=headers).json()["reviews"]
    assert len(reviews) == 1
    review = reviews[0]
    assert (review["week_start"], review["kind"], review["undo_until"]) == (
        "2026-11-16",
        "template",
        None,
    )
    assert (
        review["metrics"]["sessions_planned"] == 3
        and review["metrics"]["complete_intake_days"] == 7
    )
    assert review["metrics"]["adaptive"] is None  # Pro only
    assert "You logged your food fully on 7 of 7 days." in review["body_text"]
    assert client.get("/v1/coach/weekly-reviews/2026-11-16", headers=headers).json() == review
    assert client.get("/v1/coach/weekly-reviews/2026-11-09", headers=headers).status_code == 404
    undo = client.post("/v1/coach/weekly-reviews/2026-11-16/undo", headers=headers)
    assert (undo.status_code, undo.json()["error"]["code"]) == (409, "UNDO_NOT_AVAILABLE")
    with db.engine.begin() as conn:
        trend = conn.execute(
            text(
                "SELECT trend_weight_kg, tdee_estimate_kcal, intake_days FROM body.trend_daily"
                " WHERE user_id = :u AND local_date = :d"
            ),
            {"u": user_id, "d": SUNDAY},
        ).one()
    assert (float(trend.trend_weight_kg), trend.tdee_estimate_kcal, trend.intake_days) == (
        70.0,
        None,
        21,
    )


def test_pro_adaptive_target_and_deload_forward_then_undo(person) -> None:  # type: ignore[no-untyped-def]
    # Eating 2,600 logged kcal with a steady weight: they burn about 2,600, far above the
    # formula's estimate, so the adaptive target rises, by at most 150 kcal this week.
    client, headers, user_id, db, plan_id = _setup(person, pro=True, kcal=2600.0)
    _hard_workouts(db, user_id, plan_id)
    ((_, start_kcal, _),) = _targets(db, user_id)
    week3 = client.get("/v1/plans/active", headers=headers).json()
    before = {
        s["id"]: (s["is_deload"], [(e["sets"], e["target_rir"]) for e in s["exercises"]])
        for s in week3["sessions"]
        if s["week_no"] == 3
    }

    with worker(db).transaction() as conn:
        assert run_weekly(conn, JOB_RUNS) == {"reviews": 1, "skipped": 0, "with_changes": 1}

    monday = SUNDAY + timedelta(days=1)
    targets = _targets(db, user_id)
    assert targets[-1][0] == monday and targets[-1][2] == "adaptive"
    assert 0 < targets[-1][1] - start_kcal <= 150
    with db.engine.begin() as conn:
        inputs = conn.execute(
            text("SELECT inputs FROM nutrition.target WHERE user_id = :u AND effective_from = :d"),
            {"u": user_id, "d": monday},
        ).scalar_one()
        tdee = conn.execute(
            text(
                "SELECT tdee_estimate_kcal, tdee_confidence FROM body.trend_daily"
                " WHERE user_id = :u AND local_date = :d"
            ),
            {"u": user_id, "d": SUNDAY},
        ).one()
    assert inputs["adaptive"]["limited"] is True  # F15: why the target is what it is
    assert abs(float(tdee.tdee_estimate_kcal) - 2600) < 30 and float(tdee.tdee_confidence) == 1.0

    plan = client.get("/v1/plans/active", headers=headers).json()
    week3_after = [s for s in plan["sessions"] if s["week_no"] == 3]
    assert all(s["is_deload"] for s in week3_after)
    for s in week3_after:
        old_sets = before[s["id"]][1]
        assert [e["sets"] for e in s["exercises"]] == [max(1, round(n * 0.6)) for n, _ in old_sets]

    review = client.get("/v1/coach/weekly-reviews/2026-11-16", headers=headers).json()
    assert [c["kind"] for c in review["changes"]] == ["kcal", "deload_forward"]
    assert review["undo_until"] is not None
    assert "next week is a lighter week" in review["body_text"]
    assert "You can undo these changes for 7 days." in review["body_text"]

    undone = client.post("/v1/coach/weekly-reviews/2026-11-16/undo", headers=headers)
    assert undone.status_code == 200, undone.text
    assert undone.json()["undone_at"] is not None and undone.json()["undo_until"] is None
    assert _targets(db, user_id) == targets[:-1]
    restored = client.get("/v1/plans/active", headers=headers).json()
    assert {
        s["id"]: (s["is_deload"], [(e["sets"], e["target_rir"]) for e in s["exercises"]])
        for s in restored["sessions"]
        if s["week_no"] == 3
    } == before
    again = client.post("/v1/coach/weekly-reviews/2026-11-16/undo", headers=headers)
    assert again.status_code == 409


def test_the_undo_closes_after_7_days(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, plan_id = _setup(person, pro=True, kcal=2600.0)
    with worker(db).transaction() as conn:
        run_weekly(conn, JOB_RUNS)
    with db.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE coach.weekly_review SET created_at = now() - interval '8 days'"
                " WHERE user_id = :u"
            ),
            {"u": user_id},
        )
    late = client.post("/v1/coach/weekly-reviews/2026-11-16/undo", headers=headers)
    assert (late.status_code, late.json()["error"]["details"]["reason"]) == (409, "expired")


def test_reviews_are_private(person, client) -> None:  # type: ignore[no-untyped-def]
    owner_client, headers, user_id, db, _ = _setup(person)
    with worker(db).transaction() as conn:
        run_weekly(conn, JOB_RUNS)
    from tests.api.test_auth import _register

    other = _register(client, email="other@example.com").json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    assert client.get("/v1/coach/weekly-reviews", headers=other_headers).json() == {"reviews": []}
    assert (
        client.get("/v1/coach/weekly-reviews/2026-11-16", headers=other_headers).status_code == 404
    )
    assert (
        client.post("/v1/coach/weekly-reviews/2026-11-16/undo", headers=other_headers).status_code
        == 404
    )


def test_a_block_end_starts_the_next_block(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, plan_id = _setup(person)
    first = client.get("/v1/plans/active", headers=headers).json()
    assert (first["starts_on"], first["ends_on"]) == ("2026-11-09", "2026-12-06")
    with worker(db).transaction() as conn:  # the last day of the block: nothing yet
        assert run_block_ends(conn, datetime(2026, 12, 6, 18, 0, tzinfo=UTC)) == {
            "rolled_over": 0,
            "skipped": 0,
        }
    with worker(db).transaction() as conn:
        assert run_block_ends(conn, datetime(2026, 12, 7, 18, 0, tzinfo=UTC)) == {
            "rolled_over": 1,
            "skipped": 0,
        }

    second = client.get("/v1/plans/active", headers=headers).json()
    assert second["id"] != first["id"] and second["supersedes_id"] == first["id"]
    assert (second["starts_on"], second["ends_on"]) == ("2026-12-07", "2027-01-03")
    assert second["template"]["slug"] == first["template"]["slug"]
    assert client.get(f"/v1/plans/{first['id']}", headers=headers).json()["status"] == "completed"
    # The same exercises in the same slots; block 2 keeps block 1's day order.
    assert [s["title"] for s in second["sessions"]] == [s["title"] for s in first["sessions"]]
    with db.engine.begin() as conn:
        snapshot = conn.execute(
            text("SELECT snapshot FROM training.plan WHERE id = :id"), {"id": second["id"]}
        ).scalar_one()
    assert (snapshot["block_no"], snapshot["reason"]) == (2, "block_end")
    # Its target is a fresh formula baseline from the day it starts.
    assert _targets(db, user_id)[-1][0] == date(2026, 12, 7)


def test_activating_an_old_plan_keeps_its_dates(person) -> None:  # type: ignore[no-untyped-def]
    """The undo of a plan change restores the plan as it was: no move to "the next Monday"."""
    client, headers, user_id, db, first = _setup(person)
    with worker(db).transaction() as conn:  # on the real clock: the 7 days count from now
        _, second = service.generate_plan(conn, user_id, "free", "user_request")
        service.activate_plan(conn, user_id, second)
        service.activate_plan(conn, user_id, first)
    restored = client.get("/v1/plans/active", headers=headers).json()
    assert (restored["id"], restored["starts_on"]) == (str(first), STARTS.isoformat())


@pytest.fixture(autouse=True)
def _clean_reviews(api_database: Database):  # type: ignore[no-untyped-def]
    yield
    with api_database.engine.begin() as conn:
        conn.execute(text("DELETE FROM coach.weekly_review"))
        conn.execute(text("DELETE FROM body.trend_daily"))
