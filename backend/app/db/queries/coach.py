"""
app/db/queries/coach.py
=======================

WHY THIS FILE EXISTS
--------------------
Every coach reply starts by loading what the coach should remember: the latest messages and
the facts still in force (prd/05 §4). These two reads run on every chat turn, so they must
stay fast however long a user has been chatting.

HOW IT WORKS
------------
- **Q10, recent messages:** the primary key `(user_id, created_at, id)` is also the "latest
  messages" index. The query **always carries a time bound** (30 days by default), so
  Postgres prunes to the recent monthly partitions instead of touching every month since
  sign-up (prd/01 §8.4). The rows come back oldest first, ready for the prompt.
- **Q35, the current epoch's transcript:** `ix_api_turn__epoch` in `seq` order, with
  `created_at >= epoch_started_at` so only the partitions since the epoch began are read.
  `content` is returned exactly as stored and must be sent to the model unchanged.
- **Q11, active memory facts:** `ix_memory_fact__active` is partial (`superseded_at IS
  NULL`), so a superseded fact costs nothing to skip.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, Row, text

CONTEXT_WINDOW = timedelta(days=30)
CONTEXT_MESSAGES = 40

# Q10 (prd/01 §12.2).
Q10_RECENT_MESSAGES = text("""
    SELECT created_at, id, role, content, tool_calls, status FROM coach.message
     WHERE user_id = :user_id AND created_at > now() - :window
     ORDER BY created_at DESC, id DESC
     LIMIT :limit
    """)

# Q11 (prd/01 §12.2).
Q11_ACTIVE_FACTS = text("""
    SELECT id, kind, content, created_at FROM coach.memory_fact
     WHERE user_id = :user_id AND superseded_at IS NULL
     ORDER BY kind, created_at
    """)


def recent_messages(
    conn: Connection,
    user_id: uuid.UUID,
    limit: int = CONTEXT_MESSAGES,
    window: timedelta = CONTEXT_WINDOW,
) -> list[Row[Any]]:
    """Q10: the last `limit` messages within `window`, oldest first."""
    params = {"user_id": user_id, "window": window, "limit": limit}
    return list(reversed(conn.execute(Q10_RECENT_MESSAGES, params).all()))


def active_facts(conn: Connection, user_id: uuid.UUID) -> list[Row[Any]]:
    """Q11: the memory facts not yet superseded, grouped by kind."""
    return list(conn.execute(Q11_ACTIVE_FACTS, {"user_id": user_id}))


# Q35 (prd/01 §8.5, §12.2).
Q35_EPOCH_TRANSCRIPT = text("""
    SELECT t.seq, t.role, t.content
      FROM coach.api_turn t
      JOIN coach.context_state s ON s.user_id = t.user_id
     WHERE t.user_id = :user_id AND t.epoch_no = s.epoch_no
       AND t.created_at >= s.epoch_started_at
     ORDER BY t.seq
    """)


def epoch_transcript(conn: Connection, user_id: uuid.UUID) -> list[Row[Any]]:
    """Q35: the current epoch's model transcript in order, byte for byte as stored."""
    return list(conn.execute(Q35_EPOCH_TRANSCRIPT, {"user_id": user_id}))
