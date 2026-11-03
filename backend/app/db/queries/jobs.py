"""
app/db/queries/jobs.py
======================

WHY THIS FILE EXISTS
--------------------
Postgres is the job queue (prd/01 §10.1, D12). Several workers poll `ops.job` at once, and
each job must run once per attempt, never twice in parallel. A worker that crashes
mid-job must not strand its jobs. These are the two queries that guarantee both.

HOW IT WORKS
------------
- **Q25, take ready jobs:** one `UPDATE ... WHERE id IN (SELECT ... FOR UPDATE SKIP LOCKED)`.
  A worker locks the rows it picks, and `SKIP LOCKED` makes every other worker step past
  them instead of waiting, so a row can be claimed by exactly one worker. `ix_job__ready`
  serves the inner select.
- **The reaper:** re-queues `running` jobs whose lock is older than the timeout (15 minutes
  by default). Delivery is at-least-once, so handlers must be idempotent.

Both run as `app_worker`, which has `BYPASSRLS` (jobs work across users).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, text

STALE_LOCK_AFTER = timedelta(minutes=15)

# Q25 (prd/01 §12.2).
TAKE_READY_JOBS = text("""
    UPDATE ops.job
       SET status = 'running', locked_by = :worker, locked_at = now(), attempts = attempts + 1
     WHERE id IN (SELECT id FROM ops.job
                   WHERE status = 'queued' AND run_at <= now()
                     AND (CAST(:kinds AS text[]) IS NULL OR kind = ANY(CAST(:kinds AS text[])))
                   ORDER BY run_at
                   LIMIT :batch
                   FOR UPDATE SKIP LOCKED)
    RETURNING id, kind, payload, user_id, attempts
    """)

REQUEUE_STALE_JOBS = text("""
    UPDATE ops.job
       SET status = 'queued', locked_by = NULL, locked_at = NULL, run_at = now()
     WHERE status = 'running' AND locked_at < now() - :stale_after
    RETURNING id
    """)


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    user_id: uuid.UUID | None
    attempts: int


def take_ready_jobs(
    conn: Connection, worker: str, batch: int, kinds: list[str] | None = None
) -> list[ClaimedJob]:
    """Claim up to `batch` due jobs for `worker`, only of `kinds` when given.

    A worker passes the kinds it has handlers for, so a job queued before its handler ships
    (an email kind, say) waits instead of failing until it's buried. Commit to release the
    row locks.
    """
    params = {"worker": worker, "batch": batch, "kinds": kinds}
    rows = conn.execute(TAKE_READY_JOBS, params).all()
    return [ClaimedJob(*row) for row in rows]


def requeue_stale_jobs(
    conn: Connection, stale_after: timedelta = STALE_LOCK_AFTER
) -> list[uuid.UUID]:
    """Put back jobs whose worker stopped holding them; returns their ids."""
    return list(conn.execute(REQUEUE_STALE_JOBS, {"stale_after": stale_after}).scalars())
