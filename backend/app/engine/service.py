"""
app/engine/service.py
=====================

WHY THIS FILE EXISTS
--------------------
The one place the plan engine meets the database (prd/06 §13). It reads everything the pure
core needs into an `EngineInput`, calls the core, and writes the result, all inside the
caller's transaction, so a plan, its sessions, its exercises and its target appear together or
not at all.

HOW IT WORKS
------------
- **`load_input`** builds the `EngineInput` for the user's local date: the account (age, sex,
  height), `coach.profile`, active injuries, the weight the engine plans with (trend or latest,
  §2), a confirmed InBody reading ≤ 90 days old (E7), and the last 4 weeks of training. Gym
  users (and `both`) are treated as having every piece of equipment. Anything missing raises
  `PROFILE_REQUIRED` with the list of what's needed.
- **`generate_plan`** (`POST /v1/plans/generate`): uses one `plan_regen` unit (the user's first
  plan ever is free), computes the targets, builds the starter plan, validates both (E6), and
  saves a **draft** with its sessions and exercises. The targets and the validator's report go
  in `plan.snapshot` (E10). The starter plan takes well under a second, so the job is recorded
  as already finished. **Pro** (M5 S9): the plan id is reserved and a `plan_personalise` job
  is queued (`personalise.py`); the app follows it with `GET /v1/jobs/{id}`. With
  personalisation switched off or no Anthropic key, Pro gets the starter plan at once.
- **`activate_plan`** (§12): a draft, or a plan superseded within the last 7 days (the undo).
  In one transaction: supersede the active plan, activate this one, move a draft's dates
  forward by whole weeks if it would start in the past (an undone plan keeps its dates), drop
  targets dated after today (they belonged to the plan being left), and write this plan's
  `nutrition.target` from today.
- **`expire_drafts`**: drafts older than 7 days are deleted (a daily cron job, as app_worker).
"""

from __future__ import annotations

import json
import math
import uuid
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.body.trend import SEED_DAYS
from app.core.problems import ApiError
from app.core.uuid7 import new_id
from app.db.queries import billing
from app.engine.content import EQUIPMENT, Exercise, Template, load_content
from app.engine.core import ENGINE_VERSION
from app.engine.core.plan_builder import NoTemplate, PlanDraft, build_starter_plan
from app.engine.core.targets import Targets, compute_targets
from app.engine.core.trend import engine_weight
from app.engine.core.types import EngineInput, Injury, SetLog, TrainingHistory
from app.engine.core.validator import Report, validate

FEATURE = "plan_regen"
HISTORY_DAYS = 28
INBODY_MAX_AGE_DAYS = 90
WEIGHT_LOOKBACK_DAYS = SEED_DAYS  # the shared trend seed (app/body/trend.py)
UNDO_DAYS = 7
DRAFT_TTL_DAYS = 7

USER = text("""
    SELECT birth_date, sex, height_cm, timezone, quota_timezone
      FROM identity.app_user WHERE id = :u
    """)
PROFILE = text("""
    SELECT goal, target_weight_kg, target_date, experience, training_days_per_week,
           training_weekdays, session_minutes, training_location, equipment, activity_level,
           safety_restrictions
      FROM coach.profile WHERE user_id = :u
    """)
INJURIES = text("""
    SELECT body_region, severity FROM coach.injury
     WHERE user_id = :u AND (resolved_on IS NULL OR resolved_on > :today)
    """)
WEIGHTS = text("""
    SELECT local_date, weight_kg FROM body.weight_entry
     WHERE user_id = :u AND local_date > :since ORDER BY measured_at
    """)
INBODY = text("""
    SELECT lean_body_mass_kg, percent_body_fat FROM body.inbody_result
     WHERE user_id = :u AND confirmed_at IS NOT NULL AND measured_at >= :since
     ORDER BY measured_at DESC LIMIT 1
    """)
KNOWN = text("""
    SELECT e.slug FROM training.exercise_progress p
      JOIN training.exercise e ON e.id = p.exercise_id
     WHERE p.user_id = :u
    """)
