"""
app/ops/orphans.py
==================

WHY THIS FILE EXISTS
--------------------
The triggers make sure a deleted row's files are queued for deletion (prd/01 §10.2). The
opposite case needs a sweep: a file uploaded whose row was never committed (a crash between
storing and inserting). Every week, objects under the user prefix `u/` that are **older than
24 hours** and that **nothing refers to** are deleted (prd/01 §10.2, prd/11).

HOW IT WORKS
------------
An object is kept when any of these names it:
- a row: `body.photo` (photo and thumbnail), `body.inbody_result.source_object_key`,
  `ml.training_sample` (image and depth), `ml.recognition_event.image_object_key`;
- `ops.object_gc` (already queued: the object-cleanup cron deletes it);
- a queued or running job's `object_key` (an InBody sheet waiting for its job: its row comes
  later, and a worker outage must not cost the user their upload).

Only `u/` is swept: the catalogue's media and the model registry's artifacts live elsewhere
and are never user uploads. Keys are checked in batches of 500, each
lookup in its own short transaction; storage is called with no transaction open (prd/01
§15.3).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import text

from app.db.session import WORKER_ROLE, Database

PREFIX = "u/"
MIN_AGE = timedelta(hours=24)
BATCH = 500

UNREFERENCED = text("""
    SELECT k FROM unnest(CAST(:keys AS text[])) AS k
    WHERE NOT EXISTS (SELECT 1 FROM body.photo WHERE object_key = k OR thumb_object_key = k)
      AND NOT EXISTS (SELECT 1 FROM body.inbody_result WHERE source_object_key = k)
      AND NOT EXISTS (SELECT 1 FROM ml.training_sample WHERE object_key = k OR depth_object_key = k)
      AND NOT EXISTS (SELECT 1 FROM ml.recognition_event WHERE image_object_key = k)
      AND NOT EXISTS (SELECT 1 FROM ops.object_gc WHERE object_key = k)
      AND NOT EXISTS (SELECT 1 FROM ops.job WHERE status IN ('queued', 'running')
                                            AND payload ->> 'object_key' = k)
    """)


class ListableStorage(Protocol):
    def list(self, prefix: str) -> Iterator[tuple[str, datetime]]: ...

    def delete(self, key: str) -> None: ...


def _batches(storage: ListableStorage, cutoff: datetime) -> Iterator[list[str]]:
    batch: list[str] = []
    for key, modified in storage.list(PREFIX):
        if modified < cutoff:
            batch.append(key)
            if len(batch) == BATCH:
                yield batch
                batch = []
    if batch:
        yield batch


def sweep(db: Database, storage: ListableStorage, now: datetime | None = None
          ) -> dict[str, Any]:  # fmt: skip
    """Delete unreferenced user objects older than 24 hours, as app_worker (BYPASSRLS)."""
    cutoff = (now or datetime.now(UTC)) - MIN_AGE
    seen = deleted = 0
    for keys in _batches(storage, cutoff):
        seen += len(keys)
        with db.transaction(role=WORKER_ROLE) as conn:
            orphans = list(conn.execute(UNREFERENCED, {"keys": keys}).scalars())
        for key in orphans:
            storage.delete(key)
            deleted += 1
    return {"old_objects": seen, "deleted": deleted}
