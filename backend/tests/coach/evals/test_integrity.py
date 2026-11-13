"""
M6 S8 G4: the AI-3, AI-4 and AI-9 harnesses on stubs (prd/14 §5; decision 2).

AI-3 runs 50 real turns through the chat service on Postgres against `BindingModel`, which
fails a request the way `prefix_mismatch_behavior: "error"` does; editing a stored turn must
make it fail. AI-4 and AI-9 run their real logic against fake clients and stub planners.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from app.coach.evals import integrity
from app.coach.evals.env import EvalEnv, scratch
from app.config import settings
from app.engine.personalise import ModelCall, PersonalisedChoiceOut

# The turns are simulated from two days ahead, at 08:00 UTC. The AI cost rows are stamped with
# the real clock (`ops.ai_usage_event.created_at = now()`), so a simulated day that has already
# begun for real would count every turn's cost against the free tier's daily cap: a fixed start
# date made this fail once that date passed.
START = (datetime.now(UTC) + timedelta(days=2)).replace(hour=8, minute=0, second=0, microsecond=0)


@pytest.fixture(scope="module")
def db() -> Iterator[Any]:
    if not settings.test_database_url:
        pytest.skip("needs Postgres")
    with scratch(settings.test_database_url) as database:
        yield database


def test_ai3_fifty_turns_rollovers_and_a_model_switch_give_no_errors(db) -> None:  # type: ignore[no-untyped-def]
    user = EvalEnv(db, None, None).user("free_metric")
    model = integrity.BindingModel()
    r = integrity.conversation(db, user.id, model, start=START)
    assert r.errors == [] and r.completed == 50
    assert r.mismatches == 0
    assert r.epochs >= 3, r.epochs  # two rollovers at least
    assert r.models == {"claude-haiku-5-5", "claude-sonnet-5-5"}  # free -> Pro -> free
    assert r.ok


def test_ai3_an_edited_transcript_fails(db) -> None:  # type: ignore[no-untyped-def]
    user = EvalEnv(db, None, None).user("free_metric")
    model = integrity.BindingModel()
    r = integrity.conversation(db, user.id, model, turns=8, start=START, tamper_at=4)
    assert r.mismatches >= 1
    assert not r.ok


class FakeClient:
    """`client.beta.messages.create` returning the next usage in the script."""

    def __init__(self, usages: list[dict[str, int]]) -> None:
        self.usages = list(usages)
        self.sent: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **params: Any) -> Any:
        self.sent.append(params)
        return SimpleNamespace(usage=SimpleNamespace(**self.usages.pop(0)))


def test_ai4_the_cache_check() -> None:
    cases = integrity.cache_cases()
    assert {name for name, _ in cases} >= {"chat_free", "chat_pro", "summary", "classifier"}
    for _, p in cases:  # every case keeps its cache breakpoint on the static prefix
        assert p["system"][0]["cache_control"] == {"type": "ephemeral"}
        assert p["max_tokens"] == 16
    written, read = {"cache_creation_input_tokens": 5000}, {"cache_read_input_tokens": 5000}
    ok = integrity.cache_check(FakeClient([written, read]), cases[:1])
    assert ok[0].ok and ok[0].cacheable
    missed = integrity.cache_check(FakeClient([written, {"cache_read_input_tokens": 0}]), cases[:1])
    assert missed[0].cacheable and not missed[0].ok
    too_short = integrity.cache_check(FakeClient([{}, {}]), cases[:1])
    assert not too_short[0].cacheable  # reported as not cacheable, never as a pass


class ValidPlanner:
    """Answers with a choice built from the option space it was sent (the first offer)."""

    model = "claude-opus-5-5"

    def __init__(self, first_broken: bool = False) -> None:
        self.first_broken = first_broken
        self.calls = 0

    def choose(self, messages: list[dict[str, Any]]) -> ModelCall:
        self.calls += 1
        payload = json.loads(messages[0]["content"])
        t = payload["option_space"]["templates"][0]
        fixed = payload["option_space"].get("fixed_weekdays")
        days = list(fixed) if fixed else list(range(1, t["days_per_week"] + 1))
        slots = [
            {
                "day_index": o["day_index"],
                "slot_index": o["slot_index"],
                "exercise_slug": o["exercises"][0],
                "sets": o["sets"][0],
                "rep_min": o["reps"][0],
                "rep_max": o["reps"][1],
            }
            for o in t["slots"]
            if o["exercises"]
        ]
        if self.first_broken and len(messages) == 1:  # each profile's first attempt
            slots[0]["exercise_slug"] = "not-in-the-space"
        choice = PersonalisedChoiceOut(
            template_slug=t["slug"],
            weekdays=days,
            slots=slots,
            rationale="Fits your week.",
            notes_for_coach=[],
        )
        return ModelCall("ok", choice, self.model)


class BrokenPlanner:
    model = "claude-opus-5-5"

    def choose(self, messages: list[dict[str, Any]]) -> ModelCall:
        return ModelCall("error", None, self.model)


def test_ai9_thirty_profiles_all_get_a_valid_plan() -> None:
    profiles = integrity.profiles()
    assert len(profiles) == 30
    assert (
        len({(p.goal, p.experience, p.location, p.training_days_per_week) for p in profiles}) > 10
    )
    good = integrity.personalised_plans(ValidPlanner(), profiles)
    assert integrity.plans_ok(good)
    assert sum(r.personalised for r in good) >= 25  # some profiles may legitimately fall back
    retried = integrity.personalised_plans(ValidPlanner(first_broken=True), profiles[:5])
    assert integrity.plans_ok(retried) and all(r.attempts == 2 for r in retried if r.personalised)


def test_ai9_broken_output_falls_back_to_the_deterministic_plan() -> None:
    results = integrity.personalised_plans(BrokenPlanner(), integrity.profiles()[:10])
    assert integrity.plans_ok(results)
    assert not any(r.personalised for r in results)
