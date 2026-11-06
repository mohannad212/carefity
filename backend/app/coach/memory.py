"""
app/coach/memory.py
===================

WHY THIS FILE EXISTS
--------------------
The coach keeps a short list of facts in the user's own words: preferences, schedule, goals,
history (prd/05 §7). Two writers add to it, the `remember` tool during a chat and the epoch
summary (§4.5) when a long conversation rolls over, and both must follow the same rules. This
file is the one place a fact is saved, so the rules can't drift apart.

HOW IT WORKS
------------
- **At most 50 active facts**, each under 500 characters (the column's CHECK backs it up).
  When the list is full, the oldest `other` fact is superseded (kept, marked
  `superseded_at`) to make room. With no `other` left, the save is refused as `full`.
- **Near-duplicates are dropped:** a new fact whose trigram similarity with an active fact is
  0.8 or more isn't saved again; the existing fact comes back instead.
- **One writer at a time per user:** a transaction-scoped advisory lock serialises saves, so
  two parallel saves can't both see 49 facts and make 51.
- Injuries, allergies and foods to avoid are **not** memory: they're structured rows the
  engine enforces (C8). Sensitive categories are filtered before a fact gets here (the summary
  drops them unless the user asked, `summary.py`).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import Connection, text

from app.core.uuid7 import new_id

MAX_FACTS = 50
MAX_CHARS = 500
DUPLICATE_SIMILARITY = 0.8
KINDS = ("preference", "schedule", "constraint", "goal", "history", "other")

Status = Literal["saved", "duplicate", "full"]

LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended('coach.memory:' || :u, 0))")
ACTIVE = text("""
    SELECT id, kind, content FROM coach.memory_fact
     WHERE user_id = :u AND superseded_at IS NULL ORDER BY created_at, id
    """)
NEAREST = text("""
    SELECT id, content, public.similarity(content, :content) AS score
      FROM coach.memory_fact
     WHERE user_id = :u AND superseded_at IS NULL
     ORDER BY score DESC LIMIT 1
    """)
SUPERSEDE = text("""
    UPDATE coach.memory_fact SET superseded_at = :at WHERE user_id = :u AND id = :id
    """)
INSERT = text("""
    INSERT INTO coach.memory_fact (user_id, id, kind, content, source_message_at)
    VALUES (:u, :id, :kind, :content, :source)
    """)


@dataclass(frozen=True)
class Saved:
    status: Status
    id: uuid.UUID | None  # the new fact, or the existing near-duplicate
    content: str
    replaced_id: uuid.UUID | None = None


def clean(content: str) -> str:
    """One line, single spaces, at most 500 characters."""
    return " ".join(content.split())[:MAX_CHARS]


def save_fact(
    conn: Connection,
    user_id: uuid.UUID,
    kind: str,
    content: str,
    *,
    now: datetime,
    source_message_at: datetime | None = None,
) -> Saved:
    """Save one fact under the §7 rules. Runs in the caller's transaction."""
    value = clean(content)
    if kind not in KINDS:
        kind = "other"
    conn.execute(LOCK, {"u": str(user_id)})
    nearest = conn.execute(NEAREST, {"u": user_id, "content": value}).one_or_none()
    if nearest is not None and nearest.score >= DUPLICATE_SIMILARITY:
        return Saved("duplicate", nearest.id, nearest.content)
    facts = list(conn.execute(ACTIVE, {"u": user_id}))
    replaced = None
    if len(facts) >= MAX_FACTS:
        oldest_other = next((f for f in facts if f.kind == "other"), None)
        if oldest_other is None:
            return Saved("full", None, value)
        conn.execute(SUPERSEDE, {"u": user_id, "id": oldest_other.id, "at": now})
        replaced = oldest_other.id
    fid = new_id()
    conn.execute(
        INSERT,
        {"u": user_id, "id": fid, "kind": kind, "content": value, "source": source_message_at},
    )
    return Saved("saved", fid, value, replaced)
