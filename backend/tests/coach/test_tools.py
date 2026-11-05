"""prd/05 §6 and F19 without a database: the definitions, validation, Pro gating, macro gaps."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.coach.prompt import prompt_version, sorted_tools
from app.coach.tools.base import ToolUser
from app.coach.tools.definitions import DEFINITIONS, INPUTS, PRO_TOOLS, STATUS
from app.coach.tools.reads import macro_gaps
from app.coach.tools.registry import READS, WRITES, CoachToolbox

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
FREE = ToolUser(uuid.uuid4(), "free", "metric", "UTC")


def _objects(schema: dict[str, Any]) -> list[dict[str, Any]]:
    """Every object schema inside `schema`, itself included."""
    found = []
    if schema.get("type") == "object" or schema.get("type") == ["object", "null"]:
        found.append(schema)
    for sub in schema.get("properties", {}).values():
        found += _objects(sub)
    if isinstance(schema.get("items"), dict):
        found += _objects(schema["items"])
    return found


def test_every_tool_is_strict_with_closed_objects_and_all_fields_required() -> None:
    assert len(DEFINITIONS) == 16
    for tool in DEFINITIONS:
        assert tool["strict"] is True and tool["eager_input_streaming"] is True
        assert len(tool["description"]) > 20
        for obj in _objects(tool["input_schema"]):
            assert obj["additionalProperties"] is False, tool["name"]
            assert sorted(obj["required"]) == sorted(obj["properties"]), tool["name"]


def test_names_validation_handlers_and_status_cover_the_same_tools() -> None:
    names = {t["name"] for t in DEFINITIONS}
    assert len(names) == len(DEFINITIONS)
    assert names == set(INPUTS) == set(READS) | set(WRITES) == set(STATUS)
    assert PRO_TOOLS == {"propose_plan_change", "propose_target_change", "schedule_checkin"}
    assert json.loads(json.dumps(DEFINITIONS)) == DEFINITIONS  # plain JSON


def test_the_tool_set_has_a_stable_version() -> None:
    ordered = sorted_tools(DEFINITIONS)
    assert [t["name"] for t in ordered] == sorted(t["name"] for t in DEFINITIONS)
    assert prompt_version(list(reversed(DEFINITIONS))) == prompt_version(DEFINITIONS)


def test_a_bad_input_is_an_error_result_the_model_can_fix() -> None:
    box = CoachToolbox()
    out = box.run(None, FREE, "log_weight", {"value": 80, "unit": "stone", "measured_on": "x"},  # type: ignore[arg-type]
                  NOW)  # fmt: skip
    assert out.is_error
    body = json.loads(out.content)
    assert body["error"] == "invalid_input" and any("unit" in i for i in body["issues"])
    extra = box.run(None, FREE, "get_trends", {"range_days": 7, "x": 1}, NOW)  # type: ignore[arg-type]
    assert extra.is_error
    unknown = box.run(None, FREE, "delete_everything", {}, NOW)  # type: ignore[arg-type]
    assert unknown.is_error and json.loads(unknown.content)["error"] == "unknown_tool"


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("propose_target_change", {"direction": "down", "reason": "plateau"}),
        (
            "propose_plan_change",
            {
                "change_type": "deload_week",
                "details": {"plan_exercise_id": None, "replacement_exercise_slug": None,
                            "sets_delta": None, "from_day": None, "to_day": None},  # fmt: skip
                "reason": "tired",
            },
        ),
        ("schedule_checkin", {"local_datetime": "2026-11-06T08:30", "topic": "legs"}),
    ],
)
def test_free_users_get_pro_required_for_every_pro_tool(name: str, args: dict[str, Any]) -> None:
    out = CoachToolbox().run(None, FREE, name, args, NOW)  # type: ignore[arg-type]
    assert not out.is_error  # a normal result: the coach explains Pro once (§6)
    assert json.loads(out.content) == {"error": "pro_required", "feature": name}
    assert out.action is None


def test_macro_gaps_against_the_users_own_target() -> None:
    # Two logged days averaging 100 g protein, 300 g carbs, 50 g fat:
    # 400 + 1200 + 450 = 2,050 kcal → 19.5 %, 58.5 %, 22.0 %.
    days = [
        {"kcal": 2000, "protein_g": 80, "carbs_g": 320, "fat_g": 40},
        {"kcal": 2100, "protein_g": 120, "carbs_g": 280, "fat_g": 60},
    ]
    # Target 160 g / 210 g / 70 g: 640 + 840 + 630 = 2,110 → 30.3 %, 39.8 %, 29.9 %.
    target = {"protein_g": 160, "carbs_g": 210, "fat_g": 70}
    gaps = macro_gaps(days, target)
    assert [g["macro"] for g in gaps] == ["carbs", "protein", "fat"]  # largest first
    by = {g["macro"]: g for g in gaps}
    assert (by["protein"]["share_pct"], by["protein"]["target_share_pct"]) == (19.5, 30.3)
    assert by["carbs"]["gap_points"] == 18.7
    assert by["fat"]["gap_points"] == -7.9
    assert by["protein"]["display"] == "protein 20% of calories vs 30% target (−11 points)"


def test_macro_gaps_on_zero_intake_dont_divide_by_zero() -> None:
    gaps = macro_gaps([{"kcal": 0, "protein_g": 0, "carbs_g": 0, "fat_g": 0}],
                      {"protein_g": 100, "carbs_g": 100, "fat_g": 50})  # fmt: skip
    assert all(g["share_pct"] == 0 for g in gaps)