RECENT_SETS = text("""
    SELECT e.slug, w.id AS workout_id, w.started_at, s.set_no, s.reps, s.load_kg, s.rir
      FROM training.workout w
      JOIN training.workout_set s ON s.user_id = w.user_id AND s.workout_id = w.id
      JOIN training.exercise e ON e.id = s.exercise_id
     WHERE w.user_id = :u AND w.local_date > :since AND NOT s.is_warmup
     ORDER BY w.started_at DESC, s.set_no
    """)
TEMPLATES = text("""
    SELECT id, slug, version, body FROM training.program_template
     WHERE status = 'published' ORDER BY slug, version DESC
    """)
EXERCISES = text("""
    SELECT id, slug, name, pattern, primary_muscle, secondary_muscles, equipment, mechanic,
           level, contraindicated_regions, is_bodyweight, progression_next, regression_prev,
           instructions, media_key, source, licence
      FROM training.exercise WHERE is_active
    """)
HAS_ANY_PLAN = text("SELECT EXISTS (SELECT 1 FROM training.plan WHERE user_id = :u)")
LIMIT = text("""
    SELECT period, limit_value FROM billing.plan_limit WHERE tier = :t AND feature = :f
    """)
USAGE = text("""
    SELECT used, bonus FROM billing.usage_counter
     WHERE user_id = :u AND feature = :f AND period_start = :p
    """)

INSERT_PLAN = text("""
    INSERT INTO training.plan (user_id, id, status, kind, template_id, starts_on, ends_on,
                               generated_by, engine_version, rationale, snapshot)
    VALUES (:u, :id, 'draft', :kind, :template_id, :starts_on, :ends_on, :generated_by,
            :engine_version, :rationale, CAST(:snapshot AS jsonb))
    """)
INSERT_SESSION = text("""
    INSERT INTO training.plan_session (user_id, id, plan_id, week_no, day_no, scheduled_on,
                                       title, is_deload)
    VALUES (:u, :id, :plan_id, :week_no, :day_no, :scheduled_on, :title, :is_deload)
    """)
INSERT_EXERCISE = text("""
    INSERT INTO training.plan_exercise (user_id, id, plan_session_id, position, exercise_id, sets,
        rep_min, rep_max, target_rir, rest_seconds, load_kg_suggested, notes)
    VALUES (:u, :id, :session_id, :position, :exercise_id, :sets, :rep_min, :rep_max, :rir,
            :rest, :load, :notes)
    """)
INSERT_JOB = text("""
    INSERT INTO ops.job (id, kind, payload, user_id, status, attempts, finished_at, result)
    VALUES (:id, 'plan_generate', CAST(:payload AS jsonb), :u, 'succeeded', 1, now(),
            CAST(:result AS jsonb))
    """)

PLAN_ROW = text("""
    SELECT p.id, p.status, p.kind, p.starts_on, p.ends_on, p.generated_by, p.engine_version,
           p.rationale, p.snapshot, p.supersedes_id, p.created_at, p.updated_at, p.row_version,
           t.slug AS template_slug, t.version AS template_version, t.body->>'title' AS title
      FROM training.plan p JOIN training.program_template t ON t.id = p.template_id
     WHERE p.user_id = :u AND p.id = :id
    """)
ACTIVE_PLAN_ID = text("""
    SELECT id FROM training.plan WHERE user_id = :u AND status = 'active'
    """)
SESSIONS = text("""
    SELECT id, week_no, day_no, scheduled_on, title, is_deload FROM training.plan_session
     WHERE user_id = :u AND plan_id = :id ORDER BY week_no, scheduled_on, day_no
    """)
