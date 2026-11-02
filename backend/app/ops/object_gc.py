"""
app/ops/object_gc.py
====================

WHY THIS FILE EXISTS
--------------------
A deleted row must never leave its file behind (prd/01 §10.2). The database triggers queue
every object key in `ops.object_gc` in the same transaction as the delete, cascades
included; this sweeper then deletes the files from storage and marks each key done.

HOW IT WORKS
------------
Pending keys are read, then deleted through a `Storage` with no transaction open. Deleting a
file that is already gone counts as done, so a retry is harmless. A failure bumps `attempts`,
and the key is retried on the next sweep.

`Storage` is an interface: the Cloudflare R2 client arrives with uploads in M3 (HANDOFF: the
R2 account and keys, prd/15 O6). Tests use an in-memory store.
"""

from __future__ import annotations

import logging
from typing import Protocol

from sqlalchemy import text

from app.db.session import WORKER_ROLE, Database

logger = logging.getLogger(__name__)

PENDING = text("""
    SELECT object_key FROM ops.object_gc
     WHERE done_at IS NULL
     ORDER BY enqueued_at
     LIMIT :batch
    """)


class Storage(Protocol):
    def delete(self, key: str) -> None:
        """Delete `key`; deleting a missing key must not raise."""


def sweep(db: Database, storage: Storage, batch: int = 500) -> tuple[int, int]:
    """Delete up to `batch` queued files; returns (deleted, failed).

    No transaction is held while storage is called (prd/01 §15.3): read the keys, then delete
    each file, then record each outcome in its own short transaction. Two sweepers may delete
    the same file twice, which is harmless because a missing file counts as deleted.
    """
    with db.transaction(role=WORKER_ROLE) as conn:
        keys = list(conn.execute(PENDING, {"batch": batch}).scalars())
    deleted = failed = 0
    for key in keys:
        try:
            storage.delete(key)
        except Exception:  # retried on the next sweep
            logger.exception("could not delete object %s", key)
            outcome = "UPDATE ops.object_gc SET attempts = attempts + 1 WHERE object_key = :k"
            failed += 1
        else:
            outcome = "UPDATE ops.object_gc SET done_at = now() WHERE object_key = :k"
            deleted += 1
        with db.transaction(role=WORKER_ROLE) as conn:
            conn.execute(text(outcome), {"k": key})
    return deleted, failed
