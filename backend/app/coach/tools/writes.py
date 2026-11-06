"""
app/coach/tools/writes.py
=========================

The coach's tools that change something (prd/05 §6). Each one writes as the user, in the tool's
own short transaction, and returns an **action** for the app:

- a **chip** for a direct write (a weight, an injury, a food to avoid, a memory) with an Undo
  for 5 minutes, through `POST /v1/coach/undo {type, id}`;
- a **proposal** for a plan or target change (Pro): the engine checks it first, and the user
  accepts it in the app (`proposals.py`, C3). A failed check returns the violations, which the
  model explains instead;
- **`flag_safety`** records a `coach.safety_event` (the safety layers act on it, S4).

Injuries and foods to avoid are structured rows the engine enforces, never just memory (C8).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.coach import context as ctx
from app.coach import proposals
from app.coach.safety import actions as safety_actions
from app.coach.safety import content as safety_content
from app.coach.tools.base import ToolUser
from app.coach.tools.definitions import (
    FlagSafety,
    Forget,
    LogWeight,
    ProposePlanChange,
    ProposeTargetChange,
    RecordFoodExclusion,
    RecordInjury,
    Remember,
    ResolveInjury,
    ScheduleCheckin,
)
from app.coach.tools.reads import local_today, weight
from app.config import settings
from app.core.problems import ApiError
from app.core.uuid7 import new_id
from app.engine.service import active_plan_id

UNDO_WINDOW = timedelta(minutes=5)
MAX_FACTS = 50
CHECKIN_MAX_DAYS = 14


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def chip(kind: str, row_id: uuid.UUID, summary: str, now: datetime) -> dict[str, Any]:
    return {
        "type": kind,
        "id": str(row_id),
        "summary": summary,
        "undo": {"type": kind, "id": str(row_id)},
        "undo_until": _iso(now + UNDO_WINDOW),
    }


# ---- weight ----

INSERT_WEIGHT = text("""
    INSERT INTO body.weight_entry (user_id, id, measured_at, local_date, weight_kg, source)
    VALUES (:u, :id, :at, :d, :kg, 'manual')
    """)


def log_weight(
    conn: Connection, user: ToolUser, args: LogWeight, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    kg = args.value / ctx.LB_PER_KG if args.unit == "lb" else args.value
    if not 25 <= kg <= 350:
        return {"error": "out_of_range", "message": "That weight looks wrong; ask again."}, {}
    today = local_today(user, now)
    if args.measured_on > today or args.measured_on < today - timedelta(days=30):
        return {"error": "bad_date", "message": "Use a date in the last 30 days."}, {}
    tz = ZoneInfo(user.timezone)
    at = (
        now
        if args.measured_on == today
        else datetime.combine(args.measured_on, datetime.min.time(), tz) + timedelta(hours=8)
    )
    wid = new_id()
    conn.execute(INSERT_WEIGHT, {"u": user.id, "id": wid, "at": at, "d": args.measured_on,
                                 "kg": round(kg, 2)})  # fmt: skip
    w = weight(kg, user)
    assert w is not None
    result = {"logged": w, "measured_on": args.measured_on.isoformat()}
    return result, chip("weight_logged", wid, f"Logged {w['display']}", now)


# ---- injuries ----

INSERT_INJURY = text("""
    INSERT INTO coach.injury (user_id, id, body_region, side, severity, note, started_on, source)
    VALUES (:u, :id, :region, :side, :severity, :note, :today, 'coach_chat')
    """)
AFFECTED = text("""
    SELECT DISTINCT e.slug, e.name FROM training.plan_exercise pe
      JOIN training.plan_session s ON s.user_id = pe.user_id AND s.id = pe.plan_session_id
      JOIN training.exercise e ON e.id = pe.exercise_id
     WHERE pe.user_id = :u AND s.plan_id = :p AND :region = ANY(e.contraindicated_regions)
       AND (s.scheduled_on IS NULL OR s.scheduled_on >= :today)
    """)
RESOLVE = text("""
    UPDATE coach.injury SET resolved_on = :today
     WHERE user_id = :u AND id = :id AND resolved_on IS NULL
    RETURNING body_region
    """)


def record_injury(
    conn: Connection, user: ToolUser, args: RecordInjury, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    today = local_today(user, now)
    iid = new_id()
    conn.execute(INSERT_INJURY, {"u": user.id, "id": iid, "region": args.body_region,
                                 "side": args.side, "severity": args.severity,
                                 "note": args.note, "today": today})  # fmt: skip
    plan_id = active_plan_id(conn, user.id)
    affected = (
        [
            {"slug": r.slug, "name": r.name}
            for r in conn.execute(
                AFFECTED, {"u": user.id, "p": plan_id, "region": args.body_region, "today": today}
            )
        ]
        if plan_id is not None
        else []
    )
    effect = "kept, with a note" if args.severity == "mild" else "left out of new plans"
    where = f"{args.side} {args.body_region}" if args.side else args.body_region
    result = {
        "injury_id": str(iid),
        "recorded": f"{where}, {args.severity}",
        "affected_exercises": affected,
        "effect": f"Exercises loading this area are {effect}.",
    }
    return result, chip("injury_recorded", iid, f"Noted: {where} ({args.severity})", now)


def resolve_injury(
    conn: Connection, user: ToolUser, args: ResolveInjury, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        iid = uuid.UUID(args.injury_id)
    except ValueError:
        return {"error": "unknown_injury"}, {}
    region = conn.execute(
        RESOLVE, {"u": user.id, "id": iid, "today": local_today(user, now)}
    ).scalar_one_or_none()
    if region is None:
        return {"error": "unknown_injury", "message": "No open injury with that id."}, {}
    return {"resolved": region}, chip("injury_resolved", iid, f"{region} marked healed", now)


# ---- food exclusions ----

INSERT_EXCLUSION = text("""
    INSERT INTO coach.food_exclusion (user_id, id, kind, item) VALUES (:u, :id, :kind, :item)
    ON CONFLICT (user_id, kind, item) DO NOTHING
    """)


def record_food_exclusion(
    conn: Connection, user: ToolUser, args: RecordFoodExclusion, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    item = args.item.strip().lower()
    eid = new_id()
    added = conn.execute(
        INSERT_EXCLUSION, {"u": user.id, "id": eid, "kind": args.kind, "item": item}
    ).rowcount
    if not added:
        return {"recorded": f"{item} ({args.kind})", "already_known": True}, {}
    return {"recorded": f"{item} ({args.kind})"}, chip(
        "food_exclusion_recorded", eid, f"Avoiding {item} ({args.kind})", now
    )


# ---- memory ----

ACTIVE_FACTS = text("""
    SELECT id, kind, created_at FROM coach.memory_fact
     WHERE user_id = :u AND superseded_at IS NULL ORDER BY created_at
    """)
SUPERSEDE = text("UPDATE coach.memory_fact SET superseded_at = :at WHERE user_id = :u AND id = :id")
INSERT_FACT = text("""
    INSERT INTO coach.memory_fact (user_id, id, kind, content) VALUES (:u, :id, :kind, :content)
    """)
DELETE_FACT = text("DELETE FROM coach.memory_fact WHERE user_id = :u AND id = :id")


def remember(
    conn: Connection, user: ToolUser, args: Remember, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    facts = list(conn.execute(ACTIVE_FACTS, {"u": user.id}))
    replaced = None
    if len(facts) >= MAX_FACTS:  # §7: at most 50, the oldest 'other' replaced first
        oldest_other = next((f for f in facts if f.kind == "other"), None)
        if oldest_other is None:
            return {"error": "memory_full", "message": "50 facts saved; forget one first."}, {}
        conn.execute(SUPERSEDE, {"u": user.id, "id": oldest_other.id, "at": now})
        replaced = str(oldest_other.id)
    fid = new_id()
    conn.execute(INSERT_FACT, {"u": user.id, "id": fid, "kind": args.kind,
                               "content": args.content.strip()})  # fmt: skip
    result: dict[str, Any] = {"memory_id": str(fid), "saved": args.content.strip()}
    if replaced:
        result["replaced_memory_id"] = replaced
    return result, chip("memory_saved", fid, f"Remembered: {args.content.strip()[:60]}", now)


def forget(
    conn: Connection, user: ToolUser, args: Forget, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        fid = uuid.UUID(args.memory_id)
    except ValueError:
        return {"error": "unknown_memory"}, {}
    if conn.execute(DELETE_FACT, {"u": user.id, "id": fid}).rowcount != 1:
        return {"error": "unknown_memory", "message": "No memory with that id."}, {}
    return {"forgotten": str(fid)}, {}


# ---- check-ins (Pro) ----

CHECKIN_ON_DAY = text("""
    SELECT 1 FROM ops.notification
     WHERE user_id = :u AND category = 'coach_checkin' AND local_date = :d
       AND status = 'scheduled'
    """)
INSERT_CHECKIN = text("""
    INSERT INTO ops.notification (user_id, id, category, template_key, is_ai, scheduled_for,
                                  local_date)
    VALUES (:u, :id, 'coach_checkin', 'coach_checkin_chat', true, :at, :d)
    """)


def schedule_checkin(
    conn: Connection, user: ToolUser, args: ScheduleCheckin, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    tz = ZoneInfo(user.timezone)
    local = args.local_datetime.replace(tzinfo=tz) if args.local_datetime.tzinfo is None else (
        args.local_datetime.astimezone(tz)
    )  # fmt: skip
    if local <= now or local > now + timedelta(days=CHECKIN_MAX_DAYS):
        return {"error": "bad_time", "message": f"Pick a time in the next {CHECKIN_MAX_DAYS} "
                                                "days."}, {}  # fmt: skip
    if conn.execute(CHECKIN_ON_DAY, {"u": user.id, "d": local.date()}).first():
        return {"error": "already_scheduled", "message": "One check-in a day at most."}, {}
    nid = new_id()
    conn.execute(INSERT_CHECKIN, {"u": user.id, "id": nid, "at": local, "d": local.date()})
    when = local.strftime("%a %d %b, %H:%M")
    return (
        {"scheduled_for": when, "topic": args.topic,
         "note": "Quiet hours and daily limits still apply."},  # fmt: skip
        {"type": "checkin_scheduled", "id": str(nid), "summary": f"Check-in {when}"},
    )


# ---- proposals (Pro) ----


def _violations(err: ApiError) -> dict[str, Any]:
    return {
        "ok": False,
        "violations": [v.get("message", "") for v in err.details.get("violations", [])],
        "message": "The engine refused this change; explain why and suggest something else.",
    }


def propose_plan_change(
    conn: Connection, user: ToolUser, args: ProposePlanChange, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    d = args.details
    required: dict[str, list[object]] = {
        "swap_exercise": [d.plan_exercise_id],
        "adjust_sets": [d.plan_exercise_id, d.sets_delta],
        "move_session": [d.from_day, d.to_day],
        "deload_week": [],
    }
    if any(v is None for v in required[args.change_type]):
        message = f"{args.change_type} needs more details (see the tool)."
        return {"error": "missing_details", "message": message}, {}
    try:
        p = proposals.create(conn, user.id, user.tier, args.change_type, d.model_dump(),
                             args.reason, now)  # fmt: skip
    except ApiError as err:
        if err.code == "PLAN_VALIDATION_FAILED":
            return _violations(err), {}
        if err.code == "NOT_FOUND":
            return {"error": "not_found", "details": err.details}, {}
        raise
    result = {"ok": True, "proposal_id": p["id"], "summary": p["summary"],
              "message": "Proposed. The user accepts it in the app."}  # fmt: skip
    action = {"type": "plan_change_proposed", "proposal_id": p["id"], "summary": p["summary"],
              "plan_id": p["plan_id"]}  # fmt: skip
    return result, action


def propose_target_change(
    conn: Connection, user: ToolUser, args: ProposeTargetChange, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        p = proposals.create(conn, user.id, user.tier, "target_change",
                             {"direction": args.direction}, args.reason, now)  # fmt: skip
    except ApiError as err:
        if err.code == "PLAN_VALIDATION_FAILED":
            return _violations(err), {}
        raise
    result = {"ok": True, "proposal_id": p["id"], "summary": p["summary"],
              "message": "Proposed. The user accepts it in the app."}  # fmt: skip
    return result, {"type": "target_change_proposed", "proposal_id": p["id"],
                    "summary": p["summary"]}  # fmt: skip


# ---- safety ----


def flag_safety(
    conn: Connection, user: ToolUser, args: FlagSafety, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    """§8.3: the model noticed what the pre-screen missed. The server runs the same action as the
    pre-screen category (event, restrictions, pauses) and the model follows the template's
    guidance in this reply, rather than the template replacing it."""
    action = safety_actions.apply(conn, safety_content.load(settings.app_env), user.id,
                                  args.category, detector="model_flag", now=now,
                                  message_at=now)  # fmt: skip
    result: dict[str, Any] = {"recorded": True, "guidance": action.guidance}
    if action.coaching_paused:
        result["coaching_paused"] = True
    return result, {"type": "safety_flagged", "category": action.category,
                    "coaching_paused": action.coaching_paused}  # fmt: skip
