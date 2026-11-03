"""
app/db/queries/ops.py
=====================

WHY THIS FILE EXISTS
--------------------
The background sender decides which notifications go out (prd/10), the paywall decides
whether an upgrade prompt may show (prd/00 §6), and login and signup count attempts across
every API instance (prd/02 §8). Each decision is a cap, and a cap is only a cap if two
processes can't both decide "one slot left".

HOW IT WORKS
------------
- **Q26, due notifications:** `ix_notification__due` is partial (`status = 'scheduled'`).
  Rows are claimed with `FOR UPDATE SKIP LOCKED`, the same way jobs are, so two senders
  never send one notification twice.
- **Q27, notification cap check:** run inside the send transaction after
  `pg_advisory_xact_lock` on the user, so two workers checking the same user take turns.
  It counts what was sent today and in the last 7 local days, via `ix_notification__sent`.
- **Q28, upgrade-prompt cap check:** the user's impressions since a point in time, answered
  from `ix_prompt_impression__recent` alone (its `INCLUDE (surface)`).
- **Q33, rate-limit hit:** one atomic upsert per attempt into a fixed window; the caller
  compares the returned count with the limit.
- **Q34, quiet hours:** the `notification_preference` primary key; one row, or the
  defaults (21:00 to 08:00) when the user never changed them.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Connection, Row, text

DEFAULT_QUIET_START = time(21, 0)
DEFAULT_QUIET_END = time(8, 0)

# Q26 (prd/01 §12.2).
Q26_CLAIM_DUE = text("""
    SELECT user_id, id, category, template_key, is_ai, scheduled_for, local_date
      FROM ops.notification
     WHERE status = 'scheduled' AND scheduled_for <= now()
     ORDER BY scheduled_for
     LIMIT :batch
       FOR UPDATE SKIP LOCKED
    """)

LOCK_USER_NOTIFICATIONS = text("SELECT pg_advisory_xact_lock(hashtextextended(:user_id, 0))")

# Q27 (prd/01 §10.3, §12.2).
Q27_SENT_COUNTS = text("""
    SELECT count(*) FILTER (WHERE local_date = :today) AS today,
           count(*) AS last_7_days
      FROM ops.notification
     WHERE user_id = :user_id AND status = 'sent'
       AND local_date BETWEEN :today - 6 AND :today
    """)

# Q28 (prd/01 §10.4, §12.2).
Q28_RECENT_PROMPTS = text("""
    SELECT shown_at, surface FROM ops.prompt_impression
     WHERE user_id = :user_id AND shown_at > :since
     ORDER BY shown_at DESC
    """)

# Q33 (prd/01 §10.9, §12.2).
Q33_RATE_LIMIT_HIT = text("""
    INSERT INTO ops.rate_limit AS r (bucket, window_start)
    VALUES (:bucket, :window_start)
    ON CONFLICT (bucket, window_start) DO UPDATE SET hits = r.hits + 1
    RETURNING r.hits
    """)

# Q34 (prd/01 §10.4b, §12.2).
Q34_QUIET_HOURS = text("""
    SELECT quiet_start, quiet_end, workout_reminder_time, log_reminder_time
      FROM ops.notification_preference WHERE user_id = :user_id
    """)


@dataclass(frozen=True)
class SentCounts:
    today: int
    last_7_days: int


@dataclass(frozen=True)
class QuietHours:
    start: time
    end: time
    workout_reminder: time | None
    log_reminder: time | None


def claim_due_notifications(conn: Connection, batch: int) -> list[Row[Any]]:
    """Q26: lock up to `batch` due notifications for this transaction (the sender's)."""
    return list(conn.execute(Q26_CLAIM_DUE, {"batch": batch}))


def sent_counts(conn: Connection, user_id: uuid.UUID, today: date) -> SentCounts:
    """Q27: notifications sent to the user today and in the 7 local days ending today.

    Takes the per-user advisory lock first, so it must run inside the send transaction.
    """
    conn.execute(LOCK_USER_NOTIFICATIONS, {"user_id": str(user_id)})
    row = conn.execute(Q27_SENT_COUNTS, {"user_id": user_id, "today": today}).one()
    return SentCounts(row.today, row.last_7_days)


def recent_prompts(conn: Connection, user_id: uuid.UUID, since: datetime) -> list[Row[Any]]:
    """Q28: upgrade prompts shown to the user since `since`, newest first."""
    return list(conn.execute(Q28_RECENT_PROMPTS, {"user_id": user_id, "since": since}))


def hit_rate_limit(conn: Connection, bucket: str, now: datetime, window: timedelta) -> int:
    """Q33: count one attempt in `bucket`'s current fixed window; returns the window's hits."""
    seconds = int(window.total_seconds())
    window_start = datetime.fromtimestamp(now.timestamp() // seconds * seconds, tz=now.tzinfo)
    params = {"bucket": bucket, "window_start": window_start}
    return int(conn.execute(Q33_RATE_LIMIT_HIT, params).scalar_one())


def quiet_hours(conn: Connection, user_id: uuid.UUID) -> QuietHours:
    """Q34: when not to send, with the defaults for a user who never set them."""
    row = conn.execute(Q34_QUIET_HOURS, {"user_id": user_id}).one_or_none()
    if row is None:
        return QuietHours(DEFAULT_QUIET_START, DEFAULT_QUIET_END, None, None)
    return QuietHours(
        row.quiet_start, row.quiet_end, row.workout_reminder_time, row.log_reminder_time
    )
