"""
app/coach/onboarding.py
=======================

WHY THIS FILE EXISTS
--------------------
After sign-up the person talks to the coach instead of filling in a form (M6 decision 4,
prd/05 §9). The conversation has its own prompt and a single tool, `update_profile_draft`;
each call fills part of a profile draft that the app shows live and the person confirms. Then
`POST /onboarding/complete` writes everything at once. This file owns the tool, the draft and
that final write. The chat loop itself is the coach's (`service.py`, channel `ONBOARDING`).

HOW IT WORKS
------------
- **Epoch 0.** The conversation lives in epoch 0 of `coach.api_turn` (§9). It's never
  continued afterwards, so its prompt and tool can differ from the coach's; the coach's first
  message opens epoch 1 with the usual snapshot.
- **The draft is the transcript.** There's no draft table: the draft is every valid
  `update_profile_draft` input in epoch 0, merged in order (a later value wins; the injury and
  food lists are sent whole). So it survives a restart and can't drift from what the model saw.
- **Limits:** at most 30 user messages in the conversation (`MAX_USER_MESSAGES`), and the
  `onboarding_message` allowance (60 a month), separate from `coach_message` (`02 §5.4`).
- **Completion** needs both screenings (`409 CONFIRMATION_REQUIRED`, `confirm_field:
  "screenings"`). In one transaction it writes the profile (with the screenings' restrictions
  and any from a safety event during the chat, since there was no profile to restrict then),
  the injuries, the foods to avoid, the first weight and the first calorie target, and asks the
  engine for the first plan: a `starter` draft for free users, the personalise job for Pro
  (`engine/service.generate_plan`). A plan that can't be built doesn't undo the rest: the
  person is set up and `plan_problem` says why there's no plan yet.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Connection, text

from app.coach.safety.actions import RESTRICTIONS
from app.coach.screening import INSTRUMENTS, restrictions_from_screenings, screened
from app.coach.tools.base import ToolOutcome, ToolUser
from app.core.problems import ApiError
from app.db.session import Database
from app.engine.core.targets import compute_targets

PROMPT_NAME = "onboarding_system_v1"
PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_NAME}.md").read_text(encoding="utf-8")
TOOL = "update_profile_draft"
MAX_USER_MESSAGES = 30
REQUIRED = (
    "goal",
    "experience",
    "training_days_per_week",
    "session_minutes",
    "training_location",
    "activity_level",
    "current_weight_kg",
)
Goal = Literal["lose_fat", "build_muscle", "recomp", "get_fit", "maintain"]
Region = Literal[
    "neck",
    "shoulder",
    "elbow",
    "wrist",
    "upper_back",
    "lower_back",
    "hip",
    "knee",
    "ankle",
    "other",
]
Equipment = Literal[
    "bands",
    "dumbbells",
    "kettlebell",
    "bench",
    "pull_up_bar",
    "barbell",
    "rack",
    "machines",
    "cables",
    "bike",
    "rower",
]


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    kind = schema["type"]
    return {**schema, "type": [kind, "null"]}


def _enum(*values: str) -> dict[str, Any]:
    return {"type": ["string", "null"], "enum": [*values, None]}


INJURY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["body_region", "side", "severity", "note"],
    "properties": {
        "body_region": {"type": "string", "enum": list(Region.__args__)},  # type: ignore[attr-defined]
        "side": _enum("left", "right", "both"),
        "severity": {"type": "string", "enum": ["mild", "moderate", "severe"]},
        "note": {"type": ["string", "null"], "maxLength": 200},
    },
}
EXCLUSION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind", "item"],
    "properties": {
        "kind": {"type": "string", "enum": ["allergy", "intolerance", "religious", "dislike"]},
        "item": {"type": "string", "maxLength": 80},
    },
}
PROPERTIES: dict[str, Any] = {
    "goal": _enum(*Goal.__args__),  # type: ignore[attr-defined]
    "target_weight_kg": _nullable({"type": "number", "minimum": 30, "maximum": 300}),
    "target_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
    "experience": _enum("none", "beginner", "intermediate", "advanced"),
    "training_days_per_week": _nullable({"type": "integer", "minimum": 1, "maximum": 7}),
    "session_minutes": _nullable({"type": "integer", "minimum": 15, "maximum": 180}),
    "training_location": _enum("gym", "home", "both"),
    "equipment": {
        "type": ["array", "null"],
        "items": {"type": "string", "enum": list(Equipment.__args__)},  # type: ignore[attr-defined]
    },
    "activity_level": _enum("sedentary", "light", "moderate", "active", "very_active"),
    "diet_pattern": _enum(
        "omnivore", "vegetarian", "vegan", "pescatarian", "halal", "kosher", "other"
    ),
    "coaching_style": _enum("gentle", "balanced", "direct"),
    "current_weight_kg": _nullable({"type": "number", "minimum": 25, "maximum": 350}),
    "injuries": {"type": ["array", "null"], "items": INJURY_SCHEMA},
    "food_exclusions": {"type": ["array", "null"], "items": EXCLUSION_SCHEMA},
}
DEFINITION: dict[str, Any] = {
    "name": TOOL,
    "description": (
        "Save what the person has told you about themselves to their profile draft, which "
        "they see and confirm in the app. Send only what you learned; use null for anything "
        "else. Send the whole injuries and food_exclusions lists each time. Returns the "
        "fields still missing."
    ),
    "strict": True,
    "eager_input_streaming": True,
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "required": sorted(PROPERTIES),
        "properties": PROPERTIES,
    },
}


class InjuryDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body_region: Region
    side: Literal["left", "right", "both"] | None = None
    severity: Literal["mild", "moderate", "severe"]
    note: str | None = Field(default=None, max_length=200)


class ExclusionDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["allergy", "intolerance", "religious", "dislike"]
    item: str = Field(min_length=1, max_length=80)


class DraftIn(BaseModel):
    """One `update_profile_draft` call. Every field is optional (null: not learned yet)."""

    model_config = ConfigDict(extra="forbid")
    goal: Goal | None = None
    target_weight_kg: float | None = Field(default=None, ge=30, le=300)
    target_date: date | None = None
    experience: Literal["none", "beginner", "intermediate", "advanced"] | None = None
    training_days_per_week: int | None = Field(default=None, ge=1, le=7)
    session_minutes: int | None = Field(default=None, ge=15, le=180)
    training_location: Literal["gym", "home", "both"] | None = None
    equipment: list[Equipment] | None = None
    activity_level: Literal["sedentary", "light", "moderate", "active", "very_active"] | None = None
    diet_pattern: (
        Literal["omnivore", "vegetarian", "vegan", "pescatarian", "halal", "kosher", "other"] | None
    ) = None
    coaching_style: Literal["gentle", "balanced", "direct"] | None = None
    current_weight_kg: float | None = Field(default=None, ge=25, le=350)
    injuries: list[InjuryDraft] | None = None
    food_exclusions: list[ExclusionDraft] | None = None


def patch_of(raw: Any) -> dict[str, Any]:
    """The fields a call set, as JSON values. Raises ValidationError for a bad input."""
    if not isinstance(raw, dict):
        raise ValueError("input is not an object")
    parsed = DraftIn.model_validate(raw)
    return {k: v for k, v in parsed.model_dump(mode="json").items() if v is not None}


def merge(draft: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    return {**draft, **patch}


def missing(draft: dict[str, Any]) -> list[str]:
    return [f for f in REQUIRED if draft.get(f) is None]


def event(draft: dict[str, Any]) -> dict[str, Any]:
    """The `profile_draft` SSE payload (`02 §5.4`)."""
    return {"profile": draft, "missing": missing(draft)}


def tool_result(draft: dict[str, Any]) -> str:
    return json.dumps({"saved": True, "missing": missing(draft)}, separators=(",", ":"))


class OnboardingToolbox:
    """The onboarding chat's one tool. It validates; the service merges and streams."""

    def definitions(self) -> list[dict[str, Any]]:
        return [DEFINITION]

    def status(self, name: str) -> str:
        return "Updating your profile…"

    def run(
        self, db: Database, user: ToolUser, name: str, raw_input: Any, now: datetime
    ) -> ToolOutcome:
        if name != TOOL:
            return ToolOutcome('{"error":"unknown_tool"}', is_error=True)
        try:
            patch = patch_of(raw_input)
        except (ValidationError, ValueError) as exc:
            problems = exc.errors() if isinstance(exc, ValidationError) else [{"msg": str(exc)}]
            reason = "; ".join(
                f"{'.'.join(map(str, p.get('loc', ())))}: {p['msg']}" for p in problems[:5]
            )
            return ToolOutcome(
                json.dumps({"error": "invalid_input", "message": reason}), is_error=True
            )
        return ToolOutcome("", draft=patch)


