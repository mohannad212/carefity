"""
app/db/queries/sync.py
======================

WHY THIS FILE EXISTS
--------------------
Meals, workouts and weights can be logged offline, and a user can have two phones (prd/01
§10.8, prd/02). Each phone pulls what changed since its last pull, deletions included.

HOW IT WORKS
------------
**Q30, the sync pull,** reads the three parent tables by `updated_at` (`ix_meal__user_updated`,
`ix_workout__user_updated`, `ix_weight_entry__user_updated`) and the tombstones by
`deleted_at`. Items and sets travel with their parent, whose `updated_at` moves whenever a
child changes.

The pull starts **2 minutes before the cursor**. `updated_at` is set when a write happens, not
when its transaction commits, so a slow transaction can commit after the phone's last pull
while carrying an `updated_at` from before it. The overlap catches that change on the next
pull (DB-15). The phone merges by `id` and `row_version`, so seeing a row twice is harmless.

The new cursor is the database time at the start of the pull, never the newest `updated_at`
returned, so a change committed during the pull isn't skipped.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Row, text

OVERLAP = timedelta(minutes=2)

Q30_MEALS = text("""
    SELECT id, updated_at, row_version FROM nutrition.meal
     WHERE user_id = :user_id AND updated_at > :since
    """)
Q30_WORKOUTS = text("""
    SELECT id, updated_at, row_version FROM training.workout
     WHERE user_id = :user_id AND updated_at > :since
    """)
Q30_WEIGHTS = text("""
    SELECT id, updated_at FROM body.weight_entry
     WHERE user_id = :user_id AND updated_at > :since
    """)
Q30_TOMBSTONES = text("""
    SELECT entity, entity_id, deleted_at FROM ops.sync_tombstone
     WHERE user_id = :user_id AND deleted_at > :since
    """)
STATEMENT_TIME = text("SELECT statement_timestamp()")


@dataclass
class SyncChanges:
    cursor: datetime
    meals: list[Row[Any]] = field(default_factory=list)
    workouts: list[Row[Any]] = field(default_factory=list)
    weights: list[Row[Any]] = field(default_factory=list)
    tombstones: list[Row[Any]] = field(default_factory=list)


def pull(conn: Connection, user_id: uuid.UUID, cursor: datetime | None) -> SyncChanges:
    """Q30: what changed since `cursor` (minus the overlap); None means a full sync."""
    started = conn.execute(STATEMENT_TIME).scalar_one()
    since = datetime.min.replace(tzinfo=started.tzinfo) if cursor is None else cursor - OVERLAP
    params = {"user_id": user_id, "since": since}
    return SyncChanges(
        cursor=started,
        meals=list(conn.execute(Q30_MEALS, params)),
        workouts=list(conn.execute(Q30_WORKOUTS, params)),
        weights=list(conn.execute(Q30_WEIGHTS, params)),
        tombstones=list(conn.execute(Q30_TOMBSTONES, params)),
    )
