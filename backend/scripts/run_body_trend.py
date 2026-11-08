"""Nightly: yesterday's weight trend into `body.trend_daily` (prd/07 §3, B3).

    python -m scripts.run_body_trend

For every active user weighed in the last 90 days: yesterday's trend (in their own time zone)
and the complete-intake-day count, plus a rewrite of the last 30 days' rows so a late or edited
weigh-in is reflected (`app/body/trend.py`). Leaves the weekly job's TDEE columns alone. Records
a `cron:body_trend` row in `ops.job`. Runs as app_worker.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from app.body.trend import fill_trend_daily
from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.ops.cron import run_cron


def main() -> None:  # pragma: no cover - thin CLI wrapper
    db = Database.from_url(settings.database_url, WORKER_ROLE)
    now = datetime.now(UTC)
    print(json.dumps(run_cron(db, "body_trend", lambda conn: fill_trend_daily(conn, now))))


if __name__ == "__main__":
    main()
