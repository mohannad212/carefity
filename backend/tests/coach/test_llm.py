"""prd/05 §2, §13.1, C1, C12-C14: routing, request parameters and cost."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.coach import llm
from app.coach.llm import Usage, chat_route, cost_micro_usd, request_params, route
from app.config import settings

SYSTEM = llm.static_system("You are the coach.")
MESSAGES = [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]


def test_routes_follow_the_spec_table() -> None:
    assert chat_route("free").model == "claude-haiku-5-5"
    assert chat_route("pro").model == "claude-sonnet-5-5"
    assert chat_route("trial").model == "claude-sonnet-5-5"
    assert route("onboarding").model == "claude-sonnet-5-5"
    assert route("review_block").model == "claude-opus-5-5"
    assert route("review_block").effort == "high"
    assert route("review_weekly").effort == "medium"
    assert route("chat_free").max_tokens == 1500
    assert route("onboarding").max_tokens == 1200


def test_a_route_reads_its_model_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "coach_model_free", "claude-test-model")
    assert chat_route("free").model == "claude-test-model"


def test_params_have_adaptive_thinking_effort_and_caching_and_no_sampling() -> None:
    p = request_params(chat_route("free"), system=SYSTEM, messages=MESSAGES)
    assert p["thinking"] == {"type": "adaptive"}
    assert p["output_config"] == {"effort": "low"}
    assert p["cache_control"] == {"type": "ephemeral"}
    assert p["system"][0]["cache_control"] == {"type": "ephemeral"}
    for forbidden in ("temperature", "top_p", "top_k", "tool_choice"):  # C14
        assert forbidden not in p


def test_haiku_has_no_server_side_fallback_but_sonnet_and_opus_do() -> None:
    free = request_params(chat_route("free"), system=SYSTEM, messages=MESSAGES)
    assert "fallbacks" not in free
    assert llm.FALLBACK_BETA not in free.get("betas", [])
    for name in ("chat_pro", "onboarding", "review_weekly", "review_block"):
        p = request_params(route(name), system=SYSTEM, messages=MESSAGES)  # type: ignore[arg-type]
        assert p["fallbacks"] == "default"
        assert llm.FALLBACK_BETA in p["betas"]


def test_the_clear_at_beta_is_sent_on_chat_routes_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "coach_beta_clear_at", True)
    assert (
        llm.CLEAR_AT_BETA
        in request_params(chat_route("free"), system=SYSTEM, messages=MESSAGES)["betas"]
    )
    assert llm.CLEAR_AT_BETA not in request_params(
        route("summary"), system=SYSTEM, messages=MESSAGES
    ).get("betas", [])
    monkeypatch.setattr(settings, "coach_beta_clear_at", False)
    assert "betas" not in request_params(chat_route("free"), system=SYSTEM, messages=MESSAGES)


def test_thinking_binding_errors_when_switched_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "coach_thinking_binding_error", True)
    p = request_params(chat_route("pro"), system=SYSTEM, messages=MESSAGES)
    assert llm.THINKING_BINDING_BETA in p["betas"]
    assert p["thinking"]["block_binding"] == {"prefix_mismatch_behavior": "error"}


def test_tools_are_sent_only_when_given() -> None:
    assert "tools" not in request_params(chat_route("free"), system=SYSTEM, messages=MESSAGES)
    tools = [{"name": "get_today", "input_schema": {"type": "object"}}]
    p = request_params(chat_route("free"), system=SYSTEM, messages=MESSAGES, tools=tools)
    assert p["tools"] == tools


def test_cost_uses_the_price_table() -> None:
    # 1M of each at Sonnet: 2 + 10 + 0.20 + 2.50 = $14.70.
    usage = Usage(1_000_000, 1_000_000, 1_000_000, 1_000_000)
    assert cost_micro_usd("claude-sonnet-5-5", usage) == 14_700_000
    assert cost_micro_usd("claude-sonnet-5-5", usage, batch=True) == 7_350_000


def test_a_typical_free_message_costs_about_a_twentieth_of_a_cent() -> None:
    # §13.2: 4,000 static + 8,000 per-user tokens read from cache, 500 new, 450 out: the spec
    # rounds it to ≈ $0.0005; exactly it's $0.000395.
    usage = Usage(input_tokens=500, output_tokens=450, cache_read_tokens=12_000)
    assert cost_micro_usd("claude-haiku-5-5", usage) == 395


def test_an_unknown_model_is_charged_at_the_dearest_rate() -> None:
    usage = Usage(1000, 1000)
    assert cost_micro_usd("claude-future-9", usage) >= cost_micro_usd("claude-fable-5-1", usage)


def test_usage_reads_sdk_objects_with_missing_fields() -> None:
    sdk = SimpleNamespace(
        input_tokens=10,
        output_tokens=5,
        cache_read_input_tokens=None,
        cache_creation_input_tokens=3,
    )
    u = Usage.of(sdk)
    assert (u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_write_tokens) == (
        10,
        5,
        0,
        3,
    )
    assert u.prompt_tokens == 13
    assert (u + u).output_tokens == 10
