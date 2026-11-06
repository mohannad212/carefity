"""
app/coach/epochs.py
===================

WHY THIS FILE EXISTS
--------------------
Current Claude models check that every earlier message, the system prompt and the tools are
unchanged since each replayed thinking block was produced; an edited history is a `400`
(prd/05 §4.2). So the coach's model transcript is append-only and replayed byte for byte, and
the only way to shorten it is to start a new **epoch** from a summary (§4.5). This file owns
both: storing and replaying turns exactly, and deciding when an epoch ends.

HOW IT WORKS
------------
- **One serialiser.** Assistant content comes from the SDK's response blocks through
  `block.model_dump(mode="json", exclude_none=True)`; our own turns are plain dicts built in
  a fixed key order. Both are written with `dumps()` (`separators=(",", ":")`,
  `ensure_ascii=False`). Every store goes through that path, so the bytes are stable.
- **What a row holds.** `coach.api_turn.content` (text, never jsonb, `01 §8.5`) is the
  canonical JSON of the whole message except `role`: `{"content": [...]}`, or for a
  turn-scoped system message `{"content": "...", "clear_at": "next_user_message"}`. Keeping
  the message-level fields with the content means a cleared live context is replayed exactly
  as it was sent, which the API requires (it stays in place after it's cleared).
- **Replay** is `{"role": row.role, **json.loads(row.content)}` in `seq` order (Q35), handed
  to the SDK unchanged. Thinking blocks are never removed, whatever the model (§4.2.3).
- **Rollover (§4.5)** happens when the last request's per-user prompt passed 14,000 tokens,
  the epoch is older than 14 days, `prompt_version` changed, or a prefix mismatch was seen.
  Past 11,000 tokens the summary job is due, so the summary is usually ready by then.
- **Epoch 0 is onboarding** (§9). The coach's first epoch is 1.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import Connection, text

from app.core.uuid7 import new_id
from app.db.queries.coach import epoch_transcript

ROLLOVER_TOKENS = 14_000
WAIT_LIMIT_TOKENS = 18_000  # past this, a rollover stops waiting for the summary job
SUMMARISE_AT_TOKENS = 11_000
MAX_EPOCH_AGE = timedelta(days=14)
ONBOARDING_EPOCH = 0

Role = Literal["user", "assistant", "system"]
RolloverReason = Literal["first", "prefix_mismatch", "prompt_version", "tokens", "age"]


def dumps(value: Any) -> str:
    """The one serialiser for everything stored in `coach.api_turn` (§4.2.2)."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def block_dict(block: Any) -> dict[str, Any]:
    """An SDK content block (or a dict already in wire shape) as a plain dict."""
    if isinstance(block, dict):
        return block
    dumped: dict[str, Any] = block.model_dump(mode="json", exclude_none=True)
    return dumped


@dataclass(frozen=True)
class Turn:
    """One message of the model transcript, exactly as it will be sent."""

    role: Role
    body: str  # canonical JSON of the message without `role`

    def message(self) -> dict[str, Any]:
        return {"role": self.role, **json.loads(self.body)}


def user_turn(blocks: list[dict[str, Any]]) -> Turn:
    return Turn("user", dumps({"content": blocks}))


def text_block(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value}


def assistant_turn(content: list[Any]) -> Turn:
    """The model's reply, from the response's content blocks, unchanged (§4.2.2)."""
    return Turn("assistant", dumps({"content": [block_dict(b) for b in content]}))


def system_turn(value: str, *, clear_at_next_user: bool = False) -> Turn:
    """A mid-conversation system message; turn-scoped when `clear_at_next_user` (C6)."""
    body: dict[str, Any] = {"content": value}
    if clear_at_next_user:
        body["clear_at"] = "next_user_message"
    return Turn("system", dumps(body))


def tool_results_turn(results: list[dict[str, Any]]) -> Turn:
    """Every tool result of one round in a single user turn (parallel calls, §3)."""
    return Turn("user", dumps({"content": results}))


def replay(rows: list[Any]) -> list[dict[str, Any]]:
    """Q35 rows (seq, role, content) → the `messages` list, byte for byte as stored."""
    return [Turn(r.role, r.content).message() for r in rows]


# ---- the epoch state (coach.context_state) ----


@dataclass
class EpochState:
    epoch_no: int
    started_at: datetime | None
    prompt_version: str | None
    next_seq: int
    prompt_tokens: int
    context_hashes: dict[str, str] = field(default_factory=dict)
    summary: str = ""
    summary_through: datetime | None = None

    @property
    def summary_due(self) -> bool:
        return self.prompt_tokens > SUMMARISE_AT_TOKENS

    @property
    def summary_ready(self) -> bool:
        """The stored summary already covers this epoch (it was written after it started)."""
        return (
            self.started_at is not None
            and self.summary_through is not None
            and self.summary_through >= self.started_at
        )


def rollover_reason(
    state: EpochState, *, now: datetime, prompt_version: str, prefix_mismatch: bool = False
) -> RolloverReason | None:
    """Why the next message must open a new epoch (§4.5), or None to continue this one."""
    if state.epoch_no == ONBOARDING_EPOCH or state.started_at is None:
        return "first"
    if prefix_mismatch:
        return "prefix_mismatch"
    if state.prompt_version != prompt_version:
        return "prompt_version"
    if state.prompt_tokens > ROLLOVER_TOKENS:
        return "tokens"
    if now - state.started_at > MAX_EPOCH_AGE:
        return "age"
    return None


