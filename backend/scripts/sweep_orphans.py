"""Weekly: delete user objects that no row refers to (prd/01 §10.2, prd/11).

    python -m scripts.sweep_orphans

Objects under `u/` older than 24 hours that no row, no queued cleanup and no pending job
names: uploads whose row was never committed. See `app/ops/orphans.py`. Records a
`cron:sweep_orphans` row in `ops.job`. Runs as app_worker.
"""

from __future__ import annotations

import json

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.ops import orphans
from app.ops.cron import run_cron
from app.storage import from_settings


def main() -> None:  # pragma: no cover - thin CLI wrapper
    db = Database.from_url(settings.database_url, WORKER_ROLE)
    result = orphans.sweep(db, from_settings())  # type: ignore[arg-type]
    print(json.dumps(run_cron(db, "sweep_orphans", lambda conn: result)))


if __name__ == "__main__":
    main()
