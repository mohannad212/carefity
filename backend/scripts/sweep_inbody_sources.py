"""Nightly: delete InBody sheets that are no longer needed (prd/07 B2, prd/02 §5.11).

    python -m scripts.sweep_inbody_sources

Clears `source_object_key` on readings confirmed more than 30 days ago (unless the user sent
`keep_source: true`) and on readings never confirmed within 30 days of upload. The
`trg_inbody_gc` trigger then queues each file for the object-GC job. Records a
`cron:sweep_inbody_sources` row in `ops.job`. Runs as app_worker.
"""

from __future__ import annotations

import json

from app.body.inbody.service import sweep_sources
from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.ops.cron import run_cron


def main() -> None:  # pragma: no cover - thin CLI wrapper
    db = Database.from_url(settings.database_url, WORKER_ROLE)
    print(json.dumps(run_cron(db, "sweep_inbody_sources", sweep_sources)))


if __name__ == "__main__":
    main()