# ---- reading the conversation ----

ASSISTANT_TURNS = text("""
    SELECT content FROM coach.api_turn
     WHERE user_id = :u AND epoch_no = 0 AND role = 'assistant' ORDER BY seq
    """)
# A user turn whose first block is text is a message; tool results start with tool_result.
USER_MESSAGES = text("""
    SELECT count(*) FROM coach.api_turn
     WHERE user_id = :u AND epoch_no = 0 AND role = 'user'
       AND content LIKE '{"content":[{"type":"text",%'
    """)
STATE = text("""
    SELECT s.epoch_no, p.onboarding_completed_at
      FROM identity.app_user u
      LEFT JOIN coach.context_state s ON s.user_id = u.id
      LEFT JOIN coach.profile p ON p.user_id = u.id
     WHERE u.id = :u
    """)


def load_draft(conn: Connection, user_id: uuid.UUID) -> dict[str, Any]:
    draft: dict[str, Any] = {}
    for (content,) in conn.execute(ASSISTANT_TURNS, {"u": user_id}):
        for block in json.loads(content).get("content", []):
            if block.get("type") == "tool_use" and block.get("name") == TOOL:
                try:
                    draft = merge(draft, patch_of(block.get("input")))
                except (ValidationError, ValueError):
                    continue  # it was answered with is_error; the model sent it again
    return draft


