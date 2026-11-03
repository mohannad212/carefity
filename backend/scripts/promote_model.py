"""Promote a model version, or roll a task back, in one transaction (prd/03 §10.3, FR-X3).

    python -m scripts.promote_model food_classifier 2027-02-world_v1
    python -m scripts.promote_model food_classifier --roll-back

Every inference instance serves the change within 60 seconds (its registry poll). The runbook
is ops/runbooks/model-rollback.md.
"""

from __future__ import annotations

import argparse

from app.config import settings
from app.db.queries import ml as ml_queries
from app.db.session import WORKER_ROLE, Database


def main() -> None:  # pragma: no cover - thin CLI wrapper
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task")
    parser.add_argument("version", nargs="?")
    parser.add_argument("--roll-back", action="store_true")
    parser.add_argument("--database-url", default=settings.database_url)
    args = parser.parse_args()
    with Database.from_url(args.database_url, WORKER_ROLE).transaction() as conn:
        if args.roll_back:
            print("serving", ml_queries.roll_back(conn, args.task))
        else:
            if not args.version:
                parser.error("give a version, or --roll-back")
            ml_queries.promote(conn, args.task, args.version)
            print("serving", args.version)


if __name__ == "__main__":
    main()
