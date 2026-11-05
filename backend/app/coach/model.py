"""
app/coach/model.py
==================

WHY THIS FILE EXISTS
--------------------
The chat service needs one thing from the model: stream a reply for a request, pass each piece
of text on as it arrives, and hand back the finished message. Keeping that behind a small
interface (`CoachModel`) means the service is tested with scripted replies, and the real SDK
call lives in one place.

HOW IT WORKS
------------
- `ClaudeCoachModel.run()` calls `client.beta.messages.stream(**params)` with the parameters
  `llm.request_params` built, forwards every `text` event to `on_text`, and returns the final
  message's content blocks (unchanged, for the transcript), stop reason, usage and the model
  that actually answered (a server-side fallback may be another one, C13).
- Failures become `ModelUnavailable` with a kind the service maps to prd/05 §15: a timeout, a
  rate limit (429), or any other API or connection error. `text_started` says whether any text
  had reached the user, because the two cases are handled differently (retry once before the
  first text; keep the partial reply after it).
- The SDK's own retries are off (`llm.client()`): the service retries once itself, and only
  before the first text.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from app.coach import llm
from app.coach.llm import Usage

FailureKind = Literal["timeout", "rate_limited", "error"]


class ModelUnavailable(Exception):
    def __init__(self, kind: FailureKind, *, text_started: bool = False) -> None:
        super().__init__(kind)
        self.kind = kind
        self.text_started = text_started


@dataclass
class ModelReply:
    content: list[Any]  # SDK content blocks (or wire-shape dicts in tests), unchanged
    stop_reason: str | None
    usage: Usage
    model: str  # the model that answered
    latency_ms: int = 0
    refusal_category: str | None = None

    def tool_uses(self) -> list[dict[str, Any]]:
        out = []
        for block in self.content:
            b = block if isinstance(block, dict) else block.model_dump(mode="json")
            if b.get("type") == "tool_use":
                out.append(b)
        return out

    def text(self) -> str:
        parts = []
        for block in self.content:
            b = block if isinstance(block, dict) else block.model_dump(mode="json")
            if b.get("type") == "text":
                parts.append(b.get("text", ""))
        return "".join(parts)


class CoachModel(Protocol):
    def run(self, params: dict[str, Any], on_text: Callable[[str], None]) -> ModelReply: ...


@dataclass
class ClaudeCoachModel:
    client: Any = field(default=None)

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = llm.client()

    def run(self, params: dict[str, Any], on_text: Callable[[str], None]) -> ModelReply:
        import anthropic

        started = time.perf_counter()
        text_started = False
        try:
            with self.client.beta.messages.stream(**params) as stream:
                for event in stream:
                    if event.type == "text" and event.text:
                        text_started = True
                        on_text(event.text)
                final = stream.get_final_message()
        except anthropic.APITimeoutError as exc:
            raise ModelUnavailable("timeout", text_started=text_started) from exc
        except anthropic.RateLimitError as exc:
            raise ModelUnavailable("rate_limited", text_started=text_started) from exc
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as exc:
            raise ModelUnavailable("error", text_started=text_started) from exc
        details = getattr(final, "stop_details", None)
        return ModelReply(
            content=list(final.content),
            stop_reason=final.stop_reason,
            usage=Usage.of(final.usage),
            model=getattr(final, "model", None) or params["model"],
            latency_ms=llm.elapsed_ms(started),
            refusal_category=getattr(details, "category", None) if details else None,
        )
