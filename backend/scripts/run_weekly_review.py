"""Sunday 22:00 UTC: the weekly review (prd/06 §8, §3.6, prd/05 §10).

    python -m scripts.run_weekly_review

For every user with an active plan: the week's metrics, `body.trend_daily`, and a template
review in `coach.weekly_review`; for Pro also the adaptive target and the §8 adjustments,
undoable for 7 days. A week already reviewed is skipped, so a re-run is safe. Records a
`cron:weekly_review` row in `ops.job`. Runs as app_worker.
"""

from __future__ import annotations

import json

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.engine.weekly_job import run_weekly
from app.ops.cron import run_cron


def main() -> None:  # pragma: no cover - thin CLI wrapper
    db = Database.from_url(settings.database_url, WORKER_ROLE)
    print(json.dumps(run_cron(db, "weekly_review", run_weekly)))


if __name__ == "__main__":
    main()
