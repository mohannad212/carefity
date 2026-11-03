"""Import the Open Food Facts export into nutrition.food (prd/03 §7.1). The weekly cron job.

    python -m scripts.import_off openfoodfacts-products.jsonl.gz
    python -m scripts.import_off https://static.openfoodfacts.org/data/openfoodfacts-products.jsonl.gz

A URL is streamed and decompressed on the fly, never saved whole. The run is recorded as a
`cron:off_import` job row with its counts; products missing from three imports in a row are
archived. Runs as app_worker.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import Connection

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.nutrition.importers import off
from app.ops.cron import run_cron


def run(db: Database, source: str, release: str | None = None) -> dict[str, Any]:
    release = release or off.release_now()

    def work(conn: Connection) -> dict[str, Any]:
        if source.startswith(("http://", "https://")):
            headers = {"User-Agent": settings.off_user_agent}
            with httpx.stream(
                "GET", source, headers=headers, timeout=60, follow_redirects=True
            ) as r:
                r.raise_for_status()
                result = off.import_products(
                    conn, off.open_lines(off.IterStream(r.iter_raw())), release
                )
        else:
            result = off.import_products(conn, off.open_lines(Path(source)), release)
        off.analyze(conn)
        return vars(result)

    return run_cron(db, "off_import", work)


def main() -> None:  # pragma: no cover - thin CLI wrapper
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="a path or URL of the JSONL export (gzipped or not)")
    parser.add_argument("--database-url", default=settings.database_url)
    args = parser.parse_args()
    print(json.dumps(run(Database.from_url(args.database_url, WORKER_ROLE), args.source), indent=2))


if __name__ == "__main__":
    main()
