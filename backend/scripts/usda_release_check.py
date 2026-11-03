"""Monthly: import a new USDA FoodData Central release when there is one (prd/03 §6.1, prd/11 §6).

    python -m scripts.usda_release_check [--dry-run]

Reads the FDC download page, finds the newest Foundation, SR Legacy and FNDDS CSV releases,
and compares them with the `source_version` already imported. A newer one is downloaded into a
temporary folder and imported by `scripts/import_usda.py` (one transaction per dataset, the
label-map check before each commit). The run is recorded as a `cron:usda_release_check` row.
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import Connection, text

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.ops.cron import run_cron
from scripts import import_usda

PAGE = "https://fdc.nal.usda.gov/download-datasets/"
FILES = "https://fdc.nal.usda.gov/fdc-datasets/"
DATASETS = {
    "usda_foundation": "foundation_food",
    "usda_sr_legacy": "sr_legacy_food",
    "usda_fndds": "survey_food",
}
CURRENT = text("SELECT max(source_version) FROM nutrition.food WHERE source = :s")


def latest_releases(html: str) -> dict[str, tuple[str, str]]:
    """Source -> (release date, zip name) for the newest CSV release of each dataset."""
    found: dict[str, tuple[str, str]] = {}
    for source, stem in DATASETS.items():
        pattern = rf"FoodData_Central_{stem}_csv_(\d{{4}}-\d{{2}}(?:-\d{{2}})?)\.zip"
        releases = sorted(set(re.findall(pattern, html)))
        if releases:
            release = releases[-1]
            found[source] = (release, f"FoodData_Central_{stem}_csv_{release}.zip")
    return found


def newer(conn: Connection, releases: dict[str, tuple[str, str]]) -> dict[str, tuple[str, str]]:
    return {
        source: release
        for source, release in releases.items()
        if (conn.execute(CURRENT, {"s": source}).scalar() or "") < release[0]
    }


def main() -> None:  # pragma: no cover - downloads from USDA
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--database-url", default=settings.database_url)
    args = parser.parse_args()
    db = Database.from_url(args.database_url, WORKER_ROLE)

    def work(conn: Connection) -> dict[str, Any]:
        with httpx.Client(timeout=60, follow_redirects=True) as http:
            todo = newer(conn, latest_releases(http.get(PAGE).text))
            if args.dry_run or not todo:
                return {"new_releases": {s: r[0] for s, r in todo.items()}, "imported": False}
            with tempfile.TemporaryDirectory() as tmp:
                folders = []
                for _, name in todo.values():
                    archive = Path(tmp) / name
                    archive.write_bytes(http.get(FILES + name).content)
                    folder = Path(tmp) / archive.stem
                    zipfile.ZipFile(archive).extractall(folder)
                    folders.append(folder)
                result = import_usda.run(db, folders)
        if result["problems"]:
            raise RuntimeError("; ".join(result["problems"]))
        return {"new_releases": {s: r[0] for s, r in todo.items()}, "imported": True, **result}

    print(json.dumps(run_cron(db, "usda_release_check", work), indent=2, default=str))


if __name__ == "__main__":
    main()
