"""
app/engine/weekly_job.py
========================

WHY THIS FILE EXISTS
--------------------
The Sunday-night job (prd/06 §8, §3.6, prd/05 §10): for every user with an active plan it
reads the week, computes the metrics, and writes the review. For Pro it also runs the adaptive
estimate and the adjustment table and applies what they decide. It is the one place the pure
`core/weekly.py` and `core/adaptive.py` meet the database.

HOW IT WORKS
------------
- **Which week:** the 7 local days ending on the user's most recent Sunday, so a user east of
  UTC (already Monday when the 22:00 UTC job runs) gets the week that just ended. A review
  already written for that week is never redone (`coach.weekly_review` primary key), so
  re-running the job is safe.
- **For everyone:** `body.trend_daily` for the Sunday (trend weight, complete intake days) and
  a `template` review (`content/reviews/weekly_v1.yaml`) with the metrics. Pro's AI-written
  text arrives with M6; until then Pro gets the template too.
- **For Pro:** the adaptive estimate (stored in `trend_daily`); when it moves the target, a
  new `nutrition.target` from Monday with `method = 'adaptive'` and the full inputs. Then the
  §8 table: a calorie change becomes a target from Monday as well; "deload forward" makes next
  week's sessions a deload in place (sets −40 %, RIR +2, `is_deload`). Suggestions (fewer
  days, a swap) are recorded for the review and the coach; nothing is applied for them.
- **Undo** (`undo_review`, within 7 days): the target rows the review wrote are deleted, so
  the previous target applies again, and next week's sessions get back the sets, RIR and
  flag they had. The review keeps a record that it was undone. Changes are made in place
  rather than as a new plan version, so a session done earlier in the block stays done
  (prd/06 Resolved questions, M5 S8).

Runs as app_worker (BYPASSRLS), across users, in the cron's transaction.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import date, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from sqlalchemy import Connection, text

from app.body.trend import SEED_DAYS
from app.core.problems import ApiError
from app.engine.core.adaptive import Estimate, IntakeDay, adaptive_targets, estimate, is_complete
from app.engine.core.deload import deload_rir, deload_sets
from app.engine.core.targets import Targets, compute_targets
from app.engine.core.trend import trend_series
from app.engine.core.weekly import AdjustInput, WeekData, WeekMetrics, adjustments, week_metrics
from app.engine.service import load_input, local_today

UNDO_DAYS = 7
INTAKE_DAYS = 28
WEIGHT_DAYS = SEED_DAYS + 7  # the trend now and a week ago, each seeded (app/body/trend.py)
LIFT_DAYS = 35
REVIEWS = Path(__file__).resolve().parents[2] / "content" / "reviews" / "weekly_v1.yaml"

DUE = text("""
    SELECT u.id, u.timezone, coalesce(e.tier, 'free') AS tier, p.id AS plan_id
      FROM training.plan p
      JOIN identity.app_user u ON u.id = p.user_id
      LEFT JOIN billing.entitlement e ON e.user_id = u.id
     WHERE p.status = 'active' AND u.status = 'active'
     ORDER BY u.id
    """)
HAS_REVIEW = text("""
    SELECT 1 FROM coach.weekly_review WHERE user_id = :u AND week_start = :w
    """)
INTAKE = text("""
    SELECT local_date, kcal, meal_count, target_kcal FROM nutrition.daily_summary
     WHERE user_id = :u AND local_date BETWEEN :start AND :end ORDER BY local_date
    """)
WEIGHTS = text("""
    SELECT local_date, weight_kg FROM body.weight_entry
     WHERE user_id = :u AND local_date BETWEEN :start AND :end ORDER BY measured_at
    """)
PLANNED = text("""
    SELECT count(*) FROM training.plan_session
     WHERE user_id = :u AND plan_id = :p AND scheduled_on BETWEEN :start AND :end
    """)
DONE = text("""
    SELECT count(*) FROM training.workout
     WHERE user_id = :u AND ended_at IS NOT NULL AND local_date BETWEEN :start AND :end
    """)
EFFORTS = text("""
    SELECT perceived_effort FROM training.workout
     WHERE user_id = :u AND ended_at IS NOT NULL AND perceived_effort IS NOT NULL
       AND local_date BETWEEN :start AND :end
    """)
RIR_GAPS = text("""
    SELECT pe.target_rir - s.rir AS gap
      FROM training.workout w
      JOIN training.workout_set s ON s.user_id = w.user_id AND s.workout_id = w.id
      JOIN training.plan_exercise pe ON pe.user_id = w.user_id
           AND pe.plan_session_id = w.plan_session_id AND pe.exercise_id = s.exercise_id
     WHERE w.user_id = :u AND w.ended_at IS NOT NULL AND NOT s.is_warmup
       AND s.rir IS NOT NULL AND pe.target_rir IS NOT NULL
       AND w.local_date BETWEEN :start AND :end
    """)
MAIN_LIFTS = text("""
    SELECT DISTINCT e.id, e.slug FROM training.plan_exercise pe
      JOIN training.plan_session ps ON ps.user_id = pe.user_id AND ps.id = pe.plan_session_id
      JOIN training.exercise e ON e.id = pe.exercise_id
     WHERE pe.user_id = :u AND ps.plan_id = :p AND pe.position <= 2
    """)
LIFT_SETS = text("""
    SELECT s.exercise_id, w.local_date, w.id AS workout_id, s.reps, s.load_kg, s.rir
      FROM training.workout w
      JOIN training.workout_set s ON s.user_id = w.user_id AND s.workout_id = w.id
     WHERE w.user_id = :u AND w.ended_at IS NOT NULL AND NOT s.is_warmup
       AND s.exercise_id = ANY(:ids) AND w.local_date BETWEEN :start AND :end
    """)
CURRENT_TARGET = text("""
    SELECT effective_from, kcal, method FROM nutrition.target
     WHERE user_id = :u AND effective_from <= :day ORDER BY effective_from DESC LIMIT 1
    """)
PREVIOUS_TDEE = text("""
    SELECT tdee_estimate_kcal FROM body.trend_daily
     WHERE user_id = :u AND local_date < :day AND tdee_estimate_kcal IS NOT NULL
     ORDER BY local_date DESC LIMIT 1
    """)
UPSERT_TREND = text("""
    INSERT INTO body.trend_daily (user_id, local_date, trend_weight_kg, tdee_estimate_kcal,
                                  tdee_confidence, intake_days)
    VALUES (:u, :day, :trend, :tdee, :conf, :days)
    ON CONFLICT (user_id, local_date) DO UPDATE SET
        trend_weight_kg = EXCLUDED.trend_weight_kg,
        tdee_estimate_kcal = EXCLUDED.tdee_estimate_kcal,
        tdee_confidence = EXCLUDED.tdee_confidence, intake_days = EXCLUDED.intake_days
    """)
UPSERT_TARGET = text("""
    INSERT INTO nutrition.target (user_id, effective_from, kcal, protein_g, carbs_g, fat_g,
                                  method, inputs, plan_id)
    VALUES (:u, :day, :kcal, :protein, :carbs, :fat, 'adaptive', CAST(:inputs AS jsonb), :plan_id)
    ON CONFLICT (user_id, effective_from) DO UPDATE SET
        kcal = EXCLUDED.kcal, protein_g = EXCLUDED.protein_g, carbs_g = EXCLUDED.carbs_g,
        fat_g = EXCLUDED.fat_g, method = EXCLUDED.method, inputs = EXCLUDED.inputs,
        plan_id = EXCLUDED.plan_id
    """)
PLAN = text("""
    SELECT starts_on, ends_on, snapshot FROM training.plan WHERE user_id = :u AND id = :p
    """)
WEEK_SESSIONS = text("""
    SELECT id, is_deload FROM training.plan_session
     WHERE user_id = :u AND plan_id = :p AND week_no = :week
    """)
SESSION_EXERCISES = text("""
    SELECT id, sets, target_rir FROM training.plan_exercise
     WHERE user_id = :u AND plan_session_id = ANY(:ids)
    """)
SET_EXERCISE = text("""
    UPDATE training.plan_exercise SET sets = :sets, target_rir = :rir
     WHERE user_id = :u AND id = :id
    """)
SET_DELOAD = text("""
    UPDATE training.plan_session SET is_deload = :deload WHERE user_id = :u AND id = ANY(:ids)
    """)
BUMP_PLAN = text("""
    UPDATE training.plan SET row_version = row_version + 1 WHERE user_id = :u AND id = :p
    """)
INSERT_REVIEW = text("""
    INSERT INTO coach.weekly_review (user_id, week_start, kind, metrics, body_text, changes)
    VALUES (:u, :w, 'template', CAST(:metrics AS jsonb), :body, CAST(:changes AS jsonb))
    ON CONFLICT (user_id, week_start) DO NOTHING
    """)
REVIEW = text("""
    SELECT week_start, kind, metrics, body_text, changes, created_at FROM coach.weekly_review
     WHERE user_id = :u AND week_start = :w
    """)
REVIEWS_PAGE = text("""
    SELECT week_start, kind, metrics, body_text, changes, created_at FROM coach.weekly_review
     WHERE user_id = :u ORDER BY week_start DESC LIMIT :limit
    """)
SET_CHANGES = text("""
    UPDATE coach.weekly_review SET changes = CAST(:changes AS jsonb)
     WHERE user_id = :u AND week_start = :w
    """)
DELETE_TARGET = text("""
    DELETE FROM nutrition.target
     WHERE user_id = :u AND effective_from = :day AND method = 'adaptive'
    """)


def week_end_for(local: date) -> date:
    """The most recent Sunday on or before `local`."""
    return local - timedelta(days=(local.weekday() + 1) % 7)


def _e1rm(load: float | None, reps: int, rir: int | None) -> float | None:
    if load is None or load <= 0 or reps + (rir or 0) > 12:
        return None
    return load * (1 + (reps + (rir or 0)) / 30)


def load_week(conn: Connection, user_id: uuid.UUID, plan_id: uuid.UUID, week_end: date) -> WeekData:
    start = week_end - timedelta(days=6)
    window = {"u": user_id, "start": start, "end": week_end}
    intake = tuple(
        IntakeDay(
            r.local_date,
            float(r.kcal),
            int(r.meal_count),
            float(r.target_kcal) if r.target_kcal is not None else None,
        )
        for r in conn.execute(
            INTAKE, {**window, "start": week_end - timedelta(days=INTAKE_DAYS - 1)}
        )
    )
    weigh_ins = tuple(
        (r.local_date, float(r.weight_kg))
        for r in conn.execute(
            WEIGHTS, {**window, "start": week_end - timedelta(days=WEIGHT_DAYS - 1)}
        )
    )
    lifts = {r.id: r.slug for r in conn.execute(MAIN_LIFTS, {"u": user_id, "p": plan_id})}
    best: dict[tuple[uuid.UUID, uuid.UUID], tuple[date, float]] = {}
    if lifts:
        rows = conn.execute(
            LIFT_SETS,
            {**window, "start": week_end - timedelta(days=LIFT_DAYS - 1), "ids": list(lifts)},
        )
        for r in rows:
            e = _e1rm(float(r.load_kg) if r.load_kg is not None else None, r.reps, r.rir)
            key = (r.exercise_id, r.workout_id)
            if e is not None and (key not in best or e > best[key][1]):
                best[key] = (r.local_date, e)
    main: dict[str, tuple[tuple[date, float], ...]] = {}
    for exercise_id, slug in lifts.items():
        sessions = sorted(v for (ex, _), v in best.items() if ex == exercise_id)
        if sessions:
            main[slug] = tuple(sessions)
    return WeekData(
        week_end=week_end,
        sessions_planned=conn.execute(PLANNED, {**window, "p": plan_id}).scalar_one(),
        sessions_done=conn.execute(DONE, window).scalar_one(),
        intake=intake,
        weigh_ins=weigh_ins,
        main_lifts=main,
        rir_gaps=tuple(float(r.gap) for r in conn.execute(RIR_GAPS, window)),
        efforts=tuple(int(r.perceived_effort) for r in conn.execute(EFFORTS, window)),
    )


def _next_week(
    conn: Connection, user_id: uuid.UUID, plan_id: uuid.UUID, week_end: date
) -> int | None:
    """The block week after this one, when it exists and isn't already a deload."""
    plan = conn.execute(PLAN, {"u": user_id, "p": plan_id}).one()
    week = (week_end + timedelta(days=1) - plan.starts_on).days // 7 + 1
    if week < 1 or plan.starts_on + timedelta(days=(week - 1) * 7) > plan.ends_on:
        return None
    sessions = conn.execute(WEEK_SESSIONS, {"u": user_id, "p": plan_id, "week": week}).all()
    if not sessions or any(s.is_deload for s in sessions):
        return None
    return int(week)


