"""
app/coach/safety/monitor.py
===========================

WHY THIS FILE EXISTS
--------------------
prd/05 §8.6: free chat runs on Haiku 5.5, which has no server-side fallback, so a refusal there
reaches the user as our "can't help with that" template. If refusals pass 0.5 % of a day's free
coach calls, something is usually wrong with the prompt or the pre-screen, and someone has to
look. This is the daily check that raises that alert.

HOW IT WORKS
------------
- `refusal_rate(conn, day_start, day_end)` counts the day's `ops.ai_usage_event` rows for
  `feature = 'coach_message'` on the free tier, and those with `outcome = 'refusal'`.
- `check(conn, now)` looks at the last full UTC day; above `THRESHOLD` it logs at ERROR with the
  `coach_refusal_rate_alert` marker (error logs go to Sentry, prd/11 §7) and returns
  `alert: true`, which the `cron:coach_refusal_check` row in `ops.job` keeps.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

logger = logging.getLogger(__name__)
THRESHOLD = 0.005

COUNTS = text("""
    SELECT count(*) AS calls, count(*) FILTER (WHERE outcome = 'refusal') AS refusals
      FROM ops.ai_usage_event
     WHERE feature = 'coach_message' AND tier = 'free'
       AND created_at >= :start AND created_at < :end
    """)


def refusal_rate(conn: Connection, start: datetime, end: datetime) -> tuple[int, int]:
    row = conn.execute(COUNTS, {"start": start, "end": end}).one()
    return int(row.calls), int(row.refusals)


def check(conn: Connection, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    end = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=1)
    calls, refusals = refusal_rate(conn, start, end)
    rate = refusals / calls if calls else 0.0
    alert = rate > THRESHOLD
    if alert:
        logger.error(
            "coach_refusal_rate_alert: %d of %d free coach calls refused on %s (%.2f%% > 0.5%%)",
            refusals, calls, start.date().isoformat(), rate * 100,
        )  # fmt: skip
    return {"day": start.date().isoformat(), "calls": calls, "refusals": refusals,
            "rate": round(rate, 5), "alert": alert}  # fmt: skip
