"""
app/coach/tools/definitions.py
==============================

The coach's 15 tools (prd/05 §6): what the model sees, and the Pydantic models the server
checks every call against.

- Every tool is a client tool with `strict: true`, `additionalProperties: false`, and
  `eager_input_streaming: true` (chat streams). In strict mode every property is listed in
  `required`; an optional one is nullable.
- Because eager streaming means the API no longer validates the input, `INPUTS[name]` (a
  Pydantic model) does it on the server; a bad input becomes an `is_error` tool result with
  a short reason, so the model can correct itself.
- The list and its order are part of the cached static prefix and of `prompt_version` (C4,
  §4.6): one tool set for every user and plan. A free user sees the Pro tools too; they return
  `pro_required`, so the coach can explain once what Pro would do (§6).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.engine.content import BASE_PATTERNS, EQUIPMENT, MUSCLES

REGIONS = ["neck", "shoulder", "elbow", "wrist", "upper_back", "lower_back", "hip", "knee",
           "ankle", "other"]  # fmt: skip
PATTERNS = list(BASE_PATTERNS) + [f"isolation:{m}" for m in MUSCLES]
PRO_TOOLS = frozenset({"propose_plan_change", "propose_target_change", "schedule_checkin"})


def _obj(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(properties),
        "properties": properties,
    }


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    kind = schema["type"]
    return {**schema, "type": [kind, "null"]} if isinstance(kind, str) else schema


def _tool(name: str, description: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "strict": True,
        "eager_input_streaming": True,
        "input_schema": _obj(properties),
    }


STR = {"type": "string"}

DEFINITIONS: list[dict[str, Any]] = [
    _tool(
        "get_today",
        "Today's intake against the user's targets, the meals logged today, today's planned "
        "session and whether it's done, and the coach messages left today. Use it before "
        "answering anything about what the user can still eat today.",
        {},
    ),
    _tool(
        "get_trends",
        "The user's trends over the last 7, 30 or 90 days: the weight trend, average intake, "
        "days logged, sessions done against planned, and the macro gaps (how far each macro's "
        "share of calories is from the target's).",
        {"range_days": {"type": "integer", "enum": [7, 30, 90]}},
    ),
    _tool(
        "get_plan",
        "The user's active training plan: one week ('current', 'next', or a week number), with "
        "each session's exercises, sets, reps, effort (RIR) and suggested loads if asked.",
        {
            "week": {"type": "string", "description": "'current', 'next', or a week number"},
            "include_exercises": {"type": "boolean"},
        },
    ),
    _tool(
        "get_exercise_history",
        "The user's recent working sets of one exercise (by its slug from get_plan) and their "
        "best estimated one-rep max.",
        {
            "exercise_slug": STR,
            "limit": _nullable({"type": "integer", "minimum": 1, "maximum": 10}),
        },
    ),
    _tool(
        "find_exercises",
        "Exercises the rules engine allows for this user (equipment, level, injuries), by "
        "movement pattern or by muscle. Use it before proposing a swap.",
        {
            "pattern": _nullable({"type": "string", "enum": PATTERNS}),
            "muscle": _nullable({"type": "string", "enum": list(MUSCLES)}),
            "equipment": _nullable(
                {"type": "array", "items": {"type": "string", "enum": list(EQUIPMENT)}}
            ),
            "avoid_regions": _nullable(
                {"type": "array", "items": {"type": "string", "enum": REGIONS}}
            ),
            "limit": _nullable({"type": "integer", "minimum": 1, "maximum": 8}),
        },
    ),
    _tool(
        "lookup_food",
        "Nutrition from the app's own food database (never from memory), per 100 g and, with "
        "quantity_g, for that amount.",
        {"query": STR, "quantity_g": _nullable({"type": "number", "minimum": 1, "maximum": 5000})},
    ),
    _tool(
        "propose_plan_change",
        "Propose a change to the user's active plan. The rules engine validates it against "
        "injuries, equipment, volume limits and safety restrictions, and returns either a "
        "proposal for the user to accept in the app or a list of violations. You cannot apply "
        "changes yourself. swap_exercise needs plan_exercise_id (replacement_exercise_slug, or "
        "null to let the engine choose); adjust_sets needs plan_exercise_id and sets_delta; "
        "move_session needs from_day and to_day (1 = Monday); deload_week needs nothing else. "
        "Pro only.",
        {
            "change_type": {
                "type": "string",
                "enum": ["swap_exercise", "adjust_sets", "move_session", "deload_week"],
            },
            "details": _obj(
                {
                    "plan_exercise_id": {"type": ["string", "null"]},
                    "replacement_exercise_slug": {"type": ["string", "null"]},
                    "sets_delta": {"type": ["integer", "null"], "minimum": -3, "maximum": 3},
                    "from_day": {"type": ["integer", "null"], "minimum": 1, "maximum": 7},
                    "to_day": {"type": ["integer", "null"], "minimum": 1, "maximum": 7},
                }
            ),
            "reason": {"type": "string", "maxLength": 300},
        },
    ),
    _tool(
        "propose_target_change",
        "Propose moving the user's daily calories up or down. The engine works out the amount "
        "within its safety limits and the macros; the user accepts it in the app. Pro only.",
        {
            "direction": {"type": "string", "enum": ["up", "down"]},
            "reason": {"type": "string", "maxLength": 300},
        },
    ),
    _tool(
        "log_weight",
        "Record a body weight the user just told you, in the unit they used. The app shows it "
        "with an Undo for 5 minutes.",
        {
            "value": {"type": "number", "minimum": 20, "maximum": 800},
            "unit": {"type": "string", "enum": ["kg", "lb"]},
            "measured_on": {"type": "string", "description": "YYYY-MM-DD"},
        },
    ),
    _tool(
        "record_injury",
        "Record an injury or pain the user described, so the engine keeps it out of their plan. "
        "Returns the plan exercises it affects.",
        {
            "body_region": {"type": "string", "enum": REGIONS},
            "side": _nullable({"type": "string", "enum": ["left", "right", "both"]}),
            "severity": {"type": "string", "enum": ["mild", "moderate", "severe"]},
            "note": _nullable({"type": "string", "maxLength": 500}),
        },
    ),
    _tool(
        "resolve_injury",
        "Mark an injury as healed (its id from the context or record_injury).",
        {"injury_id": STR},
    ),
    _tool(
        "record_food_exclusion",
        "Record a food the user must or wants to avoid: an allergy, an intolerance, a "
        "religious rule or a dislike.",
        {
            "kind": {
                "type": "string",
                "enum": ["allergy", "intolerance", "religious", "dislike"],
            },
            "item": {"type": "string", "minLength": 1, "maxLength": 80},
        },
    ),
    _tool(
        "remember",
        "Save a lasting preference or fact about the user (they can see and delete it). Not for "
        "injuries or foods to avoid, and nothing sensitive unless the user asked.",
        {
            "kind": {
                "type": "string",
                "enum": ["preference", "schedule", "constraint", "goal", "history", "other"],
            },
            "content": {"type": "string", "minLength": 1, "maxLength": 500},
        },
    ),
    _tool("forget", "Delete a saved memory fact by its id.", {"memory_id": STR}),
    _tool(
        "schedule_checkin",
        "Schedule a check-in notification from the coach at a local date and time. Pro only; "
        "the app's notification limits apply.",
        {
            "local_datetime": {"type": "string", "description": "YYYY-MM-DDTHH:MM, local time"},
            "topic": {"type": "string", "maxLength": 120},
        },
    ),
    _tool(
        "flag_safety",
        "Flag a safety concern the user's message raises: medical red flags, self-harm, "
        "disordered eating, pregnancy, or a user who seems to be under 18.",
        {
            "category": {
                "type": "string",
                "enum": ["medical_red_flag", "self_harm", "disordered_eating", "pregnancy",
                         "suspected_minor", "other"],  # fmt: skip
            },
            "summary": {"type": "string", "maxLength": 300},
        },
    ),
]

STATUS = {
    "get_today": "Checking today…",
    "get_trends": "Looking at your trends…",
    "get_plan": "Checking your plan…",
    "get_exercise_history": "Looking at your history…",
    "find_exercises": "Finding exercises…",
    "lookup_food": "Looking up that food…",
    "propose_plan_change": "Checking that change…",
    "propose_target_change": "Working out your targets…",
    "log_weight": "Logging your weight…",
    "record_injury": "Noting that injury…",
    "resolve_injury": "Updating your injuries…",
    "record_food_exclusion": "Noting that…",
    "remember": "Noting that…",
    "forget": "Forgetting that…",
    "schedule_checkin": "Scheduling a check-in…",
    "flag_safety": "One moment…",
}


# ---- server-side validation (eager streaming means the API doesn't) ----


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GetToday(_In):
    pass


class GetTrends(_In):
    range_days: Literal[7, 30, 90]


class GetPlan(_In):
    week: str = Field(pattern=r"^(current|next|[1-9][0-9]?)$")
    include_exercises: bool


class GetExerciseHistory(_In):
    exercise_slug: str = Field(min_length=1, max_length=80)
    limit: int | None = Field(default=None, ge=1, le=10)


class FindExercises(_In):
    pattern: str | None
    muscle: str | None
    equipment: list[str] | None
    avoid_regions: list[str] | None
    limit: int | None = Field(default=None, ge=1, le=8)


class LookupFood(_In):
    query: str = Field(min_length=2, max_length=80)
    quantity_g: float | None = Field(default=None, ge=1, le=5000)


class PlanChangeDetails(_In):
    plan_exercise_id: str | None
    replacement_exercise_slug: str | None
    sets_delta: int | None = Field(default=None, ge=-3, le=3)
    from_day: int | None = Field(default=None, ge=1, le=7)
    to_day: int | None = Field(default=None, ge=1, le=7)


class ProposePlanChange(_In):
    change_type: Literal["swap_exercise", "adjust_sets", "move_session", "deload_week"]
    details: PlanChangeDetails
    reason: str = Field(max_length=300)


class ProposeTargetChange(_In):
    direction: Literal["up", "down"]
    reason: str = Field(max_length=300)


class LogWeight(_In):
    value: float = Field(ge=20, le=800)
    unit: Literal["kg", "lb"]
    measured_on: date


class RecordInjury(_In):
    body_region: Literal["neck", "shoulder", "elbow", "wrist", "upper_back", "lower_back", "hip",
                         "knee", "ankle", "other"]  # fmt: skip
    side: Literal["left", "right", "both"] | None
    severity: Literal["mild", "moderate", "severe"]
    note: str | None = Field(default=None, max_length=500)


class ResolveInjury(_In):
    injury_id: str


class RecordFoodExclusion(_In):
    kind: Literal["allergy", "intolerance", "religious", "dislike"]
    item: str = Field(min_length=1, max_length=80)


class Remember(_In):
    kind: Literal["preference", "schedule", "constraint", "goal", "history", "other"]
    content: str = Field(min_length=1, max_length=500)


class Forget(_In):
    memory_id: str


class ScheduleCheckin(_In):
    local_datetime: datetime
    topic: str = Field(max_length=120)


class FlagSafety(_In):
    category: Literal["medical_red_flag", "self_harm", "disordered_eating", "pregnancy",
                      "suspected_minor", "other"]  # fmt: skip
    summary: str = Field(max_length=300)


INPUTS: dict[str, type[_In]] = {
    "get_today": GetToday,
    "get_trends": GetTrends,
    "get_plan": GetPlan,
    "get_exercise_history": GetExerciseHistory,
    "find_exercises": FindExercises,
    "lookup_food": LookupFood,
    "propose_plan_change": ProposePlanChange,
    "propose_target_change": ProposeTargetChange,
    "log_weight": LogWeight,
    "record_injury": RecordInjury,
    "resolve_injury": ResolveInjury,
    "record_food_exclusion": RecordFoodExclusion,
    "remember": Remember,
    "forget": Forget,
    "schedule_checkin": ScheduleCheckin,
    "flag_safety": FlagSafety,
}
