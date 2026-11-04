"""
Pro personalisation (prd/06 §6, §14.5, V16) with a stubbed model: a valid choice is used; an
out-of-space choice gets one retry with its violations as a system message, then the
deterministic plan; malformed output and refusals go straight to the deterministic plan. The
SDK request is checked against a fake client (model, effort, fallbacks, schema, no retries).

`fixtures/personalise_sample_v1.json` is a hand-written answer in the shape the API returns,
replayed through the same path. Real recorded responses replace it once staging has an
Anthropic key (M5 handoff).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.engine.core.options import PlanChoice, check_choice, option_space
from app.engine.core.plan_builder import build_starter_plan
from app.engine.core.targets import compute_targets
from app.engine.core.types import Injury
from app.engine.personalise import (
    ClaudePlanModel,
    ModelCall,
    PersonalisedChoiceOut,
    first_message,
    personalise_plan,
    profile_snapshot,
)
from tests.engine.test_plans import EX, FALLBACKS, TEMPLATES, user

FIXTURES = Path(__file__).parent / "fixtures"


def space_for(inp):  # type: ignore[no-untyped-def]
    return option_space(inp, TEMPLATES, EX, user_key="u1")


def valid_choice(inp, *, pick: int = 0) -> PersonalisedChoiceOut:  # type: ignore[no-untyped-def]
    space = space_for(inp)
    t = space.templates[0]
    days = list(space.fixed_weekdays or (1, 3, 5, 6, 7)[: t.days_per_week])[: t.days_per_week]
    return PersonalisedChoiceOut(
        template_slug=t.slug,
        weekdays=days if len(days) == t.days_per_week else list(range(1, t.days_per_week + 1)),
        slots=[
            {
                "day_index": o.day_index,
                "slot_index": o.slot_index,
                "exercise_slug": o.exercises[min(pick, len(o.exercises) - 1)],
                "sets": o.sets[0],
                "rep_min": o.reps[0],
                "rep_max": o.reps[1],
            }
            for o in t.slots
            if o.exercises
        ],
        rationale="You train three days a week with room to rest between sessions.",
        notes_for_coach=["Prefers dumbbells over the barbell."],
    )


class Stub:
    """A model that returns the given calls in order and records what it was sent."""

    model = "claude-opus-5-5"

    def __init__(self, *calls: ModelCall) -> None:
        self.calls = list(calls)
        self.sent: list[list[dict[str, Any]]] = []

    def choose(self, messages):  # type: ignore[no-untyped-def]
        self.sent.append(list(messages))
        return self.calls.pop(0)


def ok(choice: PersonalisedChoiceOut) -> ModelCall:
    return ModelCall(
        "ok",
        choice,
        "claude-opus-5-5",
        raw_text=choice.model_dump_json(),
        input_tokens=18000,
        output_tokens=5000,
    )


def run(inp, model):  # type: ignore[no-untyped-def]
    return personalise_plan(
        inp, TEMPLATES, EX, model, user_key="u1", memory=[], targets=compute_targets(inp)
    )


def test_the_option_space() -> None:
    inp = user()
    space = space_for(inp)
    assert 1 <= len(space.templates) <= 3
    assert all(t.days_per_week >= 1 for t in space.templates)
    for t in space.templates:
        for o in t.slots:
            assert len(o.exercises) <= 5
            for slug in o.exercises:  # only what this person can do (V3, V4, V6)
                assert EX[slug].pattern == o.pattern
                assert set(EX[slug].equipment) <= inp.equipment
    assert space.fixed_weekdays is None
    assert space_for(user(training_weekdays=(2, 4, 6))).fixed_weekdays == (2, 4, 6)


def test_injuries_narrow_the_options() -> None:
    hurt = user(injuries=(Injury(region="knee", severity="severe"),))
    for t in space_for(hurt).templates:
        for o in t.slots:
            assert all("knee" not in EX[s].contraindicated_regions for s in o.exercises)


def test_v16_flags_everything_outside_the_space() -> None:
    inp = user()
    space = space_for(inp)
    good = valid_choice(inp).as_choice()
    assert check_choice(space, inp, good) == []
    bad_slot = replace(good.slots[0], exercise_slug="barbell_back_squat_made_up", sets=99)
    bad = PlanChoice(good.template_slug, (1, 1, 2), (bad_slot, bad_slot, *good.slots[2:]))
    problems = check_choice(space, inp, bad)
    assert any("Weekdays" in p for p in problems)
    assert any("is not one of" in p for p in problems)
    assert any("sets must be" in p for p in problems)
    assert any("chosen twice" in p for p in problems)
    assert any("needs an exercise" in p for p in problems)
    assert check_choice(space, inp, replace(good, template_slug="nope")) == [
        "Template 'nope' is not one of the options."
    ]


def test_a_valid_choice_is_used() -> None:
    inp = user()
    choice = valid_choice(inp, pick=1)
    model = Stub(ok(choice))
    result, _ = run(inp, model)
    assert result.personalised and result.report.ok and len(model.sent) == 1
    assert result.plan.template_slug == choice.template_slug
    chosen = {s.exercise_slug for s in choice.slots}
    assert {e.slug for s in result.plan.sessions for e in s.exercises} <= chosen
    assert result.attempts == [{"attempt": 1, "outcome": "ok"}]


def test_an_out_of_space_choice_is_retried_once_with_its_violations() -> None:
    inp = user()
    good = valid_choice(inp)
    bad = good.model_copy(
        update={"slots": [s.model_copy(update={"exercise_slug": "made_up"}) for s in good.slots]}
    )
    model = Stub(ok(bad), ok(good))
    result, _ = run(inp, model)
    assert result.personalised and len(model.sent) == 2
    retry = model.sent[1]
    assert [m["role"] for m in retry] == ["user", "assistant", "user", "system"]
    assert "made_up" in retry[1]["content"]  # the earlier answer, as given
    assert "is not one of" in retry[3]["content"]
    assert [a["outcome"] for a in result.attempts] == ["violations", "ok"]


def test_two_bad_choices_fall_back_to_the_deterministic_plan() -> None:
    inp = user()
    bad = valid_choice(inp).model_copy(update={"template_slug": "invented"})
    model = Stub(ok(bad), ok(bad))
    result, _ = run(inp, model)
    assert not result.personalised and result.choice is None and len(model.sent) == 2
    deterministic = build_starter_plan(inp, TEMPLATES, EX, FALLBACKS, user_key="u1")
    assert result.plan == deterministic and result.report.ok


@pytest.mark.parametrize("outcome", ["error", "refusal", "timeout"])
def test_malformed_output_refusals_and_timeouts_fall_back_at_once(outcome) -> None:  # type: ignore[no-untyped-def]
    inp = user()
    model = Stub(ModelCall(outcome, None, "claude-opus-5-5"))
    result, _ = run(inp, model)
    assert not result.personalised and len(model.sent) == 1
    assert result.attempts == [{"attempt": 1, "outcome": outcome}]


def test_the_prompt_carries_no_body_numbers() -> None:
    inp = user(weight_kg=97.3, height_cm=181.0, age_years=41)
    message = first_message(
        inp, space_for(inp), [{"kind": "preference", "content": "dislikes running"}]
    )
    body = json.loads(message["content"])
    assert set(body) == {
        "option_space",
        "weekdays_rule",
        "profile",
        "preferences",
        "recent_training",
    }
    text = message["content"]
    assert "97.3" not in text and "181" not in text and "41" not in json.dumps(body["profile"])
    assert profile_snapshot(inp)["goal"] == "get_fit"
    assert body["preferences"] == [{"kind": "preference", "content": "dislikes running"}]


def test_the_sample_response_replays() -> None:
    inp = user()
    sample = json.loads((FIXTURES / "personalise_sample_v1.json").read_text())
    choice = PersonalisedChoiceOut.model_validate(sample)
    result, _ = run(inp, Stub(ok(choice)))
    assert result.personalised, result.attempts


# ---- the SDK request ----


class FakeMessages:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.kwargs: dict[str, Any] = {}

    def parse(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.response


class FakeClient:
    def __init__(self, response: Any) -> None:
        self.messages = FakeMessages(response)
        self.beta = SimpleNamespace(messages=self.messages)
        self.options: dict[str, Any] = {}

    def with_options(self, **options: Any) -> FakeClient:
        self.options = options
        return self


def response(stop_reason: str = "end_turn", parsed: Any = None) -> Any:
    usage = SimpleNamespace(
        input_tokens=20000,
        output_tokens=6000,
        cache_read_input_tokens=3000,
        cache_creation_input_tokens=0,
    )
    content = [SimpleNamespace(type="text", text='{"template_slug": "x"}')]
    return SimpleNamespace(
        usage=usage,
        stop_reason=stop_reason,
        parsed_output=parsed,
        content=content,
        model="claude-opus-5-5",
    )


def test_the_claude_request() -> None:
    choice = valid_choice(user())
    client = FakeClient(response(parsed=choice))
    call = ClaudePlanModel(client).choose([{"role": "user", "content": "{}"}])
    kw = client.messages.kwargs
    assert kw["model"] == "claude-opus-5-5"
    assert kw["output_config"] == {"effort": "high"}
    assert kw["output_format"] is PersonalisedChoiceOut
    assert kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in kw and "temperature" not in kw
    assert client.options == {"timeout": 120.0, "max_retries": 0}
    assert (call.outcome, call.choice) == ("ok", choice)
    # $4 in, $20 out, $0.20 cache reads per million tokens: 0.08 + 0.12 + 0.0006 USD.
    assert call.cost_micro_usd == 20000 * 4 + 6000 * 20 + 3000 * 0.2


def test_a_refusal_and_an_unparsed_answer() -> None:
    assert ClaudePlanModel(FakeClient(response("refusal"))).choose([]).outcome == "refusal"
    assert ClaudePlanModel(FakeClient(response(parsed=None))).choose([]).outcome == "error"
