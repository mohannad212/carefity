"""
app/engine/swap.py
==================

WHY THIS FILE EXISTS
--------------------
`POST /v1/plans/active/swap-exercise` (Pro, prd/02 §5.10): swap one exercise of the active plan,
because of equipment, pain or preference. The engine picks the replacement, or checks the one
the user asked for, and the whole plan passes the validator again (E6). Free users get
`403 PRO_REQUIRED`.

HOW IT WORKS
------------
1. The plan is rebuilt in memory from its rows. Each exercise's template slot comes from
   `snapshot.slot_keys` (plans saved from M5 S9 on); for older plans, by matching the session's
   exercises to its template day's slots in order, by movement pattern.
2. **Candidates** are the slot's pattern, ranked as when the plan was built (`selection.rank`:
   equipment, level and injuries already filtered), minus the current exercise and anything
   else in that session. For `pain`, exercises loading the same body regions as the current
   one are left out when any others remain.
3. The replacement (asked for, or the best candidate) goes into **every remaining session of
   that slot**: the ones dated today or later, so what's done stays as done. Its suggested load
   comes from the user's history, as for a new plan.
4. The full validator runs; a hard violation is `422 PLAN_VALIDATION_FAILED`. Otherwise the
   rows are updated in place (the session ids stay, so done sessions stay done) and the plan's
   `row_version` goes up.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.core.problems import ApiError
from app.engine.content import Exercise, Template
from app.engine.core.plan_builder import (
    PlanDraft,
    PlannedExercise,
    PlannedSession,
    _starting_load,
)
from app.engine.core.selection import mild_regions, rank, user_level
from app.engine.core.validator import validate
from app.engine.service import (
    USER,
    _violations,
    active_plan_id,
    load_catalogue,
    load_input,
    local_today,
)

Reason = Literal["equipment", "pain", "preference"]

PLAN = text("""
    SELECT p.starts_on, p.ends_on, p.snapshot, t.slug, t.version, t.body
      FROM training.plan p JOIN training.program_template t ON t.id = p.template_id
     WHERE p.user_id = :u AND p.id = :p
    """)
ROWS = text("""
    SELECT s.id AS session_id, s.week_no, s.day_no, s.scheduled_on, s.title, s.is_deload,
           pe.id, pe.position, e.slug, pe.sets, pe.rep_min, pe.rep_max, pe.target_rir,
           pe.rest_seconds, pe.load_kg_suggested, pe.notes
      FROM training.plan_session s
      JOIN training.plan_exercise pe ON pe.user_id = s.user_id AND pe.plan_session_id = s.id
      JOIN training.exercise e ON e.id = pe.exercise_id
     WHERE s.user_id = :u AND s.plan_id = :p
     ORDER BY s.week_no, s.scheduled_on, s.day_no, pe.position
    """)
UPDATE = text("""
    UPDATE training.plan_exercise SET exercise_id = :e, load_kg_suggested = :load, notes = :notes
     WHERE user_id = :u AND id = :id
    """)
BUMP = text("""
    UPDATE training.plan SET row_version = row_version + 1 WHERE user_id = :u AND id = :p
    """)


def _slot_keys(
    rows: list[Any], template: Template, catalogue: dict[str, Exercise], stored: dict[str, str]
) -> dict[uuid.UUID, str]:
    """Each plan exercise's slot: stored, or matched by pattern within its template day."""
    keys: dict[uuid.UUID, str] = {}
    days = {d.name: i for i, d in enumerate(template.days)}
    by_session: dict[uuid.UUID, list[Any]] = {}
    for r in rows:
        by_session.setdefault(r.session_id, []).append(r)
    for session_rows in by_session.values():
        d = days.get(session_rows[0].title, 0)
        slots = template.days[d].slots
        next_slot = 0
        for r in session_rows:
            if str(r.id) in stored:
                keys[r.id] = stored[str(r.id)]
                continue
            pattern = catalogue[r.slug].pattern if r.slug in catalogue else None
            for s in range(next_slot, len(slots)):
                if slots[s].pattern == pattern:
                    keys[r.id] = f"{template.slug}:{d}:{s}"
                    next_slot = s + 1
                    break
            else:
                keys[r.id] = f"{template.slug}:{d}:{min(next_slot, len(slots) - 1)}"
    return keys


