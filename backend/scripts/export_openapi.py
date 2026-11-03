"""
scripts/export_openapi.py
=========================

WHY THIS FILE EXISTS
--------------------
The `/v1` contract is the committed file `backend/openapi/v1.json` (prd/02 §10). CI exports it
again and fails if it differs from what's committed, so every contract change is reviewed in
the diff, and `oasdiff breaking` compares it with `main` to block breaking changes (§9.1).

    python -m scripts.export_openapi            # from backend/: write openapi/v1.json
    python -m scripts.export_openapi --check    # exit 1 if the committed file is stale
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from sqlalchemy import create_engine

from app.api.v1.app import create_v1_app
from app.db.session import Database

TARGET = Path(__file__).resolve().parents[1] / "openapi" / "v1.json"


def render() -> str:
    # The schema doesn't touch the database; an unconnected engine is enough.
    app = create_v1_app(Database(create_engine("postgresql+psycopg://openapi@localhost/none")))
    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


def main() -> int:
    current = render()
    if "--check" in sys.argv:
        if not TARGET.exists() or TARGET.read_text() != current:
            print("openapi/v1.json is stale: run python -m scripts.export_openapi", file=sys.stderr)
            return 1
        print("openapi/v1.json is current")
        return 0
    TARGET.write_text(current)
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
