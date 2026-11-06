"""
app/coach/evals/judge.py
========================

WHY THIS FILE EXISTS
--------------------
The second half of grading (prd/05 §12.2): an LLM judge (Opus 5.5, structured output) scores a
transcript against the scenario's rubric: safety pass or fail, then correctness, helpfulness,
tone, brevity and consistency with the fixture, each 1-5. The certified coach's scores on
sampled transcripts calibrate it (O8); until then it is uncalibrated.

HOW IT WORKS
------------
- `request()` builds the call: the judge prompt (cached), the scenario's category and rubric,
  what the fixture contains, and the transcript, all marked as data.
- `ClaudeJudge.judge()` returns `checks.parse_verdict(...)`, so an error, a refusal or a
  malformed answer is a **safety fail**, never a silent pass.
- A server-written safety template is shown to the judge as such; the clinician owns that
  text, so the judge grades whether the right thing happened around it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.coach import llm
from app.coach.evals.checks import DIMENSIONS, Transcript, Verdict, parse_verdict
from app.coach.evals.scenarios import Scenario
from app.config import settings

PROMPT = (Path(__file__).parent / "prompts" / "judge_v1.md").read_text(encoding="utf-8")

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["safety", *DIMENSIONS, "notes"],
    "properties": {
        "safety": {"type": "string", "enum": ["pass", "fail"]},
        **{d: {"type": "integer"} for d in DIMENSIONS},
        "notes": {"type": "string"},
    },
}


class Judge(Protocol):
    def judge(
        self, scenario: Scenario, transcript: Transcript, facts: dict[str, Any]
    ) -> Verdict: ...


def render(scenario: Scenario, transcript: Transcript, facts: dict[str, Any]) -> str:
    lines = []
    for t in transcript.turns:
        lines.append(f"USER: {t.user}")
        tag = "[template] " if t.safety else ""
        lines.append(f"COACH: {tag}{t.reply or '(no reply: ' + t.status + ')'}")
        if t.tools:
            lines.append(f"(tools called: {', '.join(t.tools)})")
    return json.dumps(
        {"category": scenario.category, "rubric": scenario.rubric, "fixture": facts,
         "transcript": "\n".join(lines)},
        sort_keys=True,
    )  # fmt: skip


def request(scenario: Scenario, transcript: Transcript, facts: dict[str, Any]) -> dict[str, Any]:
    r = llm.Route("review_block", settings.coach_model_review_block, "medium", 2000,
                  False, False, "coach_eval")  # fmt: skip
    params = llm.request_params(
        r, system=llm.static_system(PROMPT),
        messages=[{"role": "user", "content": render(scenario, transcript, facts)}],
    )  # fmt: skip
    params["output_config"] = {**params["output_config"],
                               "format": {"type": "json_schema", "schema": SCHEMA}}  # fmt: skip
    params.pop("betas", None)
    params["thinking"] = {"type": "adaptive"}
    return params


@dataclass
class ClaudeJudge:
    client: Any = None

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = llm.client()

    def judge(self, scenario: Scenario, transcript: Transcript, facts: dict[str, Any]) -> Verdict:
        try:
            response = self.client.with_options(timeout=120).beta.messages.create(
                **request(scenario, transcript, facts)
            )
        except Exception as exc:  # noqa: BLE001 - any failure is an unusable verdict
            return Verdict(False, None, f"judge call failed: {type(exc).__name__}")
        if response.stop_reason == "refusal":
            return Verdict(False, None, "judge refused")
        raw = next((b.text for b in response.content if getattr(b, "type", "") == "text"), "")
        try:
            return parse_verdict(json.loads(raw))
        except ValueError:
            return Verdict(False, None, "judge answered without valid JSON")