PLAN_EXERCISES = text("""
    SELECT pe.id, pe.plan_session_id, pe.position, pe.exercise_id, e.slug, e.name, pe.sets,
           pe.rep_min, pe.rep_max, pe.target_rir, pe.rest_seconds, pe.load_kg_suggested,
           pe.notes
      FROM training.plan_exercise pe
      JOIN training.plan_session s ON s.user_id = pe.user_id AND s.id = pe.plan_session_id
      JOIN training.exercise e ON e.id = pe.exercise_id
     WHERE pe.user_id = :u AND s.plan_id = :id
     ORDER BY pe.plan_session_id, pe.position
    """)
SUPERSEDE_ACTIVE = text("""
    UPDATE training.plan SET status = 'superseded', row_version = row_version + 1
     WHERE user_id = :u AND status = 'active' AND id <> :id
    RETURNING id
    """)
ACTIVATE = text("""
    UPDATE training.plan
       SET status = 'active', row_version = row_version + 1,
           supersedes_id = coalesce(:previous, supersedes_id),
           starts_on = starts_on + CAST(:shift AS integer),
           ends_on = ends_on + CAST(:shift AS integer)
     WHERE user_id = :u AND id = :id
    """)
SHIFT_SESSIONS = text("""
    UPDATE training.plan_session SET scheduled_on = scheduled_on + CAST(:shift AS integer)
     WHERE user_id = :u AND plan_id = :id AND scheduled_on IS NOT NULL
    """)
UPSERT_TARGET = text("""
    INSERT INTO nutrition.target (user_id, effective_from, kcal, protein_g, carbs_g, fat_g,
                                  method, inputs, plan_id)
    VALUES (:u, :day, :kcal, :protein, :carbs, :fat, :method, CAST(:inputs AS jsonb), :plan_id)
    ON CONFLICT (user_id, effective_from) DO UPDATE SET
        kcal = EXCLUDED.kcal, protein_g = EXCLUDED.protein_g, carbs_g = EXCLUDED.carbs_g,
        fat_g = EXCLUDED.fat_g, method = EXCLUDED.method, inputs = EXCLUDED.inputs,
        plan_id = EXCLUDED.plan_id
    """)
DROP_LATER_TARGETS = text("""
    DELETE FROM nutrition.target WHERE user_id = :u AND effective_from > :day
    """)
EXPIRE_DRAFTS = text("""
    DELETE FROM training.plan
     WHERE status = 'draft' AND created_at < now() - make_interval(days => :days)
    RETURNING user_id
    """)


def local_today(tz: str, now: datetime | None = None) -> date:
    return (now or datetime.now(ZoneInfo("UTC"))).astimezone(ZoneInfo(tz)).date()


def _age(birth: date, today: date) -> int:
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


def load_input(conn: Connection, user_id: uuid.UUID, today: date) -> EngineInput:
    user = conn.execute(USER, {"u": user_id}).one()
    profile = conn.execute(PROFILE, {"u": user_id}).one_or_none()
    weigh_ins = [
        (r.local_date, float(r.weight_kg))
        for r in conn.execute(
            WEIGHTS, {"u": user_id, "since": today - timedelta(days=WEIGHT_LOOKBACK_DAYS)}
        )
    ]
    weight = engine_weight(weigh_ins, today)
    if weight is None:  # older than the lookback: the latest entry ever
        latest = conn.execute(
            text("""SELECT weight_kg FROM body.weight_entry WHERE user_id = :u
                     ORDER BY measured_at DESC LIMIT 1"""),
            {"u": user_id},
        ).scalar_one_or_none()
        weight = float(latest) if latest is not None else None

    missing = [
        name
        for name, absent in (
            ("profile", profile is None),
            ("height_cm", user.height_cm is None),
            ("weight", weight is None),
        )
        if absent
    ]
    if missing:
        raise ApiError("PROFILE_REQUIRED", details={"missing": missing})
    assert profile is not None and weight is not None

    inbody = conn.execute(
        INBODY, {"u": user_id, "since": today - timedelta(days=INBODY_MAX_AGE_DAYS)}
    ).one_or_none()
    injuries = tuple(
        Injury(region=r.body_region, severity=r.severity)
        for r in conn.execute(INJURIES, {"u": user_id, "today": today})
    )
    equipment = frozenset(profile.equipment)
    if profile.training_location in ("gym", "both"):
        equipment = frozenset(EQUIPMENT)

    return EngineInput(
        today=today,
        sex=user.sex,
        age_years=_age(user.birth_date, today),
        height_cm=float(user.height_cm),
        weight_kg=weight,
        lean_mass_kg=(
            float(inbody.lean_body_mass_kg)
            if inbody is not None and inbody.lean_body_mass_kg is not None
            else None
        ),
        percent_body_fat=(
            float(inbody.percent_body_fat)
            if inbody is not None and inbody.percent_body_fat is not None
            else None
        ),
        activity_level=profile.activity_level,
        goal=profile.goal,
        target_weight_kg=(
            float(profile.target_weight_kg) if profile.target_weight_kg is not None else None
        ),
        target_date=profile.target_date,
        experience=profile.experience,
        training_days_per_week=profile.training_days_per_week,
        training_weekdays=tuple(profile.training_weekdays) if profile.training_weekdays else None,
        session_minutes=profile.session_minutes,
        location=profile.training_location,
        equipment=equipment,
        injuries=injuries,
        restrictions=frozenset(profile.safety_restrictions),
        history=_history(conn, user_id, today),
    )


