"""
app/jobs.py
===========

WHY THIS FILE EXISTS
--------------------
The registry of job kinds the worker knows how to run, and the worker's main loop
(`python -m app.worker`, prd/11 §2). Kinds queued before their handler exists (the emails,
which M8 sends) stay queued until a release adds the handler.
"""

from __future__ import annotations

import logging
import time

import httpx

from app.body.inbody import service as inbody
from app.coach import batches as coach_batches
from app.coach import reviews as coach_reviews
from app.coach import summary as coach_summary
from app.config import settings
from app.core import sentry
from app.db.queries.jobs import requeue_stale_jobs
from app.db.session import WORKER_ROLE, Database
from app.engine import personalise
from app.identity import consent_cleanup, deletion
from app.identity.oauth import OAuthClient
from app.nutrition import barcode
from app.nutrition.off_live import OffClient
from app.storage import from_settings as storage_from_settings
from app.worker import Handler, WorkerContext, run_once

logger = logging.getLogger(__name__)

HANDLERS: dict[str, Handler] = {
    "delete_account": deletion.delete_account,
    "off_barcode_retry": barcode.retry_lookup,
    personalise.JOB_KIND: personalise.handle,
    coach_summary.JOB_KIND: coach_summary.handle,
    coach_batches.JOB_KIND: coach_reviews.handle,
    inbody.JOB_KIND: inbody.handle,
    consent_cleanup.JOB_KIND: consent_cleanup.handle,  # PR-7 (unhandled before M7 S5)
}
POLL_SECONDS = 1.0
REAP_EVERY_SECONDS = 60.0


def main() -> None:  # pragma: no cover - the long-running process
    sentry.init("worker")
    ctx = WorkerContext(
        Database.from_url(settings.database_url, role=WORKER_ROLE),
        clients={
            "oauth": OAuthClient(httpx.Client()),
            "off": OffClient(httpx.Client()),
            "storage": storage_from_settings(),
        },
    )
    last_reap = 0.0
    while True:
        if time.monotonic() - last_reap > REAP_EVERY_SECONDS:
            with ctx.db.transaction() as conn:
                if requeued := requeue_stale_jobs(conn):
                    logger.warning("re-queued %d jobs from a stopped worker", len(requeued))
            last_reap = time.monotonic()
        # Only kinds with a handler are claimed; the rest wait for the release that adds one.
        if not any(run_once(ctx, HANDLERS).values()):
            time.sleep(POLL_SECONDS)