def can_wait(state: EpochState, now: datetime) -> bool:
    """Whether a size or age rollover may wait one more message for the summary (§4.5)."""
    if state.started_at is None:
        return False
    return (
        state.prompt_tokens <= WAIT_LIMIT_TOKENS
        and now - state.started_at <= MAX_EPOCH_AGE + timedelta(days=1)
    )


ENSURE_STATE = text("""
    INSERT INTO coach.context_state (user_id) VALUES (:u) ON CONFLICT (user_id) DO NOTHING
    """)
LOAD_STATE = text("""
    SELECT epoch_no, epoch_started_at, epoch_prompt_version, epoch_next_seq,
           epoch_prompt_tokens, context_hashes, summary, summary_through
      FROM coach.context_state WHERE user_id = :u
    """)
OPEN_EPOCH = text("""
    UPDATE coach.context_state
       SET epoch_no = epoch_no + 1, epoch_started_at = :now, epoch_prompt_version = :version,
           epoch_next_seq = 0, epoch_prompt_tokens = 0, context_hashes = '{}'::jsonb
     WHERE user_id = :u
    RETURNING epoch_no
    """)
INSERT_TURN = text("""
    INSERT INTO coach.api_turn (user_id, created_at, id, epoch_no, seq, role, content, message_id)
    VALUES (:u, :at, :id, :epoch, :seq, :role, :content, :message_id)
    """)
ADVANCE = text("""
    UPDATE coach.context_state SET epoch_next_seq = :next WHERE user_id = :u
    """)
SET_TOKENS = text("""
    UPDATE coach.context_state SET epoch_prompt_tokens = :tokens WHERE user_id = :u
    """)
SET_SUMMARY = text("""
    UPDATE coach.context_state
       SET summary = :summary, summary_through = :through, summary_model = :model
     WHERE user_id = :u
    """)
SET_HASHES = text("""
    UPDATE coach.context_state SET context_hashes = CAST(:hashes AS jsonb) WHERE user_id = :u
    """)


def load_state(conn: Connection, user_id: uuid.UUID) -> EpochState:
    conn.execute(ENSURE_STATE, {"u": user_id})
    r = conn.execute(LOAD_STATE, {"u": user_id}).one()
    return EpochState(
        epoch_no=r.epoch_no,
        started_at=r.epoch_started_at,
        prompt_version=r.epoch_prompt_version,
        next_seq=r.epoch_next_seq,
        prompt_tokens=r.epoch_prompt_tokens,
        context_hashes=dict(r.context_hashes or {}),
        summary=r.summary,
        summary_through=r.summary_through,
    )


def open_epoch(
    conn: Connection, user_id: uuid.UUID, *, now: datetime, prompt_version: str
) -> EpochState:
    """Start the next epoch; the caller appends its context snapshot as turn 0 (§4.3)."""
    conn.execute(ENSURE_STATE, {"u": user_id})
    conn.execute(OPEN_EPOCH, {"u": user_id, "now": now, "version": prompt_version})
    return load_state(conn, user_id)


START_ONBOARDING = text("""
    UPDATE coach.context_state SET epoch_started_at = :now, epoch_prompt_version = :version
     WHERE user_id = :u AND epoch_no = 0 AND epoch_started_at IS NULL
    """)


def start_onboarding(
    conn: Connection, user_id: uuid.UUID, *, now: datetime, prompt_version: str
) -> EpochState:
    """Epoch 0 (onboarding, prd/05 §9) begins with its first message; it isn't numbered up."""
    conn.execute(ENSURE_STATE, {"u": user_id})
    conn.execute(START_ONBOARDING, {"u": user_id, "now": now, "version": prompt_version})
    return load_state(conn, user_id)


def append_turns(
    conn: Connection,
    user_id: uuid.UUID,
    state: EpochState,
    turns: list[Turn],
    *,
    at: datetime,
    message_id: uuid.UUID | None = None,
) -> None:
    """Append `turns` to the current epoch in order. Nothing earlier is ever touched."""
    if state.started_at is not None and at < state.started_at:
        at = state.started_at  # Q35 reads turns from the epoch's start onwards
    for turn in turns:
        conn.execute(
            INSERT_TURN,
            {
                "u": user_id,
                "at": at,
                "id": new_id(),
                "epoch": state.epoch_no,
                "seq": state.next_seq,
                "role": turn.role,
                "content": turn.body,
                "message_id": message_id,
            },
        )
        state.next_seq += 1
    conn.execute(ADVANCE, {"u": user_id, "next": state.next_seq})


def record_prompt_tokens(
    conn: Connection, user_id: uuid.UUID, state: EpochState, tokens: int
) -> None:
    """The last request's per-user prompt size, for the §4.5 rollover rule."""
    state.prompt_tokens = tokens
    conn.execute(SET_TOKENS, {"u": user_id, "tokens": tokens})


def save_hashes(
    conn: Connection, user_id: uuid.UUID, state: EpochState, hashes: dict[str, str]
) -> None:
    state.context_hashes = dict(hashes)
    conn.execute(SET_HASHES, {"u": user_id, "hashes": dumps(hashes)})


def write_summary(
    conn: Connection,
    user_id: uuid.UUID,
    state: EpochState,
    summary: str,
    *,
    through: datetime,
    model: str,
) -> None:
    """The summary the next epoch's snapshot carries (§4.5); `model` is `rules` without one."""
    state.summary, state.summary_through = summary, through
    conn.execute(
        SET_SUMMARY, {"u": user_id, "summary": summary, "through": through, "model": model}
    )


def load_messages(conn: Connection, user_id: uuid.UUID) -> list[dict[str, Any]]:
    """The current epoch's transcript as `messages`, ready to send (Q35)."""
    return replay(epoch_transcript(conn, user_id))