def _draft(
    rows: list[Any],
    plan: Any,
    template: Template,
    catalogue: dict[str, Exercise],
    keys: dict[uuid.UUID, str],
    slugs: dict[uuid.UUID, str],
) -> PlanDraft:
    days = {d.name: i for i, d in enumerate(template.days)}
    sessions: list[PlannedSession] = []
    by_session: dict[uuid.UUID, list[Any]] = {}
    for r in rows:
        by_session.setdefault(r.session_id, []).append(r)
    for session_rows in by_session.values():
        first = session_rows[0]
        exercises = tuple(
            PlannedExercise(
                position=r.position,
                slug=slugs.get(r.id, r.slug),
                pattern=catalogue[slugs.get(r.id, r.slug)].pattern,
                slot_key=keys[r.id],
                sets=r.sets,
                rep_min=r.rep_min,
                rep_max=r.rep_max,
                target_rir=r.target_rir,
                rest_seconds=r.rest_seconds,
                load_kg_suggested=(
                    float(r.load_kg_suggested) if r.load_kg_suggested is not None else None
                ),
                notes=tuple(r.notes.split("\n")) if r.notes else (),
            )
            for r in session_rows
        )
        sessions.append(
            PlannedSession(
                week_no=first.week_no,
                day_no=first.day_no,
                scheduled_on=first.scheduled_on,
                title=first.title,
                template_day=days.get(first.title, 0),
                is_deload=first.is_deload,
                exercises=exercises,
            )
        )
    return PlanDraft(
        template_slug=template.slug,
        template_version=template.version,
        starts_on=plan.starts_on,
        ends_on=plan.ends_on,
        weekdays=tuple(sorted({s.day_no for s in sessions})),
        sessions=tuple(sessions),
    )


@dataclass(frozen=True)
class Swapped:
    plan_id: uuid.UUID
    old_slug: str
    new_slug: str
    new_name: str
    old_name: str
    sessions: int  # how many sessions get the new exercise
    # Each changed row as it was, for an undo: {id, exercise_id, load_kg_suggested, notes}.
    previous: list[dict[str, Any]]