def user_messages(conn: Connection, user_id: uuid.UUID) -> int:
    return int(conn.execute(USER_MESSAGES, {"u": user_id}).scalar_one())


def is_complete(conn: Connection, user_id: uuid.UUID) -> bool:
    row = conn.execute(STATE, {"u": user_id}).one()
    return row.onboarding_completed_at is not None


def check_can_send(conn: Connection, user_id: uuid.UUID) -> None:
    """The chat continues only epoch 0: not after completion, nor once the coach's own chat
    has started (epoch 1 or later; that person finishes with the form)."""
    row = conn.execute(STATE, {"u": user_id}).one()
    if row.onboarding_completed_at is not None or (row.epoch_no or 0) > 0:
        raise ApiError("ONBOARDING_COMPLETE")
    used = user_messages(conn, user_id)
    if used >= MAX_USER_MESSAGES:
        raise ApiError(
            "QUOTA_EXHAUSTED",
            details={
                "feature": "onboarding_message",
                "reason": "onboarding_limit",
                "used": used,
                "limit": MAX_USER_MESSAGES,
                "bonus": 0,
                "resets_at": None,
                "options": ["skip_to_form"],
            },
        )


def status(conn: Connection, user_id: uuid.UUID) -> dict[str, Any]:
    """`GET /onboarding`: where the person is, so the app can resume or pre-fill the form."""
    draft = load_draft(conn, user_id)
    return {
        "completed": is_complete(conn, user_id),
        "draft": draft,
        "missing": missing(draft),
        "user_messages": user_messages(conn, user_id),
        "max_user_messages": MAX_USER_MESSAGES,
        "screenings_done": sorted(screened(conn, user_id)),
    }


# ---- completion ----

UPSERT_PROFILE = text("""
    INSERT INTO coach.profile (user_id, goal, target_weight_kg, target_date, experience,
        training_days_per_week, training_weekdays, session_minutes, training_location, equipment,
        activity_level, diet_pattern, coaching_style, safety_restrictions,
        onboarding_completed_at)
    VALUES (:u, :goal, :target_weight_kg, :target_date, :experience, :training_days_per_week,
        CAST(:training_weekdays AS smallint[]), :session_minutes, :training_location, :equipment,
        :activity_level, :diet_pattern, :coaching_style, CAST(:restrictions AS text[]), :now)
    ON CONFLICT (user_id) DO UPDATE SET goal = EXCLUDED.goal,
        target_weight_kg = EXCLUDED.target_weight_kg, target_date = EXCLUDED.target_date,
        experience = EXCLUDED.experience,
        training_days_per_week = EXCLUDED.training_days_per_week,
        training_weekdays = EXCLUDED.training_weekdays,
        session_minutes = EXCLUDED.session_minutes,
        training_location = EXCLUDED.training_location, equipment = EXCLUDED.equipment,
        activity_level = EXCLUDED.activity_level, diet_pattern = EXCLUDED.diet_pattern,
        coaching_style = EXCLUDED.coaching_style,
        safety_restrictions = ARRAY(SELECT DISTINCT unnest(
            coach.profile.safety_restrictions || EXCLUDED.safety_restrictions) ORDER BY 1),
        onboarding_completed_at = EXCLUDED.onboarding_completed_at,
        row_version = coach.profile.row_version + 1
     WHERE coach.profile.onboarding_completed_at IS NULL
    RETURNING user_id
    """)
