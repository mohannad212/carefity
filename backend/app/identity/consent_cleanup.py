"""
app/identity/consent_cleanup.py
===============================

WHY THIS FILE EXISTS
--------------------
Withdrawing a consent that holds data has to delete that data (prd/02 §5.2, prd/07 §4.8,
prd/12, PR-7). `PUT /v1/me/consents/{purpose}` with `granted: false` and `confirm_delete`
queues a `delete_consented_data` job; this is its handler. Before S5 nothing handled it, so a
withdrawal deleted nothing.

HOW IT WORKS
------------
- **`body_photos_store`:** every `body.photo` row goes; the check-in rows **stay, with their
  dates only**, so the history still shows when check-ins happened (§4.8). Each check-in is
  marked `capturing` again, since it no longer has its three photos.
- **`images_train`:** the user's `ml.training_sample` rows go, and every kept recognition
  photo is detached (`image_object_key` set to null): the recognition event's numbers stay
  for the model's evaluation, the picture doesn't.
- **The files** go through the triggers (`ops.object_gc`, prd/01 §10.2) in the same
  transaction, and the object-cleanup cron deletes them from storage.
- **Only what existed when the user withdrew** is deleted (rows created up to the job's own
  `created_at`): a user who withdraws and then opts in again before the job runs keeps the
  photos taken after opting in.
- Idempotent: running it twice deletes nothing more.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import text

from app.db.queries.jobs import ClaimedJob
from app.db.session import WORKER_ROLE
from app.worker import WorkerContext

logger = logging.getLogger(__name__)
JOB_KIND = "delete_consented_data"

JOB_CREATED = text("SELECT created_at FROM ops.job WHERE id = :id")
PHOTOS = text("""
    DELETE FROM body.photo WHERE user_id = :u AND created_at <= :before RETURNING checkin_id
    """)
REOPEN = text("""
    UPDATE body.checkin SET status = 'capturing'
    WHERE user_id = :u AND id = ANY(:ids) AND status = 'complete'
    """)
SAMPLES = text("""
    DELETE FROM ml.training_sample WHERE user_id = :u AND created_at <= :before RETURNING id
    """)
RECOGNITION_PHOTOS = text("""
    UPDATE ml.recognition_event SET image_object_key = NULL
    WHERE user_id = :u AND image_object_key IS NOT NULL AND created_at <= :before
    RETURNING id
    """)


def handle(ctx: WorkerContext, job: ClaimedJob) -> None:
    user_id = uuid.UUID(job.payload["user_id"])
    purpose = job.payload["purpose"]
    with ctx.db.transaction(user_id, role=WORKER_ROLE) as conn:
        before = conn.execute(JOB_CREATED, {"id": job.id}).scalar_one()
        params = {"u": user_id, "before": before}
        if purpose == "body_photos_store":
            checkins = {row.checkin_id for row in conn.execute(PHOTOS, params)}
            if checkins:
                conn.execute(REOPEN, {"u": user_id, "ids": list(checkins)})
            logger.info("body photos deleted from %d check-ins", len(checkins))
            return
        if purpose == "images_train":
            samples = len(conn.execute(SAMPLES, params).all())
            photos = len(conn.execute(RECOGNITION_PHOTOS, params).all())
            logger.info("deleted %d training samples, %d recognition photos", samples, photos)
            return
    raise ValueError(f"no data to delete for purpose {purpose!r}")