def swap_exercise(
    conn: Connection,
    user_id: uuid.UUID,
    tier: str,
    plan_exercise_id: uuid.UUID,
    reason: Reason,
    replacement_id: uuid.UUID | None,
    now: datetime | None = None,
    dry_run: bool = False,
) -> Swapped:
    """Swap the exercise (or, with `dry_run`, only check it). Raises the API's errors."""
    if tier != "pro":
        raise ApiError("PRO_REQUIRED", details={"feature": "swap_exercise"})
    now = now or datetime.now(ZoneInfo("UTC"))
    plan_id = active_plan_id(conn, user_id)
    if plan_id is None:
        raise ApiError("NOT_FOUND", details={"resource": "active_plan"})
    rows = list(conn.execute(ROWS, {"u": user_id, "p": plan_id}).all())
    target = next((r for r in rows if r.id == plan_exercise_id), None)
    if target is None:
        raise ApiError("NOT_FOUND", details={"plan_exercise_id": str(plan_exercise_id)})

    today = local_today(conn.execute(USER, {"u": user_id}).one().timezone, now)
    inp = load_input(conn, user_id, today)
    catalogue, exercise_ids = load_catalogue(conn)
    by_id = {v: k for k, v in exercise_ids.items()}
    plan = conn.execute(PLAN, {"u": user_id, "p": plan_id}).one()
    # The version this plan was built from, not the latest: a plan built on v1 keeps its slots
    # after v2 is published (load_templates only returns the latest of each).
    template = Template.model_validate(
        {k: v for k, v in plan.body.items() if k != "dev_unreviewed"}
    )
    keys = _slot_keys(rows, template, catalogue, plan.snapshot.get("slot_keys", {}))

    slot_key = keys[target.id]
    _, d, s = slot_key.rsplit(":", 2)
    slot = template.days[int(d)].slots[int(s)]
    in_session = {r.slug for r in rows if r.session_id == target.session_id}
    current = catalogue[target.slug]
    candidates = [
        e
        for e in rank(
            slot.pattern,
            slot.preferred,
            inp,
            catalogue,
            user_key=str(user_id),
            slot_key=slot_key,
            used_in_session=in_session,
        )
        if e.slug not in in_session
    ]
    if reason == "pain":
        spared = [
            e
            for e in candidates
            if not set(e.contraindicated_regions) & set(current.contraindicated_regions)
        ]
        candidates = spared or candidates
    if replacement_id is not None:
        wanted = by_id.get(replacement_id)
        choice = next((e for e in candidates if e.slug == wanted), None)
        if choice is None:
            raise _invalid(
                f"{catalogue[wanted].name if wanted in catalogue else 'That exercise'}"
                " can't replace this one: it doesn't fit the slot, your equipment, "
                "your level or an injury."
            )
    elif candidates:
        choice = candidates[0]
    else:
        raise _invalid("There's no other exercise for this slot that fits you.")

    affected = [
        r
        for r in rows
        if keys[r.id] == slot_key
        and (r.scheduled_on is None or r.scheduled_on >= today or r.id == target.id)
    ]
    slugs = {r.id: choice.slug for r in affected}
    draft = _draft(rows, plan, template, catalogue, keys, slugs)
    beginner = user_level(inp) == 0
    load, load_note = _starting_load(inp, catalogue, choice.slug, slot, beginner)
    mild = sorted(set(choice.contraindicated_regions) & mild_regions(inp))
    notes = tuple(f"mild_injury:{r}" for r in mild) + ((load_note,) if load_note else ())
    draft = replace(
        draft,
        sessions=tuple(
            replace(
                sess,
                exercises=tuple(
                    (
                        replace(e, notes=notes, load_kg_suggested=load)
                        if e.slot_key == slot_key and e.slug == choice.slug
                        else e
                    )
                    for e in sess.exercises
                ),
            )
            for sess in draft.sessions
        ),
    )
    report = validate(inp, plan=draft, template=template, catalogue=catalogue)
    if not report.ok:
        raise ApiError("PLAN_VALIDATION_FAILED", details={"violations": _violations(report)})

    swapped = Swapped(
        plan_id=plan_id,
        old_slug=target.slug,
        new_slug=choice.slug,
        new_name=choice.name,
        old_name=current.name,
        sessions=len(affected),
        previous=[
            {
                "id": str(r.id),
                "exercise_id": str(exercise_ids[r.slug]),
                "load_kg_suggested": (
                    float(r.load_kg_suggested) if r.load_kg_suggested is not None else None
                ),
                "notes": r.notes,
            }
            for r in affected
        ],
    )
    if dry_run:
        return swapped
    for r in affected:
        conn.execute(
            UPDATE,
            {
                "u": user_id,
                "id": r.id,
                "e": exercise_ids[choice.slug],
                "load": load,
                "notes": "\n".join(notes) or None,
            },
        )
    conn.execute(BUMP, {"u": user_id, "p": plan_id})
    return swapped


def _invalid(message: str) -> ApiError:
    return ApiError(
        "PLAN_VALIDATION_FAILED",
        details={
            "violations": [
                {
                    "rule": "swap",
                    "severity": "hard",
                    "message": message,
                    "path": "replacement_exercise_id",
                }
            ]
        },
    )