INSERT_INJURY = text("""
    INSERT INTO coach.injury (user_id, id, body_region, side, severity, note, started_on, source)
    VALUES (:u, :id, :body_region, :side, :severity, :note, :started_on, 'onboarding')
    ON CONFLICT (user_id, id) DO NOTHING
    """)
INSERT_EXCLUSION = text("""
    INSERT INTO coach.food_exclusion (user_id, id, kind, item) VALUES (:u, :id, :kind, :item)
    ON CONFLICT DO NOTHING
    """)
INSERT_WEIGHT = text("""
    INSERT INTO body.weight_entry (user_id, id, measured_at, local_date, weight_kg, source)
    VALUES (:u, :id, :measured_at, :local_date, :weight_kg, 'manual')
    ON CONFLICT (user_id, id) DO NOTHING
    """)
SAFETY_CATEGORIES = text("SELECT DISTINCT category FROM coach.safety_event WHERE user_id = :u")


def required_restrictions(conn: Connection, user_id: uuid.UUID, app_env: str) -> list[str]:
    """The screenings' restrictions, plus any a safety event in the chat set (§8.1)."""
    out = restrictions_from_screenings(conn, user_id, app_env)
    for (category,) in conn.execute(SAFETY_CATEGORIES, {"u": user_id}):
        out.update(RESTRICTIONS.get(category, ()))
    return sorted(out)


def check_screenings(conn: Connection, user_id: uuid.UUID) -> None:
    missing_ = [i for i in INSTRUMENTS if i not in screened(conn, user_id)]
    if missing_:
        raise ApiError(
            "CONFIRMATION_REQUIRED",
            details={"confirm_field": "screenings", "missing": missing_},
        )


def complete(
    conn: Connection,
    user_id: uuid.UUID,
    tier: str,
    *,
    profile: dict[str, Any],
    injuries: list[dict[str, Any]],
    food_exclusions: list[dict[str, Any]],
    weight: dict[str, Any],
    now: datetime,
    app_env: str,
) -> dict[str, Any]:
    """`POST /onboarding/complete`, in the caller's transaction (one transaction, `02 §5.4`)."""
    from app.engine import service as engine  # the engine builds on coach content; import late

    if is_complete(conn, user_id):
        raise ApiError("ONBOARDING_COMPLETE")
    check_screenings(conn, user_id)
    restrictions = required_restrictions(conn, user_id, app_env)
    row = conn.execute(
        UPSERT_PROFILE, {"u": user_id, **profile, "restrictions": restrictions, "now": now}
    ).one_or_none()
    if row is None:
        raise ApiError("ONBOARDING_COMPLETE")  # completed by a parallel request
    for injury in injuries:
        conn.execute(INSERT_INJURY, {"u": user_id, **injury})
    for exclusion in food_exclusions:
        conn.execute(INSERT_EXCLUSION, {"u": user_id, **exclusion})
    local_date = weight["measured_at"].astimezone(ZoneInfo(weight["timezone"])).date()
    conn.execute(
        INSERT_WEIGHT,
        {
            "u": user_id,
            "id": weight["id"],
            "measured_at": weight["measured_at"],
            "local_date": local_date,
            "weight_kg": weight["weight_kg"],
        },
    )

    tz = conn.execute(
        text("SELECT timezone FROM identity.app_user WHERE id = :u"), {"u": user_id}
    ).scalar_one()
    today = engine.local_today(tz, now)
    targets = compute_targets(engine.load_input(conn, user_id, today))
    conn.execute(
        engine.UPSERT_TARGET,
        {
            "u": user_id,
            "day": today,
            "kcal": targets.kcal,
            "protein": targets.protein_g,
            "carbs": targets.carbs_g,
            "fat": targets.fat_g,
            "method": targets.method,
            "inputs": json.dumps(targets.inputs, default=str),
            "plan_id": None,
        },
    )

    plan_job_id = plan_id = None
    plan_problem = None
    savepoint = conn.begin_nested()
    try:
        plan_job_id, plan_id = engine.generate_plan(conn, user_id, tier, "onboarding", now)
        savepoint.commit()
    except ApiError as exc:  # no template fits yet: the person is still set up
        savepoint.rollback()
        plan_problem = {"code": exc.code, "details": exc.details}
    return {
        "plan_job_id": plan_job_id,
        "plan_id": plan_id,
        "plan_problem": plan_problem,
        "restrictions": restrictions,
        "targets": {
            "kcal": targets.kcal,
            "protein_g": targets.protein_g,
            "carbs_g": targets.carbs_g,
            "fat_g": targets.fat_g,
        },
    }
