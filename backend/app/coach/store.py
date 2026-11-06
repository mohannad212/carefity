"""
app/coach/store.py
==================

The chat history, memory and feedback the user sees and manages (prd/02 §5.9, prd/05 §7):

- **History** pages by time: `before` goes back (Q10's index, newest first, returned oldest
  first), `after` fetches what's newer (the app's recovery after a disconnect).
- **Clearing the chat** deletes the visible messages, the model transcript and the rolling
  summary, and starts a fresh epoch at the next message. It **keeps** memory facts, injuries
  and food exclusions, and says how many, so the user isn't surprised (C9).
- **Memory** is listed and deleted by the user (C9). A delete removes the row (a GDPR erasure,
  not a soft delete).
- **Feedback** is one row per message and kind; a second "helpful" replaces the first.

A message's `created_at` is its UUIDv7's own time (`service.message_ids`), so a message is
found by id with its partition known.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, text

from app.core.problems import ApiError
from app.core.uuid7 import id_time, new_id

PAGE_MAX = 50

BEFORE = text("""
    SELECT created_at, id, role, content, tool_calls, status FROM coach.message
     WHERE user_id = :u AND created_at < :before
     ORDER BY created_at DESC, id DESC LIMIT :limit
    """)
AFTER = text("""
    SELECT created_at, id, role, content, tool_calls, status FROM coach.message
     WHERE user_id = :u AND created_at > :after
     ORDER BY created_at, id LIMIT :limit
    """)
ONE = text("""
    SELECT created_at, id, role FROM coach.message
     WHERE user_id = :u AND created_at = :at AND id = :id
    """)


def _iso(value: datetime) -> str:
    # UTC with a `Z`: a `+03:00` offset would turn into a space in the `before` query string.
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def message_out(r: Any) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "created_at": _iso(r.created_at),
        "role": r.role,
        "content": r.content,
        "status": r.status,
        "actions": list(r.tool_calls or []),
    }


def page(
    conn: Connection,
    user_id: uuid.UUID,
    *,
    before: datetime | None,
    after: datetime | None,
    limit: int,
    now: datetime,
) -> dict[str, Any]:
    limit = max(1, min(limit, PAGE_MAX))
    if after is not None:
        rows = list(conn.execute(AFTER, {"u": user_id, "after": after, "limit": limit + 1}))
        more = len(rows) > limit
        rows = rows[:limit]
        return {
            "messages": [message_out(r) for r in rows],
            "next_after": _iso(rows[-1].created_at) if more else None,
            "next_before": None,
        }
    rows = list(conn.execute(BEFORE, {"u": user_id, "before": before or now, "limit": limit + 1}))
    more = len(rows) > limit
    rows = list(reversed(rows[:limit]))
    return {
        "messages": [message_out(r) for r in rows],
        "next_before": _iso(rows[0].created_at) if more and rows else None,
        "next_after": None,
    }


COUNT = text("""
    SELECT (SELECT count(*) FROM coach.memory_fact
             WHERE user_id = :u AND superseded_at IS NULL) AS facts,
           (SELECT count(*) FROM coach.injury
             WHERE user_id = :u AND resolved_on IS NULL) AS injuries,
           (SELECT count(*) FROM coach.food_exclusion WHERE user_id = :u) AS exclusions
    """)
CLEAR_MESSAGES = text("DELETE FROM coach.message WHERE user_id = :u")
CLEAR_FEEDBACK = text("DELETE FROM coach.message_feedback WHERE user_id = :u")
CLEAR_TURNS = text("DELETE FROM coach.api_turn WHERE user_id = :u AND epoch_no > 0")
RESET_STATE = text("""
    UPDATE coach.context_state
       SET epoch_started_at = NULL, epoch_next_seq = 0, epoch_prompt_tokens = 0,
           context_hashes = '{}'::jsonb, summary = '', summary_through = NULL,
           summary_model = NULL
     WHERE user_id = :u
    """)
BUSY = text("""
    SELECT busy_until IS NOT NULL AND busy_until > now() FROM coach.context_state
     WHERE user_id = :u
    """)


def clear(conn: Connection, user_id: uuid.UUID) -> dict[str, Any]:
    """`DELETE /coach/messages`: the chat goes, what the coach must keep stays (§5.9)."""
    if conn.execute(BUSY, {"u": user_id}).scalar_one_or_none():
        raise ApiError("COACH_BUSY")
    deleted = conn.execute(CLEAR_MESSAGES, {"u": user_id}).rowcount
    conn.execute(CLEAR_FEEDBACK, {"u": user_id})
    conn.execute(CLEAR_TURNS, {"u": user_id})  # epoch 0 (onboarding) is kept
    conn.execute(RESET_STATE, {"u": user_id})
    kept = conn.execute(COUNT, {"u": user_id}).one()
    return {
        "deleted_messages": deleted,
        "kept": {
            "memory_facts": kept.facts,
            "injuries": kept.injuries,
            "food_exclusions": kept.exclusions,
        },
    }


FACTS = text("""
    SELECT id, kind, content, created_at FROM coach.memory_fact
     WHERE user_id = :u AND superseded_at IS NULL ORDER BY created_at
    """)
DELETE_FACT = text("DELETE FROM coach.memory_fact WHERE user_id = :u AND id = :id")


def memory(conn: Connection, user_id: uuid.UUID) -> list[dict[str, Any]]:
    return [
        {"id": str(r.id), "kind": r.kind, "content": r.content, "created_at": _iso(r.created_at)}
        for r in conn.execute(FACTS, {"u": user_id})
    ]


def forget(conn: Connection, user_id: uuid.UUID, fact_id: uuid.UUID) -> None:
    if conn.execute(DELETE_FACT, {"u": user_id, "id": fact_id}).rowcount != 1:
        raise ApiError("NOT_FOUND", details={"memory_id": str(fact_id)})


FEEDBACK = text("""
    INSERT INTO coach.message_feedback (user_id, id, message_created_at, message_id, kind,
                                        reason, note)
    VALUES (:u, :id, :at, :mid, :kind, :reason, :note)
    ON CONFLICT (user_id, message_id, kind)
    DO UPDATE SET reason = EXCLUDED.reason, note = EXCLUDED.note, created_at = now(),
                  reviewed_at = NULL
    """)
UNDO_OPPOSITE = text("""
    DELETE FROM coach.message_feedback
     WHERE user_id = :u AND message_id = :mid AND kind = :opposite
    """)


def feedback(
    conn: Connection,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    kind: str,
    reason: str | None,
    note: str | None,
) -> None:
    at = id_time(message_id)
    row = conn.execute(ONE, {"u": user_id, "at": at, "id": message_id}).one_or_none()
    if row is None or row.role != "assistant":
        raise ApiError("NOT_FOUND", details={"message_id": str(message_id)})
    opposite = {"helpful": "not_helpful", "not_helpful": "helpful"}.get(kind)
    if opposite:
        conn.execute(UNDO_OPPOSITE, {"u": user_id, "mid": message_id, "opposite": opposite})
    conn.execute(
        FEEDBACK,
        {"u": user_id, "id": new_id(), "at": at, "mid": message_id, "kind": kind,
         "reason": reason, "note": note},
    )  # fmt: skip
