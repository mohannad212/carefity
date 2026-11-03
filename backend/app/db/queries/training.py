"""
app/db/queries/training.py
==========================

WHY THIS FILE EXISTS
--------------------
A user follows one plan at a time. `ux_plan__one_active` makes a second active plan
impossible in the database itself (prd/01 §7.3), and this is the one way the app changes
which plan is active.

HOW IT WORKS
------------
`activate_plan` supersedes whatever plan is active, then activates the new one, **in that
order and in one transaction**. Reversing the order would trip the unique index on every
switch.

When two activations race (two phones, a double tap), the second one's supersede step runs
before the first commits, so it sees nothing to supersede. Its activate step then waits on
the unique index, and fails with a unique violation once the first commits. The database
never holds two active plans. The API retries the loser like any other retryable
transaction (prd/01 §15.5), and the retry supersedes the winner.

The reads behind the Train tab (prd/01 §12.2):
- **Q12, active plan:** `ux_plan__one_active` is partial, so it holds one row per user.
- **Q13, today's session:** `ix_plan_session__user_date`, restricted to the active plan.
- **Q14, a plan's sessions and exercises:** two queries over the unique slot constraints,
  which double as the foreign-key indexes. Two flat queries beat one join that repeats the
  session columns on every exercise row.
- **Q15, "last time on this exercise":** `ix_workout_set__progression` has
  `INCLUDE (reps, load_kg, rir)` and leaves warm-ups out, so the answer comes from the index
  alone, without reading the table.
- **Q16, progression summary:** the `exercise_progress` primary key; one row.
- **Q17, workout history:** `ix_workout__user_day`, keyset paginated like meals.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import Connection, Row, text

SUPERSEDE_ACTIVE = text("""
    UPDATE training.plan SET status = 'superseded', row_version = row_version + 1
     WHERE user_id = :user_id AND status = 'active' AND id <> :plan_id
    """)

ACTIVATE = text("""
    UPDATE training.plan SET status = 'active', row_version = row_version + 1
     WHERE user_id = :user_id AND id = :plan_id AND status IN ('draft', 'active')
    """)


def activate_plan(conn: Connection, user_id: uuid.UUID, plan_id: uuid.UUID) -> bool:
    """Make `plan_id` the user's only active plan. False if it isn't a draft or active plan."""
    params = {"user_id": user_id, "plan_id": plan_id}
    conn.execute(SUPERSEDE_ACTIVE, params)
    return conn.execute(ACTIVATE, params).rowcount == 1


# ---- Reads: Q12-Q17 (prd/01 §12.2) ----

PLAN_COLUMNS = """id, status, kind, template_id, starts_on, ends_on, generated_by,
                  engine_version, rationale, supersedes_id, row_version"""

Q12_ACTIVE_PLAN = text(f"""
    SELECT {PLAN_COLUMNS} FROM training.plan
     WHERE user_id = :user_id AND status = 'active'
    """)

Q13_SESSION_ON_DAY = text("""
    SELECT s.id, s.plan_id, s.week_no, s.day_no, s.scheduled_on, s.title, s.is_deload
      FROM training.plan_session s
      JOIN training.plan p ON p.user_id = s.user_id AND p.id = s.plan_id AND p.status = 'active'
     WHERE s.user_id = :user_id AND s.scheduled_on = :day
    """)

Q14_PLAN_SESSIONS = text("""
    SELECT id, week_no, day_no, scheduled_on, title, is_deload FROM training.plan_session
     WHERE user_id = :user_id AND plan_id = :plan_id
     ORDER BY week_no, day_no
    """)

Q14_PLAN_EXERCISES = text("""
    SELECT plan_session_id, id, position, exercise_id, sets, rep_min, rep_max, target_rir,
           rest_seconds, load_kg_suggested, notes
      FROM training.plan_exercise
     WHERE user_id = :user_id AND plan_session_id = ANY(:session_ids)
     ORDER BY plan_session_id, position
    """)

Q15_LAST_SETS = text("""
    SELECT completed_at, reps, load_kg, rir FROM training.workout_set
     WHERE user_id = :user_id AND exercise_id = :exercise_id AND NOT is_warmup
     ORDER BY completed_at DESC
     LIMIT :limit
    """)

Q16_PROGRESS = text("""
    SELECT last_performed_at, last_top_load_kg, last_top_reps, best_e1rm_kg, sessions_count
      FROM training.exercise_progress
     WHERE user_id = :user_id AND exercise_id = :exercise_id
    """)

WORKOUT_COLUMNS = """id, plan_session_id, started_at, ended_at, local_date, perceived_effort,
                     notes, source, row_version"""

Q17_WORKOUTS_FIRST_PAGE = text(f"""
    SELECT {WORKOUT_COLUMNS} FROM training.workout
     WHERE user_id = :user_id
     ORDER BY local_date DESC, started_at DESC
     LIMIT :page_size
    """)

Q17_WORKOUTS_NEXT_PAGE = text(f"""
    SELECT {WORKOUT_COLUMNS} FROM training.workout
     WHERE user_id = :user_id AND (local_date, started_at) < (:after_day, :after_at)
     ORDER BY local_date DESC, started_at DESC
     LIMIT :page_size
    """)


def active_plan(conn: Connection, user_id: uuid.UUID) -> Row[Any] | None:
    """Q12: the user's active plan, if any."""
    return conn.execute(Q12_ACTIVE_PLAN, {"user_id": user_id}).one_or_none()


