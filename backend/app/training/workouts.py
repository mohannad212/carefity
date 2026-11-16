"""
app/training/workouts.py
========================

WHY THIS FILE EXISTS
--------------------
A workout is logged on the phone, often offline, and sent whole with `PUT /v1/workouts/{id}`
(prd/02 §5.10), like a meal: the phone chooses the id, `row_version` guards against two phones
overwriting each other, and the sets are replaced every time.

HOW IT WORKS
------------
- **Create or replace** (`put_workout`): `row_version` null creates; a number must match the
  stored one, otherwise `409 VERSION_CONFLICT` with the current workout. The local date comes
  from `started_at` in the given timezone. Every exercise must exist, and a linked plan session
  must be the user's.
- **Progress** (`exercise_progress`, prd/01 §7.5): when a completed workout (`ended_at` set) is
  saved or deleted, each affected exercise's row is **recomputed from the user's completed
  workouts**, so edits and deletions stay correct. The rows are written in `exercise_id`
  order, so two workouts completing at once lock them in the same order and can't deadlock
  (prd/01 §15.5). Each exercise is locked *before* its summary is read (a transaction-scoped
  advisory lock), so two completions of the same exercise can't overwrite each other.
  - `last_*`: the top set (heaviest, then most reps) of the most recent completed workout;
  - `best_e1rm_kg`: the best Epley-with-RIR estimate over every working set with
    `reps + rir ≤ 12` (prd/06 §9.2);
  - `sessions_count`: completed workouts that include the exercise.
- **Personal records:** the response lists, per exercise, `new_best_e1rm_kg` when this save
  raised a best that already existed (a first session sets a baseline, not a record).
- **Delete** writes a sync tombstone, so other phones drop the workout (prd/01 §11).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text


class WorkoutError(Exception):
    def __init__(self, code: str, details: dict[str, Any]):
        super().__init__(code)
        self.code = code
        self.details = details


@dataclass(frozen=True)
class SetIn:
    id: uuid.UUID
    exercise_id: uuid.UUID
    set_no: int
    reps: int
    load_kg: float | None
    rir: int | None
    is_warmup: bool
    completed_at: datetime
    set_type: str = "normal"


@dataclass(frozen=True)
class WorkoutIn:
    plan_session_id: uuid.UUID | None
    started_at: datetime
    ended_at: datetime | None
    timezone: str
    perceived_effort: int | None
    notes: str | None
    source: str
    row_version: int | None
    sets: list[SetIn] = field(default_factory=list)


@dataclass(frozen=True)
class Saved:
    workout: dict[str, Any]
    created: bool
    progress_updates: list[dict[str, Any]]


WORKOUT_COLUMNS = """id, plan_session_id, started_at, ended_at, local_date, perceived_effort,
    notes, source, created_at, updated_at, row_version"""
CURRENT = text(f"""
    SELECT {WORKOUT_COLUMNS} FROM training.workout WHERE user_id = :u AND id = :id FOR UPDATE
    """)
SETS = text("""
    SELECT id, exercise_id, set_no, reps, load_kg, rir, is_warmup, set_type, completed_at
      FROM training.workout_set WHERE user_id = :u AND workout_id = :id
     ORDER BY set_no, completed_at
    """)
KNOWN_EXERCISES = text("SELECT id FROM training.exercise WHERE id = ANY(:ids)")
OWN_SESSION = text("SELECT 1 FROM training.plan_session WHERE user_id = :u AND id = :id")
INSERT = text(f"""
    INSERT INTO training.workout (user_id, id, plan_session_id, started_at, ended_at, local_date,
                                  perceived_effort, notes, source)
    VALUES (:u, :id, :plan_session_id, :started_at, :ended_at, :local_date, :perceived_effort,
            :notes, :source)
    RETURNING {WORKOUT_COLUMNS}
    """)
UPDATE = text(f"""
    UPDATE training.workout SET plan_session_id = :plan_session_id, started_at = :started_at,
        ended_at = :ended_at, local_date = :local_date, perceived_effort = :perceived_effort,
        notes = :notes, source = :source, row_version = row_version + 1
     WHERE user_id = :u AND id = :id
    RETURNING {WORKOUT_COLUMNS}
    """)
DELETE_SETS = text("DELETE FROM training.workout_set WHERE user_id = :u AND workout_id = :id")
INSERT_SET = text("""
    INSERT INTO training.workout_set (user_id, id, workout_id, exercise_id, set_no, reps, load_kg,
                                      rir, is_warmup, set_type, completed_at)
    VALUES (:u, :id, :workout_id, :exercise_id, :set_no, :reps, :load_kg, :rir, :is_warmup,
            :set_type, :completed_at)
    """)
DELETE_WORKOUT = text("""
    DELETE FROM training.workout WHERE user_id = :u AND id = :id RETURNING id
    """)
TOMBSTONE = text("""
    INSERT INTO ops.sync_tombstone (user_id, entity, entity_id) VALUES (:u, 'workout', :id)
    ON CONFLICT (user_id, entity, entity_id) DO UPDATE SET deleted_at = now()
    """)
FORGET_TOMBSTONE = text("""
    DELETE FROM ops.sync_tombstone WHERE user_id = :u AND entity = 'workout' AND entity_id = :id
    """)

LOCK_PROGRESS = text("""
    SELECT pg_advisory_xact_lock(
        hashtextextended('exercise_progress:' || CAST(:u AS text) || ':' || CAST(:e AS text), 0))
    """)
BEST = text("""
    SELECT best_e1rm_kg FROM training.exercise_progress WHERE user_id = :u AND exercise_id = :e
    """)
# One exercise's summary over the user's completed workouts.
SUMMARY = text("""
    WITH done AS (
        SELECT s.reps, s.load_kg, s.rir, s.workout_id, w.ended_at
          FROM training.workout_set s
          JOIN training.workout w ON w.user_id = s.user_id AND w.id = s.workout_id
         WHERE s.user_id = :u AND s.exercise_id = :e AND NOT s.is_warmup
           AND w.ended_at IS NOT NULL
    ), latest AS (
        SELECT workout_id, ended_at FROM done ORDER BY ended_at DESC, workout_id DESC LIMIT 1
    )
    SELECT (SELECT ended_at FROM latest) AS last_performed_at,
           (SELECT d.load_kg FROM done d JOIN latest l USING (workout_id)
             ORDER BY d.load_kg DESC NULLS LAST, d.reps DESC LIMIT 1) AS last_top_load_kg,
           (SELECT d.reps FROM done d JOIN latest l USING (workout_id)
             ORDER BY d.load_kg DESC NULLS LAST, d.reps DESC LIMIT 1) AS last_top_reps,
           (SELECT round(max(load_kg * (1 + (reps + coalesce(rir, 0)) / 30.0)), 1) FROM done
             WHERE load_kg > 0 AND reps >= 1 AND reps + coalesce(rir, 0) <= 12) AS best_e1rm_kg,
           (SELECT count(DISTINCT workout_id) FROM done) AS sessions_count
    """)
UPSERT_PROGRESS = text("""
    INSERT INTO training.exercise_progress (user_id, exercise_id, last_performed_at,
        last_top_load_kg, last_top_reps, best_e1rm_kg, sessions_count)
    VALUES (:u, :e, :last_performed_at, :last_top_load_kg, :last_top_reps, :best_e1rm_kg,
            :sessions_count)
    ON CONFLICT (user_id, exercise_id) DO UPDATE SET
        last_performed_at = EXCLUDED.last_performed_at,
        last_top_load_kg = EXCLUDED.last_top_load_kg, last_top_reps = EXCLUDED.last_top_reps,
        best_e1rm_kg = EXCLUDED.best_e1rm_kg, sessions_count = EXCLUDED.sessions_count
    """)
DELETE_PROGRESS = text("""
    DELETE FROM training.exercise_progress WHERE user_id = :u AND exercise_id = :e
    """)


def workout_out(conn: Connection, user_id: uuid.UUID, row: Any) -> dict[str, Any]:
    sets = [
        {
            "id": s.id,
            "exercise_id": s.exercise_id,
            "set_no": s.set_no,
            "reps": s.reps,
            "load_kg": float(s.load_kg) if s.load_kg is not None else None,
            "rir": s.rir,
            "is_warmup": s.is_warmup,
            "set_type": s.set_type,
            "completed_at": s.completed_at,
        }
        for s in conn.execute(SETS, {"u": user_id, "id": row.id})
    ]
    return {
        "id": row.id,
        "plan_session_id": row.plan_session_id,
        "started_at": row.started_at,
        "ended_at": row.ended_at,
        "local_date": row.local_date,
        "perceived_effort": row.perceived_effort,
        "notes": row.notes,
        "source": row.source,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "row_version": row.row_version,
        "sets": sets,
    }


def get_workout(conn: Connection, user_id: uuid.UUID, workout_id: uuid.UUID) -> dict | None:  # type: ignore[type-arg]
    row = conn.execute(
        text(f"SELECT {WORKOUT_COLUMNS} FROM training.workout WHERE user_id = :u AND id = :id"),
        {"u": user_id, "id": workout_id},
    ).one_or_none()
    return None if row is None else workout_out(conn, user_id, row)


def _exercise_ids(conn: Connection, user_id: uuid.UUID, workout_id: uuid.UUID) -> set[uuid.UUID]:
    return {
        s.exercise_id
        for s in conn.execute(SETS, {"u": user_id, "id": workout_id})
        if not s.is_warmup
    }


def put_workout(
    conn: Connection, user_id: uuid.UUID, workout_id: uuid.UUID, body: WorkoutIn
) -> Saved:
    current = conn.execute(CURRENT, {"u": user_id, "id": workout_id}).one_or_none()
    if body.row_version is None and current is not None:
        raise WorkoutError("VERSION_CONFLICT", {"current": workout_out(conn, user_id, current)})
    if body.row_version is not None and (
        current is None or current.row_version != body.row_version
    ):
        details = {"current": workout_out(conn, user_id, current) if current else None}
        raise WorkoutError("VERSION_CONFLICT", details)

    wanted = {s.exercise_id for s in body.sets}
    known = set(conn.execute(KNOWN_EXERCISES, {"ids": list(wanted)}).scalars())
    if missing := sorted(str(i) for i in wanted - known):
        raise WorkoutError(
            "VALIDATION_ERROR",
            {"fields": [{"field": "sets.exercise_id", "issue": "unknown", "ids": missing}]},
        )
    if (
        body.plan_session_id is not None
        and not conn.execute(OWN_SESSION, {"u": user_id, "id": body.plan_session_id}).first()
    ):
        raise WorkoutError(
            "VALIDATION_ERROR", {"fields": [{"field": "plan_session_id", "issue": "unknown"}]}
        )

    before = _exercise_ids(conn, user_id, workout_id) if current is not None else set()
    was_done = current is not None and current.ended_at is not None
    params = {
        "u": user_id,
        "id": workout_id,
        "plan_session_id": body.plan_session_id,
        "started_at": body.started_at,
        "ended_at": body.ended_at,
        "local_date": local_date(body.started_at, body.timezone),
        "perceived_effort": body.perceived_effort,
        "notes": body.notes,
        "source": body.source,
    }
    row = conn.execute(INSERT if current is None else UPDATE, params).one()
    if current is None:
        conn.execute(FORGET_TOMBSTONE, {"u": user_id, "id": workout_id})
    conn.execute(DELETE_SETS, {"u": user_id, "id": workout_id})
    if body.sets:
        conn.execute(
            INSERT_SET,
            [
                {
                    "u": user_id,
                    "id": s.id,
                    "workout_id": workout_id,
                    "exercise_id": s.exercise_id,
                    "set_no": s.set_no,
                    "reps": s.reps,
                    "load_kg": s.load_kg,
                    "rir": s.rir,
                    "is_warmup": s.is_warmup,
                    "set_type": s.set_type,
                    "completed_at": s.completed_at,
                }
                for s in body.sets
            ],
        )

    updates: list[dict[str, Any]] = []
    if body.ended_at is not None or was_done:
        after = {s.exercise_id for s in body.sets if not s.is_warmup}
        updates = refresh_progress(conn, user_id, before | after, report=after)
    return Saved(workout_out(conn, user_id, row), current is None, updates)


def delete_workout(conn: Connection, user_id: uuid.UUID, workout_id: uuid.UUID) -> bool:
    current = conn.execute(CURRENT, {"u": user_id, "id": workout_id}).one_or_none()
    if current is None:
        return False
    exercises = _exercise_ids(conn, user_id, workout_id)
    conn.execute(DELETE_WORKOUT, {"u": user_id, "id": workout_id})
    conn.execute(TOMBSTONE, {"u": user_id, "id": workout_id})
    if current.ended_at is not None:
        refresh_progress(conn, user_id, exercises, report=set())
    return True


def refresh_progress(
    conn: Connection,
    user_id: uuid.UUID,
    exercise_ids: set[uuid.UUID],
    report: set[uuid.UUID],
) -> list[dict[str, Any]]:
    """Recompute `exercise_progress` for these exercises, in `exercise_id` order."""
    updates: list[dict[str, Any]] = []
    for exercise_id in sorted(exercise_ids):
        params = {"u": user_id, "e": exercise_id}
        # Lock first, then read: under READ COMMITTED the summary below is a new statement, so
        # once a concurrent completion of the same exercise commits, this one sees its sets.
        # Locking only the row (ON CONFLICT) would compute the summary too early and lose an
        # update; the locks are taken in exercise_id order, so they can't deadlock.
        conn.execute(LOCK_PROGRESS, params)
        best_before = conn.execute(BEST, params).scalar_one_or_none()
        summary = conn.execute(SUMMARY, params).one()
        if summary.sessions_count == 0:
            conn.execute(DELETE_PROGRESS, params)
            continue
        conn.execute(UPSERT_PROGRESS, {**params, **summary._mapping})
        if exercise_id in report:
            best = summary.best_e1rm_kg
            raised = best is not None and best_before is not None and best > best_before
            updates.append(
                {"exercise_id": exercise_id, "new_best_e1rm_kg": float(best) if raised else None}
            )
    return updates


def local_date(at: datetime, timezone: str) -> date:
    return at.astimezone(ZoneInfo(timezone)).date()
