"""
app/worker.py
=============

WHY THIS FILE EXISTS
--------------------
Long or external work never runs inside a request (prd/02 A4): account deletion, emails,
third-party clean-up. The API queues a row in `ops.job`; this worker claims rows and runs them
(prd/01 §10.1, prd/11 §2: `python -m app.worker`).

HOW IT WORKS
------------
- **Claim** with Q25 (`FOR UPDATE SKIP LOCKED`) in one short transaction, so parallel workers
  never take the same job. The handler then runs **outside** that transaction: a handler may
  call Apple or storage, and no lock or pooled connection is held across a network call
  (prd/01 §15.3).
- **Success** marks the job `succeeded`. **Failure** puts it back with exponential backoff and
  random jitter (30 s doubling, capped at an hour), or marks it `dead` after `max_attempts`.
  A dead job is what the alert watches.
- **A final answer that is a failure** (an InBody sheet that isn't one) raises `JobFailed`:
  the job ends `failed` at once, with no retry, and its `{code, message}` goes in `result`, so
  `GET /v1/jobs/{id}` can tell the app why (prd/02 §5.11, `INBODY_UNREADABLE`).
- Delivery is at-least-once (the reaper re-queues a crashed worker's jobs), so every handler
  must be idempotent.
"""

from __future__ import annotations

import logging
import random
import socket
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import text

from app.db.queries.jobs import ClaimedJob, take_ready_jobs
from app.db.session import WORKER_ROLE, Database

logger = logging.getLogger(__name__)

Handler = Callable[["WorkerContext", ClaimedJob], None]
BASE_BACKOFF = timedelta(seconds=30)
MAX_BACKOFF = timedelta(hours=1)

FINISH = text("""
    UPDATE ops.job SET status = 'succeeded', finished_at = now(), locked_by = NULL,
                       locked_at = NULL, last_error = NULL
     WHERE id = :id
    """)

FAIL = text("""
    UPDATE ops.job SET status = 'failed', finished_at = now(), locked_by = NULL,
                       locked_at = NULL, last_error = :code,
                       result = jsonb_build_object('error', jsonb_build_object(
                           'code', CAST(:code AS text), 'message', CAST(:message AS text)))
     WHERE id = :id
    """)

RETRY_OR_BURY = text("""
    UPDATE ops.job
       SET status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'queued' END,
           run_at = now() + :backoff, locked_by = NULL, locked_at = NULL,
           last_error = left(:error, 2000),
           finished_at = CASE WHEN attempts >= max_attempts THEN now() END
     WHERE id = :id
    RETURNING status
    """)


class JobFailed(Exception):
    """A handler's final, expected failure: no retry; `code` is shown to the user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(code)
        self.code = code
        self.message = message


@dataclass
class WorkerContext:
    """What handlers need: the database (worker role) and the external clients."""

    db: Database
    clients: dict[str, Any] = field(default_factory=dict)


def backoff(attempts: int, rng: random.Random | None = None) -> timedelta:
    base = min(BASE_BACKOFF * 2 ** max(attempts - 1, 0), MAX_BACKOFF)
    jitter = (rng or random).uniform(0.5, 1.0)
    return timedelta(seconds=base.total_seconds() * jitter)


def run_once(
    ctx: WorkerContext, handlers: dict[str, Handler], batch: int = 10, worker: str | None = None
) -> dict[str, int]:
    """Claim up to `batch` due jobs and run them; returns counts by outcome."""
    worker = worker or f"{socket.gethostname()}:{uuid.uuid4().hex[:6]}"
    with ctx.db.transaction(role=WORKER_ROLE) as conn:
        jobs = take_ready_jobs(conn, worker=worker, batch=batch, kinds=sorted(handlers))
    outcome = {"succeeded": 0, "retried": 0, "dead": 0, "failed": 0}
    for job in jobs:
        try:
            handlers[job.kind](ctx, job)
        except JobFailed as failed:
            with ctx.db.transaction(role=WORKER_ROLE) as conn:
                conn.execute(FAIL, {"id": job.id, "code": failed.code, "message": failed.message})
            outcome["failed"] += 1
            continue
        except Exception as exc:  # recorded on the job; the loop keeps going
            logger.exception("job %s (%s) failed on attempt %s", job.id, job.kind, job.attempts)
            with ctx.db.transaction(role=WORKER_ROLE) as conn:
                status = conn.execute(
                    RETRY_OR_BURY,
                    {"id": job.id, "error": repr(exc), "backoff": backoff(job.attempts)},
                ).scalar()
            outcome["dead" if status == "dead" else "retried"] += 1
            continue
        with ctx.db.transaction(role=WORKER_ROLE) as conn:
            conn.execute(FINISH, {"id": job.id})
        outcome["succeeded"] += 1
    return outcome


if __name__ == "__main__":  # pragma: no cover
    from app.jobs import main

    main()
