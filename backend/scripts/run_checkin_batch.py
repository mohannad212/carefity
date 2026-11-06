"""Hourly: tomorrow's Pro check-ins (prd/05 §10, prd/10 N7).

    python -m scripts.run_checkin_batch

For every Pro user with `push_coach` consent whose local time is 19:00 or later, tomorrow's
check-in is scheduled at once with the template text (at the preferred time, out of quiet
hours), and its personal text goes into one Haiku batch; the worker's `coach.collect_batch`
job swaps it in when it passes the checks. One check-in a user and day, so a re-run is safe.
Without an Anthropic key only the template check-ins are scheduled.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from app.coach import reviews
from app.coach.batches import ClaudeBatchClient
from app.config import settings
from app.db.session import WORKER_ROLE, Database


def main() -> None:  # pragma: no cover - thin CLI wrapper
    db = Database.from_url(settings.database_url, WORKER_ROLE)
    now = datetime.now(UTC)
    if not reviews.enabled():
        with db.transaction() as conn:
            scheduled = len(reviews.checkin_requests(conn, now))
        print(json.dumps({"scheduled_templates": scheduled, "batch": "skipped"}))
        return
    print(json.dumps(reviews.submit_checkins(db, ClaudeBatchClient(), now)))


if __name__ == "__main__":
    main()
