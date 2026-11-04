"""Daily: delete draft plans older than 7 days (prd/06 §12).

    python -m scripts.expire_plan_drafts

A draft is a plan the user (or the coach) generated and never switched on. After 7 days it
can't be activated any more, so it's removed, with its sessions and exercises. Records a
`cron:expire_plan_drafts` row in `ops.job`. Runs as app_worker.
"""

from __future__ import annotations

import json

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.engine.service import expire_drafts
from app.ops.cron import run_cron


def main() -> None:  # pragma: no cover - thin CLI wrapper
    db = Database.from_url(settings.database_url, WORKER_ROLE)
    print(json.dumps(run_cron(db, "expire_plan_drafts", expire_drafts)))


if __name__ == "__main__":
    main()
