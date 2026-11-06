"""prd/05 §9: the onboarding tool, the draft and what's missing."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from app.coach import onboarding
from app.coach.onboarding import DEFINITION, OnboardingToolbox, merge, missing, patch_of
from app.coach.tools.base import ToolUser

USER = ToolUser(uuid.uuid4(), "free", "metric", "UTC")
NOW = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)


def test_the_tool_is_strict_with_every_field_nullable_and_required() -> None:
    schema = DEFINITION["input_schema"]
    assert DEFINITION["strict"] is True and schema["additionalProperties"] is False
    assert schema["required"] == sorted(schema["properties"])
    for name, prop in schema["properties"].items():
        assert "null" in prop["type"], name
    goal = schema["properties"]["goal"]
    assert None in goal["enum"] and "lose_fat" in goal["enum"]
    assert OnboardingToolbox().definitions() == [DEFINITION]


def test_a_call_sets_only_what_was_learned() -> None:
    patch = patch_of({"goal": "build_muscle", "experience": None, "training_days_per_week": 3})
    assert patch == {"goal": "build_muscle", "training_days_per_week": 3}


def test_later_values_win_and_lists_are_replaced_whole() -> None:
    draft = merge({}, patch_of({"goal": "lose_fat", "injuries": [
        {"body_region": "knee", "side": "left", "severity": "mild", "note": None}]}))  # fmt: skip
    draft = merge(draft, patch_of({"goal": "recomp", "injuries": []}))
    assert draft == {"goal": "recomp", "injuries": []}


def test_missing_lists_the_required_fields_not_yet_known() -> None:
    assert missing({}) == list(onboarding.REQUIRED)
    full = {f: 1 for f in onboarding.REQUIRED}
    assert missing(full) == []
    assert missing({**full, "current_weight_kg": None}) == ["current_weight_kg"]


def test_a_bad_input_is_an_error_the_model_can_correct() -> None:
    box = OnboardingToolbox()
    bad = box.run(None, USER, "update_profile_draft", {"goal": "get_rich"}, NOW)  # type: ignore[arg-type]
    assert bad.is_error and bad.draft is None
    assert "goal" in json.loads(bad.content)["message"]
    extra = box.run(None, USER, "update_profile_draft", {"favourite_colour": "red"}, NOW)  # type: ignore[arg-type]
    assert extra.is_error
    other = box.run(None, USER, "get_today", {}, NOW)  # type: ignore[arg-type]
    assert other.is_error


def test_a_good_input_hands_the_service_its_patch() -> None:
    out = OnboardingToolbox().run(
        None, USER, "update_profile_draft", {"session_minutes": 45, "goal": None}, NOW  # type: ignore[arg-type]
    )
    assert not out.is_error and out.draft == {"session_minutes": 45}


def test_the_tool_result_and_event_report_what_is_missing() -> None:
    draft = {"goal": "get_fit"}
    assert json.loads(onboarding.tool_result(draft))["missing"][0] == "experience"
    assert onboarding.event(draft) == {"profile": draft, "missing": missing(draft)}


def test_the_prompt_says_it_is_an_ai_and_has_no_date() -> None:
    assert "You are an AI" in onboarding.PROMPT
    assert "2026" not in onboarding.PROMPT and "{" not in onboarding.PROMPT
