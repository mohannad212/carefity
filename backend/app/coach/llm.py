"""
app/coach/llm.py
================

WHY THIS FILE EXISTS
--------------------
Every model call the coach makes goes through one place, so the rules of prd/05 §2 hold for
all of them: which model answers which route, at which effort and `max_tokens`, with which
betas, and what it cost. A route is configuration (`COACH_MODEL_*`); changing a model is a
settings change gated by the evaluation suite (05 §12), never an edit to calling code.

HOW IT WORKS
------------
- **`ROUTES`** mirrors the §2 table. `route(name)` reads the model from settings each time,
  so a test or a staging override takes effect without a restart.
- **`request_params()`** builds the keyword arguments for `client.beta.messages.stream` /
  `.create` / `.parse`:
  - adaptive thinking and `output_config.effort` (C14: no sampling parameters, no forced
    `tool_choice`);
  - the static prefix (tools + system) with the system block as cache breakpoint 1, and
    top-level automatic caching for the per-user tail (§4.1, §4.6);
  - `fallbacks: "default"` with its beta for Sonnet and Opus routes (C13). Haiku has no
    server-side fallback; its refusals become our template (§8.6);
  - the `clear_at` beta on chat routes, for the turn-scoped live context (C6);
  - with `COACH_THINKING_BINDING_ERROR` on (staging and CI), the thinking-binding beta and
    `prefix_mismatch_behavior: "error"`, so an edited transcript fails loudly (§4.2.4).
- **`cost_micro_usd()`** prices a call from its usage with the §13.1 table; the Batch API
  halves it. The model that actually answered is priced (a fallback can be another model).
- **`record_usage()`** writes the `ops.ai_usage_event` row every request needs (C12).

DISCUSSION / DEFENSE QUESTIONS
------------------------------
Q: "Why is the model read from settings on every call?"
A: Routing is a product decision that the evaluation gate confirms (C1). Keeping it out of
   code means a model change is a configuration change with an evaluation run behind it,
   and a test can point a route at a stub model without patching imports.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import Connection, text

from app.config import settings
from app.core import body_images
from app.core.uuid7 import new_id

FALLBACK_BETA = "server-side-fallback-2026-07-01"
CLEAR_AT_BETA = "mid-conversation-system-clear-at-2026-08-21"
THINKING_BINDING_BETA = "thinking-binding-controls-2026-08-01"

RouteName = Literal[
    "chat_free",
    "chat_pro",
    "onboarding",
    "summary",
    "classifier",
    "review_weekly",
    "review_block",
    "checkin",
]
Effort = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class RouteSpec:
    setting: str  # the settings attribute holding the model id
    effort: Effort
    max_tokens: int
    fallbacks: bool  # server-side refusal fallback (C13): Sonnet and Opus only
    chat: bool  # a streamed conversation with a turn-scoped live context
    feature: str  # ops.ai_usage_event.feature


# prd/05 §2.
ROUTES: dict[RouteName, RouteSpec] = {
    "chat_free": RouteSpec("coach_model_free", "low", 1500, False, True, "coach_message"),
    "chat_pro": RouteSpec("coach_model_pro", "low", 1500, True, True, "coach_message"),
    "onboarding": RouteSpec("coach_model_onboarding", "low", 1200, True, True, "onboarding"),
    "summary": RouteSpec("coach_model_summary", "low", 1500, False, False, "coach_summary"),
    "classifier": RouteSpec(
        "coach_model_classifier", "low", 200, False, False, "safety_classifier"
    ),
    "review_weekly": RouteSpec(
        "coach_model_review_weekly", "medium", 2000, True, False, "weekly_review"
    ),
    "review_block": RouteSpec(
        "coach_model_review_block", "high", 16000, True, False, "block_review"
    ),
    "checkin": RouteSpec("coach_model_checkin", "low", 200, False, False, "checkin_text"),
}


@dataclass(frozen=True)
class Route:
    name: RouteName
    model: str
    effort: Effort
    max_tokens: int
    fallbacks: bool
    chat: bool
    feature: str


def route(name: RouteName) -> Route:
    spec = ROUTES[name]
    return Route(
        name=name,
        model=getattr(settings, spec.setting),
        effort=spec.effort,
        max_tokens=spec.max_tokens,
        fallbacks=spec.fallbacks,
        chat=spec.chat,
        feature=spec.feature,
    )


def chat_route(tier: str) -> Route:
    """Free chat on Haiku; Pro and trial on Sonnet (C1)."""
    return route("chat_free" if tier == "free" else "chat_pro")


def static_system(text_: str) -> list[dict[str, Any]]:
    """The system prompt as cache breakpoint 1. It's byte-identical for every user (C4)."""
    return [{"type": "text", "text": text_, "cache_control": {"type": "ephemeral"}}]


