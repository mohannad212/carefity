"""Import USDA FoodData Central into nutrition.food, then seed and check the label map.

    python -m scripts.import_usda .data/usda/FoodData_Central_sr_legacy_food_csv_2018-04 ...

Each dataset is imported in its own transaction. Before it commits, every label that
resolved before the import must still resolve (prd/03 §6.1): if one doesn't, that dataset
rolls back and the script exits 1. Labels with no rows yet are then seeded from the
imported rows (prd/03 §4) and checked the same way. Runs as app_worker.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.nutrition import label_map
from app.nutrition.importers import usda


class CheckFailed(Exception):
    pass


def release_of(folder: Path) -> str:
    """The release date in a download's folder name ('..._2018-04' -> '2018-04')."""
    found = re.search(r"\d{4}-\d{2}(?:-\d{2})?", folder.name)
    if not found:
        raise SystemExit(f"can't tell the release from {folder.name}; pass --release")
    return found.group(0)


def run(db: Database, folders: list[Path], release: str | None = None) -> dict[str, object]:
    results: dict[str, object] = {"datasets": [], "seeded": 0, "problems": []}
    for folder in folders:
        try:
            with db.transaction() as conn:
                before = label_map.mapped_labels(conn)
                result = usda.import_dataset(conn, folder, release or release_of(folder))
                if problems := label_map.check(conn, before):
                    raise CheckFailed("; ".join(problems))
        except CheckFailed as failed:
            results["problems"] = str(failed).split("; ")
            return results
        results["datasets"].append(vars(result))  # type: ignore[attr-defined]
    try:
        with db.transaction() as conn:
            planned = label_map.seed(conn)
            if problems := label_map.check(conn):
                raise CheckFailed("; ".join(problems))
            results["seeded"] = len(planned)
    except CheckFailed as failed:
        results["problems"] = str(failed).split("; ")
    return results


def main() -> None:  # pragma: no cover - thin CLI wrapper
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    parser.add_argument("--release", help="override the release read from the folder name")
    parser.add_argument("--database-url", default=settings.database_url)
    args = parser.parse_args()
    results = run(Database.from_url(args.database_url, WORKER_ROLE), args.folders, args.release)
    print(json.dumps(results, indent=2, default=str))
    sys.exit(1 if results["problems"] else 0)


if __name__ == "__main__":
    main()
