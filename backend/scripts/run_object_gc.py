"""Every 15 minutes: delete the files that deleted rows queued (prd/01 §10.2).

    python -m scripts.run_object_gc

The triggers queue every deleted row's object keys in `ops.object_gc` in the same transaction
as the delete; this empties the queue through storage, up to 20 batches of 500 a run. Before
M7 S5 nothing ran it, so queued files were never removed. Records a `cron:run_object_gc` row
in `ops.job`. Runs as app_worker.
"""

from __future__ import annotations

import json

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.ops import object_gc
from app.ops.cron import run_cron
from app.storage import from_settings

MAX_BATCHES = 20


def drain(db: Database, storage: object_gc.Storage) -> dict[str, int]:
    deleted = failed = 0
    for _ in range(MAX_BATCHES):
        d, f = object_gc.sweep(db, storage)
        deleted, failed = deleted + d, failed + f
        if d + f == 0 or d == 0:  # empty, or only failures left (retried next run)
            break
    return {"deleted": deleted, "failed": failed}


def main() -> None:  # pragma: no cover - thin CLI wrapper
    db = Database.from_url(settings.database_url, WORKER_ROLE)
    result = drain(db, from_settings())  # storage is called with no transaction open
    print(json.dumps(run_cron(db, "run_object_gc", lambda conn: result)))


if __name__ == "__main__":
    main()
