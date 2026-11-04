"""Daily: start the next 4-week block where one has ended (prd/06 §10, §12).

    python -m scripts.run_block_ends

The same template again from the day after the old block, with progression carried over and
the A/B rotation every second block; the old plan becomes `completed`. Records a
`cron:block_ends` row in `ops.job`. Runs as app_worker.
"""

from __future__ import annotations

import json

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.engine.blocks import run_block_ends
from app.ops.cron import run_cron


def main() -> None:  # pragma: no cover - thin CLI wrapper
    db = Database.from_url(settings.database_url, WORKER_ROLE)
    print(json.dumps(run_cron(db, "block_ends", run_block_ends)))


if __name__ == "__main__":
    main()