def request_params(
    r: Route,
    *,
    system: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Keyword arguments for `client.beta.messages.stream/create/parse` on route `r`.

    PR-6: the coach is text only. A body photo anywhere in the request, or any image or
    document block at all, is refused here, before a request exists to send."""
    body_images.refuse_in((system, messages, tools), "coach")
    for message in messages:
        content = message.get("content")
        if isinstance(content, list) and any(
            isinstance(b, dict) and b.get("type") in ("image", "document") for b in content
        ):
            raise body_images.BodyImageRefused("coach: requests carry text only")
    thinking: dict[str, Any] = {"type": "adaptive"}
    betas: list[str] = []
    params: dict[str, Any] = {
        "model": r.model,
        "max_tokens": r.max_tokens,
        "output_config": {"effort": r.effort},
        "thinking": thinking,
        "system": system,
        "messages": messages,
        # Top-level automatic caching moves the second breakpoint along the user's tail.
        "cache_control": {"type": "ephemeral"},
    }
    if tools:
        params["tools"] = tools
    if r.fallbacks:
        betas.append(FALLBACK_BETA)
        params["fallbacks"] = "default"
    if r.chat and settings.coach_beta_clear_at:
        betas.append(CLEAR_AT_BETA)
    if settings.coach_thinking_binding_error:
        betas.append(THINKING_BINDING_BETA)
        thinking["block_binding"] = {"prefix_mismatch_behavior": "error"}
    if betas:
        params["betas"] = betas
    return params


# ---- cost (prd/05 §13.1; re-check the live pricing page before budgeting, 13 §1) ----


@dataclass(frozen=True)
class Price:
    """USD per million tokens. Cache writes (5 min) are 1.25× input."""

    input: float
    output: float
    cache_read: float

    @property
    def cache_write(self) -> float:
        return self.input * 1.25


# Haiku 5.5's price is for prompts up to 100K tokens; the coach's stay far below that
# (§4.5 rolls an epoch over at 14,000 tokens of per-user content).
PRICES: dict[str, Price] = {
    "claude-haiku-5-5": Price(0.10, 0.50, 0.01),
    "claude-sonnet-5-5": Price(2.00, 10.00, 0.20),
    "claude-opus-5-5": Price(4.00, 20.00, 0.20),
    "claude-opus-5": Price(5.00, 25.00, 0.50),
    "claude-fable-5-1": Price(10.00, 50.00, 0.25),
}
# An unknown model (a fallback we haven't priced yet) is charged at the dearest known rate,
# so the daily cost cap (§13.3) errs on the safe side.
UNKNOWN_PRICE = Price(10.00, 50.00, 1.00)


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @classmethod
    def of(cls, usage: Any) -> Usage:
        """From an SDK `usage` object (fields may be None)."""
        return cls(
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
            cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
        )

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )

    @property
    def prompt_tokens(self) -> int:
        """Everything the model read: uncached, cache reads and cache writes."""
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens


def cost_micro_usd(model: str, usage: Usage, *, batch: bool = False) -> int:
    p = PRICES.get(model, UNKNOWN_PRICE)
    usd_per_million = (
        usage.input_tokens * p.input
        + usage.output_tokens * p.output
        + usage.cache_read_tokens * p.cache_read
        + usage.cache_write_tokens * p.cache_write
    )
    # tokens × USD/MTok = micro-USD; Batch halves every rate (05 §13.1).
    return round(usd_per_million * (0.5 if batch else 1.0))


Outcome = Literal["ok", "refusal", "error", "timeout"]

USAGE_EVENT = text("""
    INSERT INTO ops.ai_usage_event (created_at, id, user_id, tier, feature, model, input_tokens,
        cached_input_tokens, cache_write_tokens, output_tokens, cost_micro_usd, latency_ms, outcome)
    VALUES (now(), :id, :u, :tier, :feature, :model, :input, :cached, :written, :output,
            :cost, :latency, :outcome)
    """)


def record_usage(
    conn: Connection,
    *,
    user_id: uuid.UUID | None,
    tier: str,
    feature: str,
    model: str,
    usage: Usage,
    latency_ms: int,
    outcome: Outcome,
    batch: bool = False,
) -> int:
    """One `ops.ai_usage_event` row (C12). Returns the cost in micro-USD."""
    cost = cost_micro_usd(model, usage, batch=batch)
    conn.execute(
        USAGE_EVENT,
        {
            "id": new_id(),
            "u": user_id,
            "tier": tier,
            "feature": feature,
            "model": model,
            "input": usage.input_tokens,
            "cached": usage.cache_read_tokens,
            "written": usage.cache_write_tokens,
            "output": usage.output_tokens,
            "cost": cost,
            "latency": latency_ms,
            "outcome": outcome,
        },
    )
    return cost


def client() -> Any:
    """The SDK client for the coach: no SDK retries (§15 retries once itself), the §14 limit."""
    import anthropic

    return anthropic.Anthropic(
        api_key=settings.anthropic_api_key, max_retries=0, timeout=settings.coach_timeout_s
    )


def elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
