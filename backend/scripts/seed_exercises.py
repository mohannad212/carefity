"""
scripts/seed_exercises.py
=========================

Seeds the exercise catalogue from `content/exercises/*.yaml` (prd/06 §11):

    python -m scripts.seed_exercises

Idempotent: ids are derived from slugs, unchanged rows aren't touched, and an exercise removed
from the content is deactivated, never deleted. One transaction, as app_worker. See
`app/engine/release.py`.
"""

from __future__ import annotations

import argparse
import json
import sys

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.engine.content import ContentError, load_content
from app.engine.release import seed_exercises


def main() -> None:  # pragma: no cover - thin CLI wrapper
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=settings.database_url)
    args = parser.parse_args()
    try:
        content = load_content()
    except ContentError as e:
        print("\n".join(e.problems))
        sys.exit(1)
    db = Database.from_url(args.database_url, WORKER_ROLE)
    with db.transaction() as conn:
        result = seed_exercises(conn, content)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