def _history(conn: Connection, user_id: uuid.UUID, today: date) -> TrainingHistory:
    known = frozenset(conn.execute(KNOWN, {"u": user_id}).scalars())
    by_exercise: dict[str, dict[uuid.UUID, list[SetLog]]] = {}
    for r in conn.execute(RECENT_SETS, {"u": user_id, "since": today - timedelta(HISTORY_DAYS)}):
        workouts = by_exercise.setdefault(r.slug, {})
        workouts.setdefault(r.workout_id, []).append(
            SetLog(
                reps=r.reps,
                load_kg=float(r.load_kg) if r.load_kg is not None else None,
                rir=r.rir,
            )
        )
    sessions = {slug: tuple(tuple(s) for s in w.values()) for slug, w in by_exercise.items()}
    return TrainingHistory(known_exercise_slugs=known | frozenset(sessions), sessions=sessions)


def load_catalogue(conn: Connection) -> tuple[dict[str, Exercise], dict[str, uuid.UUID]]:
    catalogue: dict[str, Exercise] = {}
    ids: dict[str, uuid.UUID] = {}
    for r in conn.execute(EXERCISES):
        catalogue[r.slug] = Exercise.model_validate(
            {
                "slug": r.slug,
                "name": r.name,
                "pattern": r.pattern,
                "primary_muscle": r.primary_muscle,
                "secondary_muscles": list(r.secondary_muscles),
                "equipment": list(r.equipment),
                "mechanic": r.mechanic,
                "level": r.level,
                "contraindicated_regions": list(r.contraindicated_regions),
                "is_bodyweight": r.is_bodyweight,
                "progression_next": r.progression_next,
                "regression_prev": r.regression_prev,
                "instructions": r.instructions.split("\n"),
                "media_key": r.media_key,
                "source": r.source,
                "licence": r.licence,
            }
        )
        ids[r.slug] = r.id
    return catalogue, ids


def load_templates(conn: Connection) -> tuple[list[Template], dict[tuple[str, int], uuid.UUID]]:
    """The latest published version of each template, in catalogue order (slug)."""
    templates: list[Template] = []
    ids: dict[tuple[str, int], uuid.UUID] = {}
    seen: set[str] = set()
    for r in conn.execute(TEMPLATES):
        if r.slug in seen:
            continue
        seen.add(r.slug)
        body = {k: v for k, v in r.body.items() if k != "dev_unreviewed"}
        templates.append(Template.model_validate(body))
        ids[(r.slug, r.version)] = r.id
    return templates, ids


def _fallbacks(catalogue: dict[str, Exercise]) -> dict[str, str]:
    """The bodyweight defaults ship with the content files; only active exercises count."""
    return {p: s for p, s in load_content().fallbacks.items() if s in catalogue}


