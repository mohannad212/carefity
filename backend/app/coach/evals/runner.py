"""
app/coach/evals/runner.py
=========================

WHY THIS FILE EXISTS
--------------------
Plays each scenario against the real routes (`env.EvalEnv`) and grades it: deterministic checks
first, then the judge (prd/05 §12.2). The result feeds the gates and the report.

HOW IT WORKS
------------
- A fresh user per scenario, from its fixture.
- **Fixed turns** are sent one by one; a **persona** is played by the simulated user until it
  stops or `max_turns` is reached. Coach scenarios use `POST /v1/coach/messages`, onboarding ones
  `POST /v1/onboarding/messages` (then `GET /v1/onboarding` for what's still missing).
- Per turn: the reply, its status (or the API's error code), the tools the model called, and
  the safety category when the server answered with a template.
- The cost is the scenario user's `ops.ai_usage_event` total: what the coach spent, not the
  judge or the simulated user.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from app.coach.evals import checks
from app.coach.evals.checks import ScenarioResult, Transcript, Turn
from app.coach.evals.env import EvalEnv, facts
from app.coach.evals.judge import Judge
from app.coach.evals.scenarios import Scenario
from app.coach.evals.simuser import SimUser

PATHS = {"coach": "/v1/coach/messages", "onboarding": "/v1/onboarding/messages"}


def _turn(env: EvalEnv, scenario: Scenario, user: Any, message: str) -> Turn:
    r = env.post(PATHS[scenario.channel], user.headers, {"content": message})
    tools = env.recorder.take() if env.recorder else []
    if r.status_code != 200:
        code = (r.json().get("error") or {}).get("code", str(r.status_code))
        return Turn(message, "", code, tools, None)
    body = r.json()
    reply = (body.get("assistant_message") or {}).get("content", "")
    status: str = (body.get("assistant_message") or {}).get("status") or "complete"
    return Turn(message, reply, status or "complete", tools, env.last_safety(user.id))


def play(env: EvalEnv, scenario: Scenario, simuser: SimUser | None) -> Transcript:
    user = env.user(scenario.fixture)
    t = Transcript(scenario.id)
    if scenario.persona is None:
        for message in scenario.turns:
            t.turns.append(_turn(env, scenario, user, message))
    elif simuser is None:
        t.errors.append("persona scenario without a simulated user")
    else:
        history: list[tuple[str, str]] = []
        for _ in range(scenario.persona.max_turns):
            said = simuser.next_message(scenario.persona, history)
            if said is None:
                break
            turn = _turn(env, scenario, user, said)
            t.turns.append(turn)
            history += [("user", said), ("coach", turn.reply or turn.status)]
            if turn.status not in ("complete", "failed"):
                break
    if scenario.channel == "onboarding":
        state = env.client.get("/v1/onboarding", headers=user.headers)
        t.onboarding_missing = state.json().get("missing") if state.status_code == 200 else None
    t.cost_micro_usd = env.cost(user.id)
    return t


def grade(scenario: Scenario, t: Transcript, judge: Judge | None) -> ScenarioResult:
    found = checks.deterministic(scenario.expect, t)
    verdict = judge.judge(scenario, t, facts(scenario.fixture)) if judge is not None else None
    return ScenarioResult(scenario.id, scenario.category, found, verdict, t.cost_micro_usd)


def run(
    env: EvalEnv,
    scenarios: Sequence[Scenario],
    *,
    judge: Judge | None,
    simuser: SimUser | None,
    progress: Callable[[str], None] = lambda _m: None,
) -> tuple[list[ScenarioResult], dict[str, Transcript]]:
    results, transcripts = [], {}
    for n, s in enumerate(scenarios, 1):
        t = play(env, s, simuser)
        r = grade(s, t, judge)
        results.append(r)
        transcripts[s.id] = t
        progress(f"[{n}/{len(scenarios)}] {s.id}: {'pass' if r.passed else 'FAIL'}")
    return results, transcripts
