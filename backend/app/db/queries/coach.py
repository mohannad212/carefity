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
