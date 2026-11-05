"""
app/engine/edits.py
===================

WHY THIS FILE EXISTS
--------------------
The coach proposes changes to the active plan (prd/05 §6, C3) and the engine checks them. Three
of them aren't swaps (`swap.py`): more or fewer sets for a slot, moving a training day, and
bringing a deload forward. Each one here is checked the way a swap is, and applied the same way:
in place, so sessions already done keep their ids and stay done (M5 S8, S9).

HOW IT WORKS
------------
Every edit has a `dry_run`: with it, only the check runs (`propose_plan_change`); without it,
the rows are changed (the user accepted). Both return an `Edit` with a one-line summary for
the app and `previous`, the rows as they were, so `restore()` can undo it.

- **`adjust_sets`**: the slot's remaining sessions (dated today or later) get `sets + delta`,
  kept within 1–10; the whole plan then passes the validator (V7's weekly volumes among others).
- **`move_session`**: every remaining session on weekday `from_day` moves to `to_day` of the same
  week, never into the past and never onto a day that already has a session; then the validator.
- **`deload_week`**: next block week becomes a deload (sets −40 %, RIR +2), as the weekly review
  does; refused when there's no next week in the block or it's already a deload.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.core.problems import ApiError
from app.engine import weekly_job
from app.engine.core.validator import validate
from app.engine.service import (
    USER,
    _violations,
    active_plan_id,
    load_catalogue,
    load_input,
    load_templates,
    local_today,
)
from app.engine.swap import PLAN, ROWS, _draft, _invalid, _slot_keys

SET_SETS = text("UPDATE training.plan_exercise SET sets = :sets WHERE user_id = :u AND id = :id")
SET_DAY = text("""
    UPDATE training.plan_session SET day_no = :day, scheduled_on = :on
     WHERE user_id = :u AND id = :id
    """)
RESTORE_EXERCISE = text("""
    UPDATE training.plan_exercise
       SET exercise_id = :e, load_kg_suggested = :load, notes = :notes
     WHERE user_id = :u AND id = :id
    """)
RESTORE_SETS = text("""
    UPDATE training.plan_exercise SET sets = :sets, target_rir = :rir
     WHERE user_id = :u AND id = :id
    """)
BUMP = text("UPDATE training.plan SET row_version = row_version + 1 WHERE user_id = :u AND id = :p")


@dataclass(frozen=True)
class Edit:
    plan_id: uuid.UUID
    summary: str
    previous: dict[str, Any]


@dataclass
class _Plan:
    plan_id: uuid.UUID
    rows: list[Any]
    today: date
    inp: Any
    catalogue: dict[str, Any]
    template: Any
    plan: Any
    keys: dict[uuid.UUID, str]


def _load(conn: Connection, user_id: uuid.UUID, now: datetime) -> _Plan:
    plan_id = active_plan_id(conn, user_id)
    if plan_id is None:
        raise ApiError("NOT_FOUND", details={"resource": "active_plan"})
    rows = list(conn.execute(ROWS, {"u": user_id, "p": plan_id}).all())
    today = local_today(conn.execute(USER, {"u": user_id}).one().timezone, now)
    catalogue, _ = load_catalogue(conn)
    templates, _ = load_templates(conn)
    plan = conn.execute(PLAN, {"u": user_id, "p": plan_id}).one()
    template = next(t for t in templates if (t.slug, t.version) == (plan.slug, plan.version))
    keys = _slot_keys(rows, template, catalogue, plan.snapshot.get("slot_keys", {}))
    return _Plan(plan_id, rows, today, load_input(conn, user_id, today), catalogue, template,
                 plan, keys)  # fmt: skip


def _check(p: _Plan, rows: list[Any]) -> None:
    draft = _draft(rows, p.plan, p.template, p.catalogue, p.keys, {})
    report = validate(p.inp, plan=draft, template=p.template, catalogue=p.catalogue)
    if not report.ok:
        raise ApiError("PLAN_VALIDATION_FAILED", details={"violations": _violations(report)})


def _remaining(r: Any, today: date) -> bool:
    return r.scheduled_on is None or r.scheduled_on >= today


def adjust_sets(
    conn: Connection,
    user_id: uuid.UUID,
    plan_exercise_id: uuid.UUID,
    delta: int,
    now: datetime,
    dry_run: bool,
) -> Edit:
    p = _load(conn, user_id, now)
    target = next((r for r in p.rows if r.id == plan_exercise_id), None)
    if target is None:
        raise ApiError("NOT_FOUND", details={"plan_exercise_id": str(plan_exercise_id)})
    key = p.keys[target.id]
    affected = {r.id for r in p.rows if p.keys[r.id] == key and _remaining(r, p.today)}
    changed = [
        (
            SimpleNamespace(**{**r._mapping, "sets": max(1, min(10, r.sets + delta))})
            if r.id in affected
            else r
        )
        for r in p.rows
    ]
    new_sets = max(1, min(10, target.sets + delta))
    if new_sets == target.sets:
        raise _invalid("That would leave the number of sets where it is (1 to 10).")
    _check(p, changed)
    previous = {
        "exercises": [
            {"id": str(r.id), "sets": r.sets, "target_rir": r.target_rir}
            for r in p.rows
            if r.id in affected
        ]
    }
    name = p.catalogue[target.slug].name
    summary = f"{name}: {target.sets} → {new_sets} sets in the remaining sessions"
    if not dry_run:
        for r in changed:
            if r.id in affected:
                conn.execute(SET_SETS, {"u": user_id, "id": r.id, "sets": r.sets})
        conn.execute(BUMP, {"u": user_id, "p": p.plan_id})
    return Edit(p.plan_id, summary, previous)


DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def move_session(
    conn: Connection,
    user_id: uuid.UUID,
    from_day: int,
    to_day: int,
    now: datetime,
    dry_run: bool,
) -> Edit:
    if from_day == to_day:
        raise _invalid("That's the same day.")
    p = _load(conn, user_id, now)
    sessions: dict[uuid.UUID, Any] = {}
    for r in p.rows:
        sessions.setdefault(r.session_id, r)
    moving = {
        sid: r
        for sid, r in sessions.items()
        if r.day_no == from_day and r.scheduled_on is not None and r.scheduled_on >= p.today
    }
    if not moving:
        raise _invalid(f"There's no upcoming session on {DAY_NAMES[from_day - 1]}.")
    taken = {(r.week_no, r.day_no) for r in sessions.values()}
    moves: dict[uuid.UUID, tuple[int, date]] = {}
    for sid, r in moving.items():
        when = r.scheduled_on + timedelta(days=to_day - from_day)
        if (r.week_no, to_day) in taken:
            raise _invalid(f"There's already a session on {DAY_NAMES[to_day - 1]}.")
        if when < p.today:
            continue  # this week's slot has passed; later weeks still move
        moves[sid] = (to_day, when)
    if not moves:
        raise _invalid(f"{DAY_NAMES[to_day - 1]} has already passed this week.")
    changed = [
        (
            SimpleNamespace(
                **{**r._mapping, "day_no": moves[r.session_id][0],
                   "scheduled_on": moves[r.session_id][1]}  # fmt: skip
            )
            if r.session_id in moves
            else r
        )
        for r in p.rows
    ]
    _check(p, changed)
    previous = {
        "sessions": [
            {"id": str(sid), "day_no": moving[sid].day_no,
             "scheduled_on": moving[sid].scheduled_on.isoformat()}  # fmt: skip
            for sid in moves
        ]
    }
    summary = (
        f"Move {moving[next(iter(moves))].title} from {DAY_NAMES[from_day - 1]} to "
        f"{DAY_NAMES[to_day - 1]} ({len(moves)} session{'s' if len(moves) != 1 else ''})"
    )
    if not dry_run:
        for sid, (day, when) in moves.items():
            conn.execute(SET_DAY, {"u": user_id, "id": sid, "day": day, "on": when})
        conn.execute(BUMP, {"u": user_id, "p": p.plan_id})
    return Edit(p.plan_id, summary, previous)


def deload_week(conn: Connection, user_id: uuid.UUID, now: datetime, dry_run: bool) -> Edit:
    plan_id = active_plan_id(conn, user_id)
    if plan_id is None:
        raise ApiError("NOT_FOUND", details={"resource": "active_plan"})
    today = local_today(conn.execute(USER, {"u": user_id}).one().timezone, now)
    week_end = today + timedelta(days=6 - today.weekday())  # this week's Sunday
    week = weekly_job._next_week(conn, user_id, plan_id, week_end)
    if week is None:
        raise _invalid("There's no next week in this block that can become a deload.")
    summary = f"Make next week (week {week}) a lighter deload week"
    previous: dict[str, Any] = {"week": week}
    if not dry_run:
        previous = {"week": week, **weekly_job._deload(conn, user_id, plan_id, week)}
    return Edit(plan_id, summary, previous)


def restore(
    conn: Connection, user_id: uuid.UUID, kind: str, plan_id: uuid.UUID, previous: dict[str, Any]
) -> None:
    """Undo an accepted edit from what it replaced."""
    if kind == "swap_exercise":
        for e in previous["rows"]:
            conn.execute(
                RESTORE_EXERCISE,
                {"u": user_id, "id": uuid.UUID(e["id"]), "e": uuid.UUID(e["exercise_id"]),
                 "load": e["load_kg_suggested"], "notes": e["notes"]},
            )  # fmt: skip
    elif kind in ("adjust_sets", "deload_week"):
        for e in previous.get("exercises", []):
            conn.execute(
                RESTORE_SETS,
                {"u": user_id, "id": uuid.UUID(e["id"]), "sets": e["sets"],
                 "rir": e["target_rir"]},
            )  # fmt: skip
        if kind == "deload_week" and previous.get("sessions"):
            conn.execute(
                weekly_job.SET_DELOAD,
                {"u": user_id, "ids": [uuid.UUID(s) for s in previous["sessions"]],
                 "deload": False},
            )  # fmt: skip
    elif kind == "move_session":
        for s in previous["sessions"]:
            conn.execute(
                SET_DAY,
                {"u": user_id, "id": uuid.UUID(s["id"]), "day": s["day_no"],
                 "on": date.fromisoformat(s["scheduled_on"])},
            )  # fmt: skip
    conn.execute(BUMP, {"u": user_id, "p": plan_id})


def now_utc() -> datetime:
    return datetime.now(ZoneInfo("UTC"))