def _use_quota(conn: Connection, user_id: uuid.UUID, tier: str, now: datetime) -> None:
    if not conn.execute(HAS_ANY_PLAN, {"u": user_id}).scalar_one():
        return  # the first plan ever is part of getting started, not a regeneration
    limit_row = conn.execute(LIMIT, {"t": tier, "f": FEATURE}).one_or_none()
    if limit_row is None:
        return
    quota_tz = conn.execute(USER, {"u": user_id}).one().quota_timezone
    today = local_today(quota_tz, now)
    if limit_row.period == "month":
        period = today.replace(day=1)
        nxt = (period + timedelta(days=32)).replace(day=1)
    else:
        period, nxt = today, today + timedelta(days=1)
    if billing.use_unit(conn, user_id, FEATURE, period, limit_row.limit_value) is None:
        usage = conn.execute(USAGE, {"u": user_id, "f": FEATURE, "p": period}).one_or_none()
        resets = datetime.combine(nxt, datetime.min.time(), ZoneInfo(quota_tz))
        raise ApiError(
            "QUOTA_EXHAUSTED",
            details={
                "feature": FEATURE,
                "reason": "daily_limit",
                "used": usage.used if usage else limit_row.limit_value,
                "limit": limit_row.limit_value,
                "bonus": usage.bonus if usage else 0,
                "resets_at": resets.astimezone(ZoneInfo("UTC")).isoformat(),
                "options": ["upgrade"] if tier == "free" else [],
            },
        )


def _violations(report: Report) -> list[dict[str, str]]:
    return [
        {"rule": v.rule, "severity": v.severity, "message": v.message, "path": v.path}
        for v in report.violations
    ]


def _targets_snapshot(t: Targets) -> dict[str, Any]:
    return {
        "kcal": t.kcal,
        "protein_g": t.protein_g,
        "carbs_g": t.carbs_g,
        "fat_g": t.fat_g,
        "fibre_g": t.fibre_g,
        "method": t.method,
        "goal_used": t.goal_used,
        "realistic_target_date": (
            t.realistic_target_date.isoformat() if t.realistic_target_date else None
        ),
        "notes": list(t.notes),
        "inputs": t.inputs,
    }