def _target_row(t: Targets) -> dict[str, Any]:
    return {
        "kcal": t.kcal,
        "protein": t.protein_g,
        "carbs": t.carbs_g,
        "fat": t.fat_g,
        "inputs": json.dumps(t.inputs, default=str),
    }


def weekly_for_user(
    conn: Connection, user_id: uuid.UUID, tier: str, plan_id: uuid.UUID, week_end: date
) -> dict[str, Any] | None:
    """The review for one user and week, and (Pro) the changes; None if already done."""
    week_start = week_end - timedelta(days=6)
    if conn.execute(HAS_REVIEW, {"u": user_id, "w": week_start}).first():
        return None
    try:
        inp = load_input(conn, user_id, week_end)
    except ApiError:
        return None  # no profile, height or weight any more: nothing to plan with
    pro = tier == "pro"
    data = load_week(conn, user_id, plan_id, week_end)
    metrics = week_metrics(data)
    last = week_metrics(load_week(conn, user_id, plan_id, week_end - timedelta(days=7)))

    formula = compute_targets(inp)
    current = conn.execute(CURRENT_TARGET, {"u": user_id, "day": week_end}).one_or_none()
    current_kcal = float(current.kcal) if current else float(formula.kcal)
    monday = week_end + timedelta(days=1)
    applied: list[dict[str, Any]] = []

    est: Estimate | None = None
    new_targets: Targets | None = None
    if pro:
        prev = conn.execute(PREVIOUS_TDEE, {"u": user_id, "day": week_end}).scalar_one_or_none()
        est = estimate(
            week_end,
            data.intake,
            data.weigh_ins,
            float(formula.inputs["tdee_kcal"]),
            float(prev) if prev is not None else None,
        )
        if est.applied:
            candidate = adaptive_targets(inp, est, current_kcal)
            if abs(candidate.kcal - current_kcal) >= 50:
                new_targets = candidate
                applied.append(
                    {
                        "kind": "kcal",
                        "rule": "adaptive",
                        "kcal_delta": int(candidate.kcal - current_kcal),
                    }
                )

    next_week = _next_week(conn, user_id, plan_id, week_end)
    changes = adjustments(
        AdjustInput(
            goal=formula.goal_used,
            weight_kg=inp.weight_kg,
            target_rate_per_week=formula.inputs.get("rate_per_week"),
            this_week=metrics,
            last_week=last,
            weigh_ins=data.weigh_ins,
            intake=data.intake,
            today=week_end,
            adaptive_confidence=est.confidence if est else 0.0,
            adaptive_applied=new_targets is not None,
            current_kcal=current_kcal,
            floor_kcal=float(formula.inputs["floor_kcal"]),
            deload_possible=next_week is not None,
            pro=pro,
        )
    )

    for change in changes:
        if change.kind == "kcal":
            base = compute_targets(inp, kcal_override=current_kcal + change.kcal_delta)
            new_targets = replace(
                base,
                method="adaptive",
                inputs={
                    **base.inputs,
                    "weekly_rule": change.rule,
                    "kcal_delta": change.kcal_delta,
                    "previous_kcal": current_kcal,
                },
            )
            applied.append(change.as_json())
        elif change.kind == "deload_forward" and next_week is not None:
            applied.append(
                {
                    **change.as_json(),
                    "week_no": next_week,
                    "previous": _deload(conn, user_id, plan_id, next_week),
                }
            )
        else:
            applied.append(change.as_json())

    if new_targets is not None:
        conn.execute(
            UPSERT_TARGET,
            {"u": user_id, "day": monday, "plan_id": plan_id, **_target_row(new_targets)},
        )
        for a in applied:
            if a["kind"] == "kcal":
                a.update(
                    effective_from=monday.isoformat(),
                    new_kcal=new_targets.kcal,
                    previous_kcal=current_kcal,
                )

    window_start = week_end - timedelta(days=20)
    series = trend_series(data.weigh_ins)
    conn.execute(
        UPSERT_TREND,
        {
            "u": user_id,
            "day": week_end,
            "trend": round(series[-1][1], 2) if series else None,
            "tdee": round(est.tdee_kcal) if est and pro else None,
            "conf": round(est.confidence, 3) if est and pro else None,
            "days": sum(1 for d in data.intake if d.local_date >= window_start and is_complete(d)),
        },
    )

    review_metrics = {
        **metrics.as_json(),
        "adaptive": (
            None
            if est is None
            else {
                "tdee_estimate_kcal": round(est.tdee_kcal),
                "confidence": round(est.confidence, 3),
                "applied": est.applied,
                "flag": est.flag,
            }
        ),
    }
    record = {"tier": tier, "plan_id": str(plan_id), "items": applied, "undone_at": None}
    body = render_review(metrics, applied, est, new_targets)
    conn.execute(
        INSERT_REVIEW,
        {
            "u": user_id,
            "w": week_start,
            "metrics": json.dumps(review_metrics, default=str),
            "body": body,
            "changes": json.dumps(record, default=str),
        },
    )
    return {
        "user_id": str(user_id),
        "week_start": week_start.isoformat(),
        "changes": [a["kind"] for a in applied],
    }


