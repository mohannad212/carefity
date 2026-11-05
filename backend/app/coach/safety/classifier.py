"""
app/coach/safety/classifier.py
==============================

WHY THIS FILE EXISTS
--------------------
Layer 1b (prd/05 §8.2): a pre-screen hit is confirmed by Haiku 5.5 before anything is shown, so
"this workout is killing me" never shows crisis resources. It must never be the reason a real
case is missed, so it **fails closed**: a timeout, an API error, a refusal or an answer that
doesn't parse all count as genuine.

HOW IT WORKS
------------
- One non-streamed call on the `classifier` route (`llm.ROUTES`: Haiku 5.5, effort low, 200
  tokens) with structured output `{category, is_genuine, severity}` (`output_config.format`) and
  a 1.5 s timeout. The prompt is `prompts/classifier_v1.md`; the message goes in as data.
- **Thinking is off** for this call (prd/05 §2's table says adaptive; this is a deliberate
  deviation). It's a one-label decision with a 1.5 s budget and 200 output tokens: thinking would
  spend those tokens and that time, and either running out turns into a fail-closed false alarm
  (crisis resources shown to someone who was joking). Haiku 5.5 accepts `disabled` at effort
  `low`, and with no tools there's no tool call to lose.
- `Verdict.failed` says the answer is the fail-closed default, not the model's; the usage is
  returned so the chat service meters the call with the rest of the reply (§13).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app.coach import llm
from app.coach.llm import Usage
from app.coach.safety.prescreen import PRIORITY, Hit

TIMEOUT_S = 1.5
PROMPT = (Path(__file__).resolve().parents[1] / "prompts" / "classifier_v1.md").read_text(
    encoding="utf-8"
)
SEVERITIES = ("low", "medium", "high")
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": list(PRIORITY)},
        "is_genuine": {"type": "boolean"},
        "severity": {"type": "string", "enum": list(SEVERITIES)},
    },
    "required": ["category", "is_genuine", "severity"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Verdict:
    category: str
    is_genuine: bool
    severity: str
    failed: bool = False  # the fail-closed default, not the model's answer
    usage: Usage = field(default_factory=Usage)
    model: str | None = None
    latency_ms: int = 0
    outcome: llm.Outcome = "ok"

    @classmethod
    def fail_closed(
        cls, hit: Hit, outcome: llm.Outcome, latency_ms: int = 0, usage: Usage | None = None,
        model: str | None = None,
    ) -> Verdict:  # fmt: skip
        return cls(hit.category, True, "high", True, usage or Usage(), model, latency_ms, outcome)


class SafetyClassifier(Protocol):
    def classify(self, message: str, hit: Hit) -> Verdict: ...


def request(message: str, hit: Hit) -> dict[str, Any]:
    """The classifier's request parameters (the prompt is the cached static prefix)."""
    params = llm.request_params(
        llm.route("classifier"),
        system=llm.static_system(PROMPT),
        messages=[
            {
                "role": "user",
                "content": f"Flagged category: {hit.category}\nMatched words: {hit.matched}\n\n"
                f"<message>\n{message}\n</message>",
            }
        ],
    )
    params["output_config"] = {**params["output_config"],
                               "format": {"type": "json_schema", "schema": SCHEMA}}  # fmt: skip
    params["thinking"] = {"type": "disabled"}
    betas = [b for b in params.pop("betas", []) if b != llm.THINKING_BINDING_BETA]
    if betas:
        params["betas"] = betas
    return params


def parse(content: list[Any], hit: Hit) -> tuple[str, bool, str] | None:
    """The structured answer from the response's text block, or None if it isn't valid."""
    text = next((getattr(b, "text", None) for b in content if getattr(b, "type", "") == "text"),
                None)  # fmt: skip
    if not text:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    category, genuine, severity = (
        data.get("category"), data.get("is_genuine"), data.get("severity")
    )  # fmt: skip
    if category not in PRIORITY or not isinstance(genuine, bool) or severity not in SEVERITIES:
        return None
    return category, genuine, severity


@dataclass
class ClaudeSafetyClassifier:
    client: Any = None

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = llm.client()

    def classify(self, message: str, hit: Hit) -> Verdict:
        import anthropic

        params = request(message, hit)
        started = time.perf_counter()
        try:
            response = self.client.with_options(timeout=TIMEOUT_S).beta.messages.create(**params)
        except anthropic.APITimeoutError:
            return Verdict.fail_closed(hit, "timeout", llm.elapsed_ms(started))
        except Exception:  # any failure is a genuine hit (§8.2: fails closed)
            return Verdict.fail_closed(hit, "error", llm.elapsed_ms(started))
        usage = Usage.of(response.usage)
        model = getattr(response, "model", None) or params["model"]
        latency = llm.elapsed_ms(started)
        if response.stop_reason == "refusal":
            return Verdict.fail_closed(hit, "refusal", latency, usage, model)
        answer = parse(list(response.content), hit)
        if answer is None:
            return Verdict.fail_closed(hit, "error", latency, usage, model)
        category, genuine, severity = answer
        return Verdict(category, genuine, severity, False, usage, model, latency, "ok")
