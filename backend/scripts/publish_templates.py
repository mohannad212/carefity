"""
scripts/publish_templates.py
============================

Publishes the training templates in `content/templates/*.yaml` (prd/06 §4.4):

    python -m scripts.publish_templates                    # reviewed templates only (E3)
    python -m scripts.publish_templates --dev-unreviewed   # local and staging, before O8

Each `(slug, version)` is inserted once and never changed. A template without `reviewed_by` is
refused unless `--dev-unreviewed` is given, which marks it `dev_unreviewed` and is refused when
`APP_ENV=production`. Seed the exercises first. One transaction, as app_worker; any problem
rolls the whole run back and exits 1. See `app/engine/release.py`.
"""

from __future__ import annotations

import argparse
import json
import sys

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.engine.content import ContentError, load_content
from app.engine.release import ReleaseRefused, publish_templates


class _Rollback(Exception):
    pass


def main() -> None:  # pragma: no cover - thin CLI wrapper
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev-unreviewed", action="store_true")
    parser.add_argument("--database-url", default=settings.database_url)
    args = parser.parse_args()
    try:
        content = load_content()
    except ContentError as e:
        print("\n".join(e.problems))
        sys.exit(1)
    db = Database.from_url(args.database_url, WORKER_ROLE)
    try:
        with db.transaction() as conn:
            result = publish_templates(
                conn, content, allow_unreviewed=args.dev_unreviewed, app_env=settings.app_env
            )
            if result["problems"]:
                raise _Rollback
    except ReleaseRefused as e:
        print(e)
        sys.exit(1)
    except _Rollback:
        print(json.dumps(result, indent=2))
        sys.exit(1)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
