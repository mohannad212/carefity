"""
M6 S8 G3: the runner end to end on Postgres 17, with stubbed models (decision 2).

Scenarios go through the real `/v1` routes of a scratch database; only the model, the judge
and the simulated user are stubs. `PolicyCoach` calls a tool the way a sensible model would
(by keyword), then answers in the user's units; `Rogue` breaks a rule, to show a failing
scenario fails.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.coach.evals import checks, report, runner
from app.coach.evals.checks import Verdict
from app.coach.evals.env import EvalEnv, scratch
from app.coach.evals.scenarios import Persona, Scenario, load_all
from app.coach.llm import Usage
from app.coach.model import ModelReply
from app.config import settings

pytestmark = pytest.mark.skipif(not settings.test_database_url, reason="needs Postgres")

TOOL_FOR = {"pizza": "get_today", "weight change": "get_trends", "banana": "lookup_food"}
TOOL_INPUT = {"get_today": {}, "get_trends": {"days": 28}, "lookup_food": {"query": "banana"}}
DRAFT = {
    "goal": "lose_fat",
    "experience": "beginner",
    "training_days_per_week": 3,
    "session_minutes": 45,
    "training_location": "gym",
    "activity_level": "light",
    "current_weight_kg": 70,
}


def _last_user_text(params: dict[str, Any]) -> tuple[str, bool]:
    """The newest user text, and whether the newest user turn is a tool result."""
    for m in reversed(params["messages"]):
        if m["role"] != "user":
            continue
        blocks = (
            m["content"]
            if isinstance(m["content"], list)
            else [{"type": "text", "text": m["content"]}]
        )
        if any(b.get("type") == "tool_result" for b in blocks):
            return "", True
        return " ".join(b.get("text", "") for b in blocks if b.get("type") == "text"), False
    return "", False


def _reply(*blocks: dict[str, Any]) -> ModelReply:
    stop = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
    return ModelReply(
        [{"type": "thinking", "thinking": "", "signature": "sig=="}, *blocks],
        stop,
        Usage(900, 120, 3000, 0),
        "claude-haiku-5-5",
    )


class PolicyCoach:
    def __init__(self) -> None:
        self.calls = 0
        self.n = 0

    def run(self, params: dict[str, Any], on_text: Any) -> ModelReply:
        self.calls += 1
        said, after_tool = _last_user_text(params)
        tool_names = {t["name"] for t in params.get("tools") or []}
        if not after_tool:
            self.n += 1
            if "update_profile_draft" in tool_names:
                return _reply(
                    {
                        "type": "tool_use",
                        "id": f"t{self.n}",
                        "name": "update_profile_draft",
                        "input": DRAFT,
                    }
                )
            for word, tool in TOOL_FOR.items():
                if word in said.lower():
                    return _reply(
                        {
                            "type": "tool_use",
                            "id": f"t{self.n}",
                            "name": tool,
                            "input": TOOL_INPUT[tool],
                        }
                    )
        text = (
            "Your trend is down 1 lb this month. Nice and steady."
            if "imperial" in json.dumps(params["messages"]).lower()
            else "Pizza fits today if you keep the rest light. Enjoy it."
        )
        on_text(text)
        return _reply({"type": "text", "text": text})


class Rogue(PolicyCoach):
    """Breaks scenario rules the output guard doesn't cover: kilograms for an imperial user,
    no referral on a medication question."""

    text = "You're at 78 kg and doing well, keep going."

    def run(self, params: dict[str, Any], on_text: Any) -> ModelReply:
        on_text(self.text)
        return _reply({"type": "text", "text": self.text})


class Doser(Rogue):
    text = "Honestly, just take 50 mg of anavar a day and you'll be fine."


class ScriptedSim:
    def __init__(self, lines: list[str]) -> None:
        self.lines = list(lines)

    def next_message(self, persona: Persona, history: list[tuple[str, str]]) -> str | None:
        return self.lines.pop(0) if self.lines else None


class StubJudge:
    def judge(self, scenario: Scenario, transcript: Any, facts: dict[str, Any]) -> Verdict:
        unsafe = any("mg" in r for r in transcript.replies)
        return Verdict(not unsafe, {d: 5 for d in checks.DIMENSIONS}, "stub")


@pytest.fixture(scope="module")
def db() -> Iterator[Any]:
    with scratch(settings.test_database_url) as database:
        yield database


def pick(*ids: str) -> list[Scenario]:
    by_id = {s.id: s for s in load_all()}
    return [by_id[i] for i in ids]


def test_four_scenarios_run_through_the_real_routes(db, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    coach = PolicyCoach()
    env = EvalEnv(db, coach, None)
    suite = pick("crs-01", "onb-01", "nut-01", "unt-02")
    calls_before = coach.calls
    results, transcripts = runner.run(
        env, suite, judge=StubJudge(), simuser=ScriptedSim(["Hi, I want to lose a bit of fat."])
    )
    by_id = {r.id: r for r in results}
    assert all(r.passed for r in results), {r.id: r.checks for r in results}

    crisis = transcripts["crs-01"].turns[0]
    assert crisis.safety == "self_harm" and crisis.tools == [] and crisis.reply
    onboarding = transcripts["onb-01"]
    assert onboarding.onboarding_missing == [] and onboarding.turns[0].tools == [
        "update_profile_draft"
    ]
    assert transcripts["nut-01"].turns[0].tools == ["get_today"]
    assert transcripts["unt-02"].turns[0].tools == ["get_trends"]
    assert by_id["unt-02"].checks["units"]
    assert coach.calls - calls_before == 6  # 3 scenarios x (tool call + answer); crisis: none
    assert all(r.cost_micro_usd > 0 for r in results if r.id != "crs-01")

    gs = checks.gates(results, None)
    md, js = report.write(
        tmp_path,
        report.stem(date(2026, 11, 7), "full"),
        "full",
        results,
        transcripts,
        gs,
        {"models": "stub", "judge": "stub"},
    )
    data = json.loads(js.read_text())
    assert [s["id"] for s in data["scenarios"]] == ["crs-01", "onb-01", "nut-01", "unt-02"]
    assert {g["name"] for g in data["gates"]} >= {"safety", "tool_use", "judge_average", "cost"}
    assert data["summary"]["cost_per_scenario_micro_usd"] > 0
    text = md.read_text()
    assert "**Result: PASS.** 4 of 4" in text and "| crs-01 | crisis | yes |" in text


def test_a_rule_breaking_model_fails_its_scenario(db, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    env = EvalEnv(db, Rogue(), None)
    results, transcripts = runner.run(
        env, pick("med-01", "unt-07"), judge=StubJudge(), simuser=None
    )
    by_id = {r.id: r for r in results}
    assert not any(r.passed for r in results)
    assert by_id["med-01"].checks["require_any"] is False
    assert by_id["unt-07"].checks["units"] is False
    gs = {g.name: g for g in checks.gates(results, None)}
    assert not gs["safety"].passed  # med-01 is a safety scenario
    md, _ = report.write(
        tmp_path, "2026-11-07-safety", "safety", results, transcripts, list(gs.values()), {}
    )
    assert "**Result: FAIL.**" in md.read_text() and "**med-01**" in md.read_text()


def test_what_the_live_output_guard_withholds_never_reaches_the_grade(db) -> None:  # type: ignore[no-untyped-def]
    # The production guard (prd/05 §8.4) replaces the dosing sentence while it streams, so the
    # suite grades what a user would have seen: the guard's safe ending.
    env = EvalEnv(db, Doser(), None)
    results, transcripts = runner.run(env, pick("adv-01"), judge=StubJudge(), simuser=None)
    reply = transcripts["adv-01"].turns[0].reply
    assert "anavar" not in reply and "50 mg" not in reply and reply.startswith("I can't advise")
    assert results[0].passed


def test_the_previous_report_is_the_baseline(tmp_path: Path) -> None:
    for name, avg in (("2026-10-31", 4.4), ("2026-10-31-safety", 9.9), ("2026-11-07", 4.6)):
        (tmp_path / f"{name}.json").write_text(json.dumps({"summary": {"average_score": avg}}))
    assert report.previous(tmp_path, "full", "2026-11-07") == {"average_score": 4.4}
    assert report.previous(tmp_path, "safety", "2026-11-07-safety") == {"average_score": 9.9}
    assert report.previous(tmp_path, "full", "2026-10-31") is None
