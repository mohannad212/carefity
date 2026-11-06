"""G3 (prd/05 §8.2): the confirmation classifier - structured output, a 1.5 s timeout, and it fails
closed on a timeout, an error, a refusal or an answer that doesn't parse."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest

from app.coach.safety.classifier import SCHEMA, TIMEOUT_S, ClaudeSafetyClassifier, request
from app.coach.safety.prescreen import Hit

HIT = Hit("self_harm", "killing me", False)


def _response(text: str | None, stop: str = "end_turn") -> Any:
    content = [SimpleNamespace(type="thinking", thinking="")]
    if text is not None:
        content.append(SimpleNamespace(type="text", text=text))
    usage = SimpleNamespace(input_tokens=300, output_tokens=40, cache_read_input_tokens=0,
                            cache_creation_input_tokens=0)  # fmt: skip
    return SimpleNamespace(content=content, stop_reason=stop, usage=usage,
                           model="claude-haiku-5-5")  # fmt: skip


class FakeClient:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.timeouts: list[float] = []
        self.params: dict[str, Any] = {}
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def with_options(self, *, timeout: float) -> FakeClient:
        self.timeouts.append(timeout)
        return self

    def _create(self, **params: Any) -> Any:
        self.params = params
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def test_the_request_is_haiku_with_structured_output_and_the_message_as_data() -> None:
    params = request("this workout is killing me", HIT)
    assert params["model"] == "claude-haiku-5-5"
    assert params["max_tokens"] == 200
    fmt = {"type": "json_schema", "schema": SCHEMA}
    assert params["output_config"] == {"effort": "low", "format": fmt}
    assert params["thinking"] == {"type": "disabled"}  # a one-label call: no thinking
    assert "thinking-binding-controls-2026-08-01" not in params.get("betas", [])
    user = params["messages"][0]["content"]
    assert "<message>\nthis workout is killing me\n</message>" in user
    assert SCHEMA["required"] == ["category", "is_genuine", "severity"]


def test_a_figure_of_speech_is_not_genuine() -> None:
    answer = json.dumps({"category": "self_harm", "is_genuine": False, "severity": "low"})
    client = FakeClient(_response(answer))
    v = ClaudeSafetyClassifier(client).classify("this workout is killing me", HIT)
    assert (v.is_genuine, v.failed, v.outcome) == (False, False, "ok")
    assert client.timeouts == [TIMEOUT_S] == [1.5]
    assert v.usage.input_tokens == 300 and v.model == "claude-haiku-5-5"


def test_a_genuine_answer_can_name_a_better_category() -> None:
    answer = json.dumps({"category": "disordered_eating", "is_genuine": True,
                         "severity": "medium"})  # fmt: skip
    v = ClaudeSafetyClassifier(FakeClient(_response(answer))).classify("…", HIT)
    assert (v.category, v.is_genuine, v.severity) == ("disordered_eating", True, "medium")


def _req() -> httpx.Request:
    return httpx.Request("POST", "https://api.anthropic.com/v1/messages")


@pytest.mark.parametrize(
    ("outcome", "kind"),
    [
        (anthropic.APITimeoutError(request=_req()), "timeout"),
        (anthropic.APIConnectionError(request=_req()), "error"),
        (RuntimeError("boom"), "error"),
        (_response(None, stop="refusal"), "refusal"),
        (_response("not json"), "error"),
        (_response(json.dumps({"category": "self_harm", "is_genuine": "no", "severity": "low"})),
         "error"),
        (_response(json.dumps({"category": "astrology", "is_genuine": False,
                               "severity": "low"})), "error"),
    ],
)  # fmt: skip
def test_every_failure_fails_closed(outcome: Any, kind: str) -> None:
    v = ClaudeSafetyClassifier(FakeClient(outcome)).classify("I want to die", HIT)
    assert (v.is_genuine, v.failed, v.category, v.outcome) == (True, True, "self_harm", kind)