def _deload(conn: Connection, user_id: uuid.UUID, plan_id: uuid.UUID, week: int) -> dict[str, Any]:
    """Make `week` a deload in place; returns what it was, for the undo."""
    sessions = [
        r.id for r in conn.execute(WEEK_SESSIONS, {"u": user_id, "p": plan_id, "week": week})
    ]
    previous = []
    for e in conn.execute(SESSION_EXERCISES, {"u": user_id, "ids": sessions}).all():
        previous.append({"id": str(e.id), "sets": e.sets, "target_rir": e.target_rir})
        conn.execute(
            SET_EXERCISE,
            {
                "u": user_id,
                "id": e.id,
                "sets": deload_sets(e.sets),
                "rir": deload_rir(e.target_rir) if e.target_rir is not None else None,
            },
        )
    conn.execute(SET_DELOAD, {"u": user_id, "ids": sessions, "deload": True})
    conn.execute(BUMP_PLAN, {"u": user_id, "p": plan_id})
    return {"sessions": [str(s) for s in sessions], "exercises": previous}


def run_weekly(conn: Connection, now: datetime | None = None) -> dict[str, Any]:
    """The cron: every user with an active plan, for the week ending their latest Sunday."""
    now = now or datetime.now(ZoneInfo("UTC"))
    done, skipped, changed = 0, 0, 0
    for row in conn.execute(DUE).all():
        week_end = week_end_for(local_today(row.timezone, now))
        result = weekly_for_user(conn, row.id, row.tier, row.plan_id, week_end)
        if result is None:
            skipped += 1
            continue
        done += 1
        if any(k not in ("on_track",) for k in result["changes"]):
            changed += 1
    return {"reviews": done, "skipped": skipped, "with_changes": changed}


