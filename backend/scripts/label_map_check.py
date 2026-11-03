"""Check that every active label resolves to a food (prd/03 §4), and print the map.

    python -m scripts.label_map_check [--report]

Exit 0 when every active label has a default food, no row points at an archived food, and
the composite dishes in FNDDS_EXPECTED resolve to FNDDS (F12). Replaces GP2's
usda_smoke_check.py, which asked the live USDA API; this reads our own import.
"""

from __future__ import annotations

import argparse
import sys

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.nutrition import label_map


def main() -> None:  # pragma: no cover - thin CLI wrapper
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true", help="print every row")
    parser.add_argument("--database-url", default=settings.database_url)
    args = parser.parse_args()
    with Database.from_url(args.database_url, WORKER_ROLE).transaction() as conn:
        if args.report:
            print("\n".join(label_map.report(conn)))
        problems = label_map.check(conn)
    for problem in problems:
        print("FAIL", problem)
    print(f"{len(problems)} problem(s)")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
