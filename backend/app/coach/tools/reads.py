"""
app/coach/tools/reads.py
========================

The coach's read tools (prd/05 §6): today, trends, the plan, an exercise's history, the
exercises the engine allows, and food lookups. They change nothing. Every number comes from the
user's data or the engine, already in the user's units with a `display` string, so the model
never computes or converts one (C2).

**F19, GP2's macro gaps.** GP2's insight engine collapsed a user's recent meals into one macro
profile (per day logged, not per day of the window) and compared each macro's share of calories
with a fixed table per goal. `get_trends` keeps that arithmetic and drops the table: each
macro's share of the average logged day is compared with its share of the user's own target,
and the gaps are listed largest first, in percentage points.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.coach import context as ctx
from app.coach.tools.base import ToolUser
from app.coach.tools.definitions import (
    FindExercises,
    GetExerciseHistory,
    GetPlan,
    GetToday,
    GetTrends,
    LookupFood,
)
from app.db.queries import training as training_q
from app.engine.core.selection import EXERCISE_LEVELS, blocked_regions, user_level
from app.engine.core.trend import trend_series
from app.engine.service import active_plan_id, load_catalogue, load_input, plan_out
from app.nutrition import catalogue as foods

LB = ctx.LB_PER_KG


def local_today(user: ToolUser, now: datetime) -> date:
    return now.astimezone(ZoneInfo(user.timezone)).date()


def weight(kg: float | None, user: ToolUser) -> dict[str, Any] | None:
    if kg is None:
        return None
    return {"kg": round(kg, 1), "lb": round(kg * LB, 1), "display": ctx.fmt_weight(kg, user.units)}  # type: ignore[arg-type]


def _num(value: Any) -> float:
    return float(value) if value is not None else 0.0


# ---- get_today ----

SUMMARY = text("""
    SELECT kcal, protein_g, carbs_g, fat_g, meal_count FROM nutrition.daily_summary
     WHERE user_id = :u AND local_date = :d
    """)
TARGET = text("""
    SELECT kcal, protein_g, carbs_g, fat_g, method, effective_from FROM nutrition.target
     WHERE user_id = :u AND effective_from <= :d ORDER BY effective_from DESC LIMIT 1
    """)
MEALS = text("""
    SELECT m.meal_type, m.kcal, m.protein_g, m.occurred_at,
           array_agg(i.display_name ORDER BY i.id) FILTER (WHERE i.id IS NOT NULL) AS items
      FROM nutrition.meal m
      LEFT JOIN nutrition.meal_item i ON i.user_id = m.user_id AND i.meal_id = m.id
     WHERE m.user_id = :u AND m.local_date = :d
     GROUP BY m.id, m.meal_type, m.kcal, m.protein_g, m.occurred_at ORDER BY m.occurred_at
    """)
SESSION = text("""
    SELECT s.title, s.is_deload, EXISTS (
             SELECT 1 FROM training.workout w WHERE w.user_id = s.user_id
                AND w.plan_session_id = s.id AND w.ended_at IS NOT NULL) AS done
      FROM training.plan_session s
      JOIN training.plan p ON p.user_id = s.user_id AND p.id = s.plan_id AND p.status = 'active'
     WHERE s.user_id = :u AND s.scheduled_on = :d
    """)
COACH_USED = text("""
    SELECT c.used, c.bonus, l.limit_value FROM billing.plan_limit l
      LEFT JOIN billing.usage_counter c ON c.user_id = :u AND c.feature = l.feature
                                       AND c.period_start = :d
     WHERE l.tier = :t AND l.feature = 'coach_message' AND l.period = 'day'
    """)
QUOTA_DAY = text("SELECT quota_timezone FROM identity.app_user WHERE id = :u")


def get_today(conn: Connection, user: ToolUser, args: GetToday, now: datetime) -> dict[str, Any]:
    today = local_today(user, now)
    s = conn.execute(SUMMARY, {"u": user.id, "d": today}).one_or_none()
    t = conn.execute(TARGET, {"u": user.id, "d": today}).one_or_none()
    eaten = {k: _num(getattr(s, k, 0)) for k in ("kcal", "protein_g", "carbs_g", "fat_g")}
    targets = (
        {k: _num(getattr(t, k)) for k in ("kcal", "protein_g", "carbs_g", "fat_g")}
        if t is not None
        else None
    )
    remaining = {k: round(targets[k] - eaten[k]) for k in targets} if targets is not None else None
    meals = [
        {"meal_type": m.meal_type, "kcal": round(_num(m.kcal)), "items": list(m.items or [])}
        for m in conn.execute(MEALS, {"u": user.id, "d": today})
    ]
    session = conn.execute(SESSION, {"u": user.id, "d": today}).one_or_none()
    qtz = conn.execute(QUOTA_DAY, {"u": user.id}).scalar_one()
    q = conn.execute(
        COACH_USED, {"u": user.id, "t": user.tier, "d": now.astimezone(ZoneInfo(qtz)).date()}
    ).one_or_none()
    left = None
    if q is not None and user.tier == "free":
        left = max(0, q.limit_value + (q.bonus or 0) - (q.used or 0))
    display = f"{ctx.fmt_int(eaten['kcal'])} kcal eaten"
    if targets is not None:
        display += f" of {ctx.fmt_int(targets['kcal'])} kcal"
    return {
        "date": today.isoformat(),
        "eaten": {k: round(v) for k, v in eaten.items()},
        "targets": {k: round(v) for k, v in targets.items()} if targets else None,
        "remaining": remaining,
        "meals_logged": int(getattr(s, "meal_count", 0) or 0),
        "meals": meals,
        "planned_session": (
            {"title": session.title, "done": session.done, "deload": session.is_deload}
            if session is not None
            else None
        ),
        "coach_messages_left_today": left,
        "display": display,
    }


# ---- get_trends (F19) ----

DAYS = text("""
    SELECT local_date, kcal, protein_g, carbs_g, fat_g FROM nutrition.daily_summary
     WHERE user_id = :u AND local_date > :start AND local_date <= :end AND meal_count > 0
       AND kcal > 0
    """)
WEIGHTS = text("""
    SELECT local_date, weight_kg FROM body.weight_entry
     WHERE user_id = :u AND local_date > :start AND local_date <= :end
    """)
DONE = text("""
    SELECT count(*) FROM training.workout
     WHERE user_id = :u AND ended_at IS NOT NULL AND local_date > :start AND local_date <= :end
    """)
PLANNED = text("""
    SELECT count(*) FROM training.plan_session
     WHERE user_id = :u AND plan_id = :p AND scheduled_on > :start AND scheduled_on <= :end
    """)
MIN_DAYS_FOR_GAPS = 3


def macro_gaps(days: list[dict[str, float]], target: dict[str, float]) -> list[dict[str, Any]]:
    """Each macro's share of calories on the average logged day, against the target's share.

    Gaps are in percentage points, largest first (GP2's `compute_gaps`, F19)."""

    def shares(p: float, c: float, f: float) -> dict[str, float]:
        energy = 4 * p + 4 * c + 9 * f
        if energy <= 0:
            return {"protein": 0.0, "carbs": 0.0, "fat": 0.0}
        return {"protein": 400 * p / energy, "carbs": 400 * c / energy, "fat": 900 * f / energy}

    n = len(days)
    avg = {k: sum(d[k] for d in days) / n for k in ("protein_g", "carbs_g", "fat_g")}
    seen = shares(avg["protein_g"], avg["carbs_g"], avg["fat_g"])
    want = shares(target["protein_g"], target["carbs_g"], target["fat_g"])
    gaps = []
    for macro in ("protein", "carbs", "fat"):
        gap = seen[macro] - want[macro]
        gaps.append(
            {
                "macro": macro,
                "share_pct": round(seen[macro], 1),
                "target_share_pct": round(want[macro], 1),
                "gap_points": round(gap, 1),
                "display": (
                    f"{macro} {seen[macro]:.0f}% of calories vs {want[macro]:.0f}% target "
                    f"({'+' if gap >= 0 else '−'}{abs(gap):.0f} points)"
                ),
            }
        )
    gaps.sort(key=lambda g: -abs(float(g["gap_points"])))
    return gaps


def get_trends(conn: Connection, user: ToolUser, args: GetTrends, now: datetime) -> dict[str, Any]:
    end = local_today(user, now)
    start = end - timedelta(days=args.range_days)
    days = [
        {k: _num(getattr(r, k)) for k in ("kcal", "protein_g", "carbs_g", "fat_g")}
        for r in conn.execute(DAYS, {"u": user.id, "start": start, "end": end})
    ]
    weigh_ins = [
        (r.local_date, float(r.weight_kg))
        for r in conn.execute(WEIGHTS, {"u": user.id, "start": start, "end": end})
    ]
    rate = ctx.weight_rate(weigh_ins)
    series = trend_series(weigh_ins)
    done = conn.execute(DONE, {"u": user.id, "start": start, "end": end}).scalar_one()
    plan_id = active_plan_id(conn, user.id)
    planned = (
        conn.execute(PLANNED, {"u": user.id, "p": plan_id, "start": start, "end": end}).scalar_one()
        if plan_id is not None
        else 0
    )
    t = conn.execute(TARGET, {"u": user.id, "d": end}).one_or_none()
    avg_kcal = sum(d["kcal"] for d in days) / len(days) if days else None
    gaps = None
    if t is not None and len(days) >= MIN_DAYS_FOR_GAPS:
        gaps = macro_gaps(days, {k: _num(getattr(t, k)) for k in ("protein_g", "carbs_g", "fat_g")})
    return {
        "range_days": args.range_days,
        "weight": {
            "trend": weight(series[-1][1], user) if series else None,
            "change_per_week": (
                {"kg": round(rate, 2), "lb": round(rate * LB, 2),
                 "display": ctx.fmt_rate(rate, user.units)}  # type: ignore[arg-type]
                if rate is not None
                else None
            ),  # fmt: skip
            "weigh_ins": len(weigh_ins),
        },
        "intake": {
            "average_kcal": round(avg_kcal) if avg_kcal is not None else None,
            "days_logged": len(days),
            "target_kcal": round(_num(t.kcal)) if t is not None else None,
        },
        "sessions": {"done": done, "planned": planned},
        "macro_gaps": gaps,
        "macro_gaps_note": (
            None if gaps is not None else f"needs a target and {MIN_DAYS_FOR_GAPS}+ logged days"
        ),
    }


# ---- get_plan ----


def get_plan(conn: Connection, user: ToolUser, args: GetPlan, now: datetime) -> dict[str, Any]:
    plan_id = active_plan_id(conn, user.id)
    if plan_id is None:
        return {"plan": None, "message": "No active plan."}
    plan = plan_out(conn, user.id, plan_id)
    assert plan is not None
    today = local_today(user, now)
    starts = date.fromisoformat(plan["starts_on"])
    current = max(1, (today - starts).days // 7 + 1)
    week = (
        current
        if args.week == "current"
        else current + 1 if args.week == "next" else int(args.week)
    )
    weeks = max((s["week_no"] for s in plan["sessions"]), default=0)
    sessions = []
    for s in plan["sessions"]:
        if s["week_no"] != week:
            continue
        item: dict[str, Any] = {
            "scheduled_on": s["scheduled_on"],
            "title": s["title"],
            "deload": s["is_deload"],
        }
        if args.include_exercises:
            item["exercises"] = [
                {
                    "plan_exercise_id": str(e["id"]),
                    "slug": e["slug"],
                    "name": e["name"],
                    "sets": e["sets"],
                    "reps": f"{e['rep_min']}–{e['rep_max']}",
                    "target_rir": e["target_rir"],
                    "rest_seconds": e["rest_seconds"],
                    "suggested_load": weight(e["load_kg_suggested"], user),
                }
                for e in s["exercises"]
            ]
        sessions.append(item)
    return {
        "plan": plan["template"]["title"],
        "week": week,
        "weeks": weeks,
        "current_week": current,
        "sessions": sessions,
    }


# ---- get_exercise_history ----


def get_exercise_history(
    conn: Connection, user: ToolUser, args: GetExerciseHistory, now: datetime
) -> dict[str, Any]:
    catalogue, ids = load_catalogue(conn)
    if args.exercise_slug not in ids:
        return {"error": "unknown_exercise", "message": f"No exercise {args.exercise_slug!r}."}
    eid = ids[args.exercise_slug]
    sets = training_q.last_sets(conn, user.id, eid, args.limit or 5)
    prog = training_q.progress(conn, user.id, eid)
    return {
        "exercise": catalogue[args.exercise_slug].name,
        "sets": [
            {
                "completed_at": r.completed_at.isoformat(),
                "reps": r.reps,
                "load": weight(float(r.load_kg), user) if r.load_kg is not None else None,
                "rir": r.rir,
            }
            for r in sets
        ],
        "best_estimated_1rm": (
            weight(float(prog.best_e1rm_kg), user)
            if prog is not None and prog.best_e1rm_kg is not None
            else None
        ),
        "sessions": prog.sessions_count if prog is not None else 0,
    }


# ---- find_exercises ----


def find_exercises(
    conn: Connection, user: ToolUser, args: FindExercises, now: datetime
) -> dict[str, Any]:
    if args.pattern is None and args.muscle is None:
        return {"error": "pattern_or_muscle_required"}
    inp = load_input(conn, user.id, local_today(user, now))
    catalogue, _ = load_catalogue(conn)
    equipment = set(args.equipment) & set(inp.equipment) if args.equipment else inp.equipment
    blocked = blocked_regions(inp) | set(args.avoid_regions or [])
    found = []
    for e in catalogue.values():
        if args.pattern and e.pattern != args.pattern:
            continue
        if (
            args.muscle
            and args.muscle != e.primary_muscle
            and args.muscle not in (e.secondary_muscles)
        ):
            continue
        if not set(e.equipment) <= equipment or set(e.contraindicated_regions) & blocked:
            continue
        if EXERCISE_LEVELS[e.level] > user_level(inp) + 1:
            continue
        found.append(
            {
                "slug": e.slug,
                "name": e.name,
                "pattern": e.pattern,
                "primary_muscle": e.primary_muscle,
                "equipment": list(e.equipment),
                "level": e.level,
            }
        )
    found.sort(key=lambda x: (x["level"] != "beginner", x["name"]))
    return {"exercises": found[: args.limit or 8]}


# ---- lookup_food ----


def lookup_food(
    conn: Connection, user: ToolUser, args: LookupFood, now: datetime
) -> dict[str, Any]:
    try:
        hits = foods.search(conn, user.id, args.query, limit=5)
    except foods.InvalidQuery:
        return {"error": "invalid_query", "message": "Use 2 to 80 characters."}
    results = []
    for h in hits:
        r = h.row
        per100 = {k: round(_num(getattr(r, k)), 1) for k in ("kcal", "protein_g", "carbs_g",
                                                             "fat_g", "fiber_g")}  # fmt: skip
        item: dict[str, Any] = {"name": r.name, "brand": r.brand, "per_100g": per100,
                                "source": r.source}  # fmt: skip
        if args.quantity_g:
            amount = {k: round(v * args.quantity_g / 100, 1) for k, v in per100.items()}
            grams = args.quantity_g
            oz = grams / 28.3495
            item["for_quantity"] = {
                **amount,
                "quantity_g": grams,
                "display": (
                    f"{grams:.0f} g ({oz:.1f} oz): {amount['kcal']:.0f} kcal, "
                    f"{amount['protein_g']:.0f} g protein"
                ),
            }
        results.append(item)
    return {"query": args.query, "results": results}