# ---- reading and undoing (the API) ----


def review_out(row: Any) -> dict[str, Any]:
    changes = row.changes or {}
    items = changes.get("items", [])
    undoable = changes.get("undone_at") is None and any(
        i["kind"] in ("kcal", "deload_forward") for i in items
    )
    return {
        "week_start": row.week_start.isoformat(),
        "kind": row.kind,
        "metrics": row.metrics,
        "body_text": row.body_text,
        "changes": items,
        "undone_at": changes.get("undone_at"),
        "undo_until": (
            (row.created_at + timedelta(days=UNDO_DAYS)).isoformat() if undoable else None
        ),
        "created_at": row.created_at.isoformat(),
    }


def list_reviews(conn: Connection, user_id: uuid.UUID, limit: int = 12) -> list[dict[str, Any]]:
    return [review_out(r) for r in conn.execute(REVIEWS_PAGE, {"u": user_id, "limit": limit})]


def get_review(conn: Connection, user_id: uuid.UUID, week_start: date) -> dict[str, Any] | None:
    row = conn.execute(REVIEW, {"u": user_id, "w": week_start}).one_or_none()
    return review_out(row) if row else None


def undo_review(
    conn: Connection, user_id: uuid.UUID, week_start: date, now: datetime | None = None
) -> dict[str, Any]:
    """Take back a week's changes (prd/06 §8: undoable within 7 days)."""
    now = now or datetime.now(ZoneInfo("UTC"))
    row = conn.execute(REVIEW, {"u": user_id, "w": week_start}).one_or_none()
    if row is None:
        raise ApiError("NOT_FOUND", details={"week_start": week_start.isoformat()})
    changes = dict(row.changes or {})
    items = changes.get("items", [])
    undoable = any(i["kind"] in ("kcal", "deload_forward") for i in items)
    if changes.get("undone_at") is not None or not undoable:
        raise ApiError("UNDO_NOT_AVAILABLE", details={"reason": "nothing_to_undo"})
    if now > row.created_at + timedelta(days=UNDO_DAYS):
        raise ApiError("UNDO_NOT_AVAILABLE", details={"reason": "expired"})
    for item in items:
        if item["kind"] == "kcal" and item.get("effective_from"):
            conn.execute(
                DELETE_TARGET, {"u": user_id, "day": date.fromisoformat(item["effective_from"])}
            )
        if item["kind"] == "deload_forward" and item.get("previous"):
            prev = item["previous"]
            for e in prev["exercises"]:
                conn.execute(
                    SET_EXERCISE,
                    {
                        "u": user_id,
                        "id": uuid.UUID(e["id"]),
                        "sets": e["sets"],
                        "rir": e["target_rir"],
                    },
                )
            conn.execute(
                SET_DELOAD,
                {"u": user_id, "ids": [uuid.UUID(s) for s in prev["sessions"]], "deload": False},
            )
            conn.execute(BUMP_PLAN, {"u": user_id, "p": uuid.UUID(changes["plan_id"])})
    changes["undone_at"] = now.isoformat()
    conn.execute(SET_CHANGES, {"u": user_id, "w": week_start, "changes": json.dumps(changes)})
    out = get_review(conn, user_id, week_start)
    assert out is not None
    return out


