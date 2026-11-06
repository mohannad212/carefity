"""Daily: alert when Haiku's refusals pass 0.5 % of a day's free coach calls (prd/05 §8.6).

    python -m scripts.coach_refusal_check

Looks at the last full UTC day. Records a `cron:coach_refusal_check` row in `ops.job` with the
counts and whether it alerted; an alert is also an ERROR log. Runs as app_worker.
"""

from __future__ import annotations

import json

from app.coach.safety.monitor import check
from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.ops.cron import run_cron


def main() -> None:  # pragma: no cover - thin CLI wrapper
    db = Database.from_url(settings.database_url, WORKER_ROLE)
    print(json.dumps(run_cron(db, "coach_refusal_check", check)))


if __name__ == "__main__":
    main()