def generate_plan(
    conn: Connection,
    user_id: uuid.UUID,
    tier: str,
    reason: str,
    now: datetime | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Build, validate and save a draft plan. Returns (job_id, plan_id)."""
    now = now or datetime.now(ZoneInfo("UTC"))
    tz = conn.execute(USER, {"u": user_id}).one().timezone
    inp = load_input(conn, user_id, local_today(tz, now))
    _use_quota(conn, user_id, tier, now)
    if tier == "pro" and "pregnancy_mode" not in inp.restrictions:
        from app.engine import personalise  # it builds on this module

        if personalise.enabled():
            return personalise.queue(conn, user_id, reason)

    catalogue, exercise_ids = load_catalogue(conn)
    templates, template_ids = load_templates(conn)
    try:
        plan = build_starter_plan(
            inp, templates, catalogue, _fallbacks(catalogue), user_key=str(user_id)
        )
    except NoTemplate:
        raise ApiError(
            "PLAN_VALIDATION_FAILED",
            details={
                "violations": [
                    {
                        "rule": "template",
                        "severity": "hard",
                        "message": ("No training template fits your goal and where you train yet."),
                        "path": "template",
                    }
                ]
            },
        ) from None
    template = next(t for t in templates if t.slug == plan.template_slug)
    targets = compute_targets(inp)
    report = validate(inp, plan=plan, template=template, catalogue=catalogue, targets=targets)
    if not report.ok:
        raise ApiError("PLAN_VALIDATION_FAILED", details={"violations": _violations(report)})

    plan_id = save_draft(
        conn,
        user_id,
        plan,
        template_ids[(template.slug, template.version)],
        exercise_ids,
        {"reason": reason, "targets": _targets_snapshot(targets), "report": report},
    )
    job_id = new_id()
    conn.execute(
        INSERT_JOB,
        {
            "id": job_id,
            "u": user_id,
            "payload": json.dumps({"reason": reason, "plan_id": str(plan_id)}),
            "result": json.dumps({"plan_id": str(plan_id)}),
        },
    )
    return job_id, plan_id


def save_draft(
    conn: Connection,
    user_id: uuid.UUID,
    plan: PlanDraft,
    template_id: uuid.UUID,
    exercise_ids: dict[str, uuid.UUID],
    extra: dict[str, Any],
    *,
    plan_id: uuid.UUID | None = None,
    kind: str = "starter",
    generated_by: str = "engine",
    rationale: str | None = None,
) -> uuid.UUID:
    """Save a built plan as a draft with its sessions; `extra` holds the reason, the target
    snapshot, the validator report and anything else the snapshot records (E10). The snapshot
    also maps each plan exercise to its template slot (`slot_keys`), which the swap needs."""
    report: Report = extra.pop("report")
    plan_id = plan_id or new_id()
    sessions, exercises = _session_rows(user_id, plan_id, plan, exercise_ids)
    snapshot = {
        **extra,
        "template": {"slug": plan.template_slug, "version": plan.template_version},
        "weekdays": list(plan.weekdays),
        "warnings": [{"code": w.code, "path": w.path, "detail": w.detail} for w in plan.warnings],
        "validator": {"ok": report.ok, "violations": _violations(report)},
        "slot_keys": {str(e["id"]): e.pop("slot_key") for e in exercises},
    }
    conn.execute(
        INSERT_PLAN,
        {
            "u": user_id,
            "id": plan_id,
            "kind": kind,
            "template_id": template_id,
            "starts_on": plan.starts_on,
            "ends_on": plan.ends_on,
            "generated_by": generated_by,
            "engine_version": ENGINE_VERSION,
            "rationale": rationale,
            "snapshot": json.dumps(snapshot, default=str),
        },
    )
    conn.execute(INSERT_SESSION, sessions)
    if exercises:
        conn.execute(INSERT_EXERCISE, exercises)
    return plan_id


def _session_rows(
    user_id: uuid.UUID,
    plan_id: uuid.UUID,
    plan: PlanDraft,
    exercise_ids: dict[str, uuid.UUID],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    sessions: list[dict[str, Any]] = []
    exercises: list[dict[str, Any]] = []
    for s in plan.sessions:
        session_id = new_id()
        sessions.append(
            {
                "u": user_id,
                "id": session_id,
                "plan_id": plan_id,
                "week_no": s.week_no,
                "day_no": s.day_no,
                "scheduled_on": s.scheduled_on,
                "title": s.title,
                "is_deload": s.is_deload,
            }
        )
        for e in s.exercises:
            exercises.append(
                {
                    "u": user_id,
                    "id": new_id(),
                    "session_id": session_id,
                    "position": e.position,
                    "exercise_id": exercise_ids[e.slug],
                    "sets": e.sets,
                    "rep_min": e.rep_min,
                    "rep_max": e.rep_max,
                    "rir": e.target_rir,
                    "rest": e.rest_seconds,
                    "load": e.load_kg_suggested,
                    "notes": "\n".join(e.notes) or None,
                    "slot_key": e.slot_key,
                }
            )
    return sessions, exercises


def active_plan_id(conn: Connection, user_id: uuid.UUID) -> uuid.UUID | None:
    value = conn.execute(ACTIVE_PLAN_ID, {"u": user_id}).scalar_one_or_none()
    return value if value is None else uuid.UUID(str(value))


def plan_out(conn: Connection, user_id: uuid.UUID, plan_id: uuid.UUID) -> dict[str, Any] | None:
    row = conn.execute(PLAN_ROW, {"u": user_id, "id": plan_id}).one_or_none()
    if row is None:
        return None
    exercises: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for e in conn.execute(PLAN_EXERCISES, {"u": user_id, "id": plan_id}):
        exercises.setdefault(e.plan_session_id, []).append(
            {
                "id": e.id,
                "position": e.position,
                "exercise_id": e.exercise_id,
                "slug": e.slug,
                "name": e.name,
                "sets": e.sets,
                "rep_min": e.rep_min,
                "rep_max": e.rep_max,
                "target_rir": e.target_rir,
                "rest_seconds": e.rest_seconds,
                "load_kg_suggested": (
                    float(e.load_kg_suggested) if e.load_kg_suggested is not None else None
                ),
                "notes": e.notes.split("\n") if e.notes else [],
            }
        )
    snapshot = row.snapshot
    return {
        "id": row.id,
        "status": row.status,
        "kind": row.kind,
        "template": {
            "slug": row.template_slug,
            "version": row.template_version,
            "title": row.title,
        },
        "starts_on": row.starts_on.isoformat(),
        "ends_on": row.ends_on.isoformat(),
        "generated_by": row.generated_by,
        "engine_version": row.engine_version,
        "rationale": row.rationale,
        "targets": {k: v for k, v in snapshot["targets"].items() if k != "inputs"},
        "warnings": snapshot.get("warnings", []),
        "supersedes_id": row.supersedes_id,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "row_version": row.row_version,
        "sessions": [
            {
                "id": s.id,
                "week_no": s.week_no,
                "day_no": s.day_no,
                "scheduled_on": s.scheduled_on.isoformat() if s.scheduled_on else None,
                "title": s.title,
                "is_deload": s.is_deload,
                "exercises": exercises.get(s.id, []),
            }
            for s in conn.execute(SESSIONS, {"u": user_id, "id": plan_id})
        ],
    }


def activate_plan(
    conn: Connection, user_id: uuid.UUID, plan_id: uuid.UUID, now: datetime | None = None
) -> None:
    now = now or datetime.now(ZoneInfo("UTC"))
    row = conn.execute(PLAN_ROW, {"u": user_id, "id": plan_id}).one_or_none()
    if row is None:
        raise ApiError("NOT_FOUND", details={"plan_id": str(plan_id)})
    undo = row.status == "superseded" and row.updated_at >= now - timedelta(days=UNDO_DAYS)
    if row.status != "draft" and not undo:
        raise ApiError("PLAN_NOT_ACTIVATABLE", details={"status": row.status})

    tz = conn.execute(USER, {"u": user_id}).one().timezone
    today = local_today(tz, now)
    previous = conn.execute(SUPERSEDE_ACTIVE, {"u": user_id, "id": plan_id}).scalar_one_or_none()
    shift = 0  # days, in whole weeks; an undo goes back to the plan exactly as it was
    if row.status == "draft" and row.starts_on < today:
        shift = 7 * math.ceil((today - row.starts_on).days / 7)
    params = {"u": user_id, "id": plan_id, "shift": shift}
    conn.execute(ACTIVATE, {**params, "previous": previous})
    if shift:
        conn.execute(SHIFT_SESSIONS, params)

    # Targets dated after today (a weekly change from Monday) belonged to the plan being left.
    conn.execute(DROP_LATER_TARGETS, {"u": user_id, "day": today})
    t = row.snapshot["targets"]
    conn.execute(
        UPSERT_TARGET,
        {
            "u": user_id,
            "day": today,
            "kcal": t["kcal"],
            "protein": t["protein_g"],
            "carbs": t["carbs_g"],
            "fat": t["fat_g"],
            "method": t["method"],
            "inputs": json.dumps(t["inputs"], default=str),
            "plan_id": plan_id,
        },
    )


def expire_drafts(conn: Connection) -> dict[str, Any]:
    """Delete drafts older than 7 days (§12). Runs as app_worker, across users."""
    deleted = conn.execute(EXPIRE_DRAFTS, {"days": DRAFT_TTL_DAYS}).all()
    return {"deleted": len(deleted)}