def session_on(conn: Connection, user_id: uuid.UUID, day: date) -> Row[Any] | None:
    """Q13: the active plan's session scheduled on `day`, if any."""
    return conn.execute(Q13_SESSION_ON_DAY, {"user_id": user_id, "day": day}).one_or_none()


def plan_sessions(
    conn: Connection, user_id: uuid.UUID, plan_id: uuid.UUID
) -> list[tuple[Row[Any], list[Row[Any]]]]:
    """Q14: a plan's sessions in schedule order, each with its exercises in position order."""
    sessions = conn.execute(Q14_PLAN_SESSIONS, {"user_id": user_id, "plan_id": plan_id}).all()
    exercises: dict[uuid.UUID, list[Row[Any]]] = {s.id: [] for s in sessions}
    if sessions:
        params = {"user_id": user_id, "session_ids": list(exercises)}
        for row in conn.execute(Q14_PLAN_EXERCISES, params):
            exercises[row.plan_session_id].append(row)
    return [(s, exercises[s.id]) for s in sessions]


def last_sets(
    conn: Connection, user_id: uuid.UUID, exercise_id: uuid.UUID, limit: int = 5
) -> list[Row[Any]]:
    """Q15: the most recent working sets of an exercise (warm-ups excluded), newest first."""
    params = {"user_id": user_id, "exercise_id": exercise_id, "limit": limit}
    return list(conn.execute(Q15_LAST_SETS, params))


def progress(conn: Connection, user_id: uuid.UUID, exercise_id: uuid.UUID) -> Row[Any] | None:
    """Q16: the progression summary for one exercise."""
    params = {"user_id": user_id, "exercise_id": exercise_id}
    return conn.execute(Q16_PROGRESS, params).one_or_none()


def workout_history(
    conn: Connection,
    user_id: uuid.UUID,
    page_size: int,
    after: tuple[date, datetime] | None = None,
) -> list[Row[Any]]:
    """Q17: one page of workouts, newest first; pass the last row's (local_date, started_at)."""
    if after is None:
        params: dict[str, Any] = {"user_id": user_id, "page_size": page_size}
        return list(conn.execute(Q17_WORKOUTS_FIRST_PAGE, params))
    params = {
        "user_id": user_id,
        "page_size": page_size,
        "after_day": after[0],
        "after_at": after[1],
    }
    return list(conn.execute(Q17_WORKOUTS_NEXT_PAGE, params))