# ---- the template text ----


@cache
def _texts() -> dict[str, Any]:
    with REVIEWS.open(encoding="utf-8") as f:
        loaded: dict[str, Any] = yaml.safe_load(f)
    return loaded


def render_review(
    m: WeekMetrics, applied: list[dict[str, Any]], est: Estimate | None, targets: Targets | None
) -> str:
    t = _texts()
    real = [a for a in applied if a["kind"] != "on_track"]
    quiet = (m.session_adherence or 0) < 0.5 and m.complete_intake_days < 3
    opening = t["opening"]["changed" if real else ("quiet" if quiet else "on_track")]
    lines = [opening]
    if m.sessions_planned:
        lines.append(
            t["lines"]["sessions"].format(
                sessions_done=m.sessions_done, sessions_planned=m.sessions_planned
            )
        )
    lines.append(t["lines"]["intake"].format(complete_intake_days=m.complete_intake_days))
    if m.intake_vs_target is not None:
        lines.append(
            t["lines"]["intake_vs_target"].format(intake_percent=round(m.intake_vs_target * 100))
        )
    if m.trend_change_kg is not None:
        lines.append(t["lines"]["weight"].format(trend_change_signed=f"{m.trend_change_kg:+.1f}"))
    for a in real:
        rule = a["rule"]
        if rule == "adaptive" and targets is not None:
            lines.append(t["changes"]["adaptive"].format(target_kcal=targets.kcal))
        elif rule in t["changes"]:
            lines.append(
                t["changes"][rule].format(
                    kcal=abs(a.get("kcal_delta", 0)),
                    lift=a.get("detail", "").replace("-", " ").capitalize(),
                )
            )
    if est is not None and est.flag == "check_logging":
        lines.append(t["changes"]["check_logging"])
    if any(a["kind"] in ("kcal", "deload_forward") for a in real):
        lines.append(t["undo"])
    return "\n".join(lines)
