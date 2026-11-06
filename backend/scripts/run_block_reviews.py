"""Daily: Pro's 4-week block review (prd/05 §10, prd/06 §6, §10).

    python -m scripts.run_block_reviews

For every Pro user whose block ends in two local days, the next block's option space goes
into one Opus batch (`coach/reviews.py`). The worker's `coach.collect_batch` job saves a valid
choice as the next block's draft, which `run_block_ends` starts on the day; anything else
leaves the deterministic block. A user already submitted is skipped, so a re-run is safe.
Without an Anthropic key nothing is sent and every block rolls over deterministically.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from app.coach import reviews
from app.coach.batches import ClaudeBatchClient
from app.config import settings
from app.db.session import WORKER_ROLE, Database


def main() -> None:  # pragma: no cover - thin CLI wrapper
    if not reviews.enabled():
        print(json.dumps({"batch": "skipped", "reason": "no ANTHROPIC_API_KEY"}))
        return
    db = Database.from_url(settings.database_url, WORKER_ROLE)
    print(json.dumps(reviews.submit_blocks(db, ClaudeBatchClient(), datetime.now(UTC))))


if __name__ == "__main__":
    main()
