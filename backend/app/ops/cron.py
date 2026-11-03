"""
app/ops/cron.py
===============

WHY THIS FILE EXISTS
--------------------
Every scheduled job writes its result as an `ops.job` row with `kind = 'cron:<name>'`
(prd/11 §6), so one query shows whether each cron ran, how long it took and what it did, and
an alert fires when a daily one hasn't succeeded in 26 hours.

HOW IT WORKS
------------
`run_cron` runs the job's function in one transaction and inserts its `succeeded` row in that
same transaction, so the row exists exactly when the work committed. A failure rolls the
work back and records a `failed` row with the error in a transaction of its own.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import Connection, text

from app.core.uuid7 import new_id
from app.db.session import WORKER_ROLE, Database

logger = logging.getLogger(__name__)

RECORD = text("""
    INSERT INTO ops.job (id, kind, payload, status, attempts, created_at, run_at, finished_at,
                         result, last_error)
    VALUES (:id, :kind, '{}'::jsonb, :status, 1, :started, :started, clock_timestamp(),
            CAST(:result AS jsonb), :error)
    """)
NOW = text("SELECT clock_timestamp()")


def run_cron(
    db: Database, name: str, work: Callable[[Connection], dict[str, Any]]
) -> dict[str, Any]:
    """Run `work` and record a `cron:<name>` row; re-raises after recording a failure."""
    with db.transaction(role=WORKER_ROLE) as conn:
        started = conn.execute(NOW).scalar_one()
    try:
        with db.transaction(role=WORKER_ROLE) as conn:
            result = work(conn)
            conn.execute(RECORD, _row(name, "succeeded", started, result, None))
    except Exception as exc:
        logger.exception("cron %s failed", name)
        with db.transaction(role=WORKER_ROLE) as conn:
            error = f"{type(exc).__name__}: {exc}"[:2000]
            conn.execute(RECORD, _row(name, "failed", started, None, error))
        raise
    return result


def _row(name: str, status: str, started: Any, result: Any, error: str | None) -> dict[str, Any]:
    return {
        "id": new_id(),
        "kind": f"cron:{name}",
        "status": status,
        "started": started,
        "result": None if result is None else json.dumps(result, default=str),
        "error": error,
    }
