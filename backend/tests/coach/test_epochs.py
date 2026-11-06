"""prd/05 §4.2 (append-only, exact replay) and §4.5 (rollover)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from anthropic.types.beta import (
    BetaRedactedThinkingBlock,
    BetaTextBlock,
    BetaThinkingBlock,
    BetaToolUseBlock,
)

from app.coach import epochs
from app.coach.epochs import EpochState, Turn, rollover_reason
from app.coach.model import ClaudeCoachModel, ModelUnavailable, PrefixMismatch, is_prefix_mismatch

NOW = datetime(2026, 11, 4, 18, 0, tzinfo=UTC)
VERSION = "coach_system_v1:abc"


def _sdk_reply() -> list[object]:
    return [
        BetaThinkingBlock(type="thinking", thinking="", signature="EqQBCkYIBxgCKkB+sig=="),
        BetaTextBlock(type="text", text="Let me check your plan — «ça va» 💪"),
        BetaToolUseBlock(
            type="tool_use",
            id="toolu_01",
            name="get_plan",
            input={"week": "current", "include_exercises": True},
        ),
        BetaRedactedThinkingBlock(type="redacted_thinking", data="opaque=="),
    ]


def test_the_serialiser_is_compact_and_keeps_unicode() -> None:
    assert epochs.dumps({"a": "é", "b": [1, 2]}) == '{"a":"é","b":[1,2]}'


def test_an_assistant_turn_survives_a_store_and_replay_byte_for_byte() -> None:
    turn = epochs.assistant_turn(_sdk_reply())
    stored = turn.body  # what goes into coach.api_turn.content
    row = SimpleNamespace(seq=3, role="assistant", content=stored)
    [message] = epochs.replay([row])
    assert message["role"] == "assistant"
    # Serialised again from the replayed dicts: the same bytes.
    assert epochs.assistant_turn(message["content"]).body == stored
    # Round-tripped through the SDK's own models, as a new response would be: still the same.
    models = {
        "thinking": BetaThinkingBlock,
        "text": BetaTextBlock,
        "tool_use": BetaToolUseBlock,
        "redacted_thinking": BetaRedactedThinkingBlock,
    }
    again = [models[b["type"]].model_validate(b) for b in message["content"]]
    assert epochs.assistant_turn(again).body == stored


def test_thinking_blocks_are_kept_even_when_empty() -> None:
    blocks = json.loads(epochs.assistant_turn(_sdk_reply()).body)["content"]
    assert blocks[0] == {"type": "thinking", "thinking": "", "signature": "EqQBCkYIBxgCKkB+sig=="}
    assert blocks[3]["type"] == "redacted_thinking"


def test_a_turn_scoped_system_message_keeps_clear_at_when_replayed() -> None:
    live = epochs.system_turn("<live_context/>", clear_at_next_user=True)
    update = epochs.system_turn("<update/>")
    rows = [
        SimpleNamespace(seq=0, role="system", content=live.body),
        SimpleNamespace(seq=1, role="system", content=update.body),
    ]
    assert epochs.replay(rows) == [
        {"role": "system", "content": "<live_context/>", "clear_at": "next_user_message"},
        {"role": "system", "content": "<update/>"},
    ]


def test_user_and_tool_result_turns() -> None:
    assert epochs.user_turn([epochs.text_block("hi")]).message() == {
        "role": "user",
        "content": [{"type": "text", "text": "hi"}],
    }
    results = [
        {"type": "tool_result", "tool_use_id": "a", "content": "{}"},
        {"type": "tool_result", "tool_use_id": "b", "content": "{}", "is_error": True},
    ]
    assert epochs.tool_results_turn(results).message() == {"role": "user", "content": results}


def test_replay_keeps_the_stored_order() -> None:
    rows = [
        SimpleNamespace(seq=i, role=r, content=Turn(r, epochs.dumps({"content": str(i)})).body)  # type: ignore[arg-type]
        for i, r in enumerate(["user", "assistant", "user", "assistant"])
    ]
    assert [m["content"] for m in epochs.replay(rows)] == ["0", "1", "2", "3"]


def _state(**kw: object) -> EpochState:
    base: dict[str, object] = {
        "epoch_no": 3,
        "started_at": NOW - timedelta(days=2),
        "prompt_version": VERSION,
        "next_seq": 10,
        "prompt_tokens": 5_000,
    }
    base.update(kw)
    return EpochState(**base)  # type: ignore[arg-type]


def test_a_healthy_epoch_continues() -> None:
    assert rollover_reason(_state(), now=NOW, prompt_version=VERSION) is None


def test_each_rollover_condition() -> None:
    assert rollover_reason(_state(epoch_no=0), now=NOW, prompt_version=VERSION) == "first"
    assert rollover_reason(_state(started_at=None), now=NOW, prompt_version=VERSION) == "first"
    assert (
        rollover_reason(_state(), now=NOW, prompt_version=VERSION, prefix_mismatch=True)
        == "prefix_mismatch"
    )
    assert rollover_reason(_state(), now=NOW, prompt_version="coach_system_v2:x") == (
        "prompt_version"
    )
    assert rollover_reason(_state(prompt_tokens=14_001), now=NOW, prompt_version=VERSION) == (
        "tokens"
    )
    assert rollover_reason(_state(prompt_tokens=14_000), now=NOW, prompt_version=VERSION) is None
    old = _state(started_at=NOW - timedelta(days=14, minutes=1))
    assert rollover_reason(old, now=NOW, prompt_version=VERSION) == "age"


def test_the_summary_is_due_before_the_rollover() -> None:
    assert not _state(prompt_tokens=11_000).summary_due
    assert _state(prompt_tokens=11_001).summary_due


def test_the_summary_is_ready_only_once_written_for_this_epoch() -> None:
    started = NOW - timedelta(days=2)
    assert not _state().summary_ready
    assert not _state(summary_through=started - timedelta(microseconds=1)).summary_ready
    assert _state(summary_through=started).summary_ready


def test_a_rollover_may_wait_for_the_summary_only_so_long() -> None:
    assert epochs.can_wait(_state(prompt_tokens=18_000), NOW)
    assert not epochs.can_wait(_state(prompt_tokens=18_001), NOW)
    assert epochs.can_wait(_state(started_at=NOW - timedelta(days=15)), NOW)
    assert not epochs.can_wait(_state(started_at=NOW - timedelta(days=15, seconds=1)), NOW)
    assert not epochs.can_wait(_state(started_at=None), NOW)


# ---- the prefix-mismatch 400 (§4.2.5) ----


def _bad_request(message: str) -> anthropic.BadRequestError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(400, request=request)
    return anthropic.BadRequestError(message, response=response, body=None)


MISMATCH = (
    "messages.5.content.0: Invalid `signature` in `thinking` block. The block is bound to a "
    "different conversation. Remove the block, or set `thinking.block_binding."
    'prefix_mismatch_behavior` to "drop_block".'
)


class _Streams:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **params: object) -> object:
        raise self.exc


def test_mismatch_is_recognised_from_its_400_text() -> None:
    assert is_prefix_mismatch(_bad_request(MISMATCH))
    tampered = "messages.5.content.0: Invalid `signature` in `thinking` block."
    assert not is_prefix_mismatch(_bad_request(tampered))  # a bad signature isn't a mismatch
    assert not is_prefix_mismatch(RuntimeError(MISMATCH))  # not a 400


def test_mismatch_becomes_its_own_error_and_other_400s_do_not() -> None:
    params = {"model": "claude-haiku-5-5"}
    with pytest.raises(PrefixMismatch):
        ClaudeCoachModel(_Streams(_bad_request(MISMATCH))).run(params, lambda _: None)
    with pytest.raises(ModelUnavailable) as other:
        ClaudeCoachModel(_Streams(_bad_request("max_tokens: too large"))).run(
            params, lambda _: None
        )
    assert other.value.kind == "error"
