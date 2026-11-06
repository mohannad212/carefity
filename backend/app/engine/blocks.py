"""
app/engine/blocks.py
====================

WHY THIS FILE EXISTS
--------------------
The end of a 4-week block (prd/06 §10, §12, prd/05 §10): the next block starts by itself on
the day after the last one ends, so nobody wakes up to an empty Train tab.

HOW IT WORKS
------------
A daily cron (`scripts/run_block_ends.py`, as app_worker) finds active plans whose `ends_on`
is before the user's local today, and for each:
1. builds the next block with `build_next_block`: the same template (its latest published
   version), starting the day after the old block ended, with the loads the progression so far
   gives, and the A/B day rotation shifted every second block (`snapshot.block_no` counts);
2. validates it (E6); one that fails, or a template that's gone, leaves the old plan active and
   is reported, never half-saved;
3. saves it as a draft and activates it (§12), then marks the old plan `completed`.
   **Targets:** a free user's are recomputed from today's weight (a new formula baseline);
   a Pro user whose target is adaptive keeps it (the weekly job moves it, ±150 kcal a week).

**Pro's 4-week block review** (M6 S7, `coach/reviews.py`): two days before the end an Opus
batch item chooses the next block from the option space, and a valid choice is saved as a
draft (`snapshot.reason = 'block_review'`, `previous_plan_id`). When that draft exists, it's the
block that starts (its targets refreshed now, the same way); otherwise, or when the model's
choice failed, the deterministic next block is built as for free users.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.core.problems import ApiError
from app.engine.core.plan_builder import build_next_block
from app.engine.core.targets import compute_targets
from app.engine.core.validator import validate
from app.engine.service import (
    _fallbacks,
    _targets_snapshot,
    activate_plan,
    load_catalogue,
    load_input,
    load_templates,
    local_today,
    save_draft,
)

ENDED = text("""
    SELECT p.user_id, p.id, p.ends_on, p.snapshot, u.timezone
      FROM training.plan p JOIN identity.app_user u ON u.id = p.user_id
     WHERE p.status = 'active' AND u.status = 'active'
    """)
CURRENT_TARGET = text("""
    SELECT kcal, protein_g, carbs_g, fat_g, method, inputs FROM nutrition.target
     WHERE user_id = :u AND effective_from <= :day ORDER BY effective_from DESC LIMIT 1
    """)
REVIEW_DRAFT = text("""
    SELECT id FROM training.plan
     WHERE user_id = :u AND status = 'draft' AND snapshot->>'reason' = 'block_review'
       AND snapshot->>'previous_plan_id' = :p
    """)
SET_DRAFT_TARGETS = text("""
    UPDATE training.plan SET snapshot = jsonb_set(snapshot, '{targets}', CAST(:t AS jsonb))
     WHERE user_id = :u AND id = :id
    """)
COMPLETE = text("""
    UPDATE training.plan SET status = 'completed', row_version = row_version + 1
     WHERE user_id = :u AND id = :id
    """)


def roll_over(
    conn: Connection, user_id: uuid.UUID, plan_id: uuid.UUID, now: datetime
) -> dict[str, Any]:
    """Start the next block for one user whose block has ended."""
    row = next(r for r in conn.execute(ENDED) if r.id == plan_id)
    today = local_today(row.timezone, now)
    snapshot = row.snapshot
    block_no = int(snapshot.get("block_no", 1)) + 1
    inp = load_input(conn, user_id, today)
    targets = compute_targets(inp)
    targets_snapshot = _block_targets(conn, user_id, today, targets, block_no)
    reviewed = conn.execute(REVIEW_DRAFT, {"u": user_id, "p": str(plan_id)}).scalar_one_or_none()
    if reviewed is not None:  # Pro's block review chose this one (coach/reviews.py)
        conn.execute(
            SET_DRAFT_TARGETS,
            {"u": user_id, "id": reviewed, "t": json.dumps(targets_snapshot, default=str)},
        )
        activate_plan(conn, user_id, reviewed, now)
        conn.execute(COMPLETE, {"u": user_id, "id": plan_id})
        return {"status": "rolled_over", "plan_id": str(reviewed), "block_no": block_no,
                "personalised": True}  # fmt: skip
    catalogue, exercise_ids = load_catalogue(conn)
    templates, template_ids = load_templates(conn)
    slug = snapshot["template"]["slug"]
    versions = [t for t in templates if t.slug == slug]
    if not versions:
        return {"status": "skipped", "reason": "template_unpublished"}
    template = max(versions, key=lambda t: t.version)
    plan = build_next_block(
        inp,
        template,
        catalogue,
        _fallbacks(catalogue),
        user_key=str(user_id),
        starts_on=row.ends_on + timedelta(days=1),
        block_no=block_no,
    )
    report = validate(inp, plan=plan, template=template, catalogue=catalogue, targets=targets)
    if not report.ok:
        return {"status": "skipped", "reason": "validation_failed"}
    new_plan = save_draft(
        conn,
        user_id,
        plan,
        template_ids[(template.slug, template.version)],
        exercise_ids,
        {
            "reason": "block_end",
            "block_no": block_no,
            "previous_plan_id": str(plan_id),
            "targets": targets_snapshot,
            "report": report,
        },
    )
    activate_plan(conn, user_id, new_plan, now)
    conn.execute(COMPLETE, {"u": user_id, "id": plan_id})
    return {"status": "rolled_over", "plan_id": str(new_plan), "block_no": block_no}


def _block_targets(
    conn: Connection, user_id: uuid.UUID, today: Any, targets: Any, block_no: int
) -> dict[str, Any]:
    """The new block's targets: the formula's, or an adaptive target carried over (Pro)."""
    targets_snapshot = _targets_snapshot(targets)
    current = conn.execute(CURRENT_TARGET, {"u": user_id, "day": today}).one_or_none()
    if current is not None and current.method == "adaptive":
        targets_snapshot = {
            **targets_snapshot,
            "kcal": int(current.kcal),
            "protein_g": int(current.protein_g),
            "carbs_g": int(current.carbs_g),
            "fat_g": int(current.fat_g),
            "method": "adaptive",
            "inputs": {**current.inputs, "carried_into_block": block_no},
        }
    return targets_snapshot


def run_block_ends(conn: Connection, now: datetime | None = None) -> dict[str, Any]:
    """The cron: every active plan whose block ended before the user's local today."""
    now = now or datetime.now(ZoneInfo("UTC"))
    rolled, skipped = 0, 0
    for row in conn.execute(ENDED).all():
        if row.ends_on >= local_today(row.timezone, now):
            continue
        try:
            with conn.begin_nested():
                result = roll_over(conn, row.user_id, row.id, now)
        except ApiError:
            result = {"status": "skipped", "reason": "profile_required"}
        if result["status"] == "rolled_over":
            rolled += 1
        else:
            skipped += 1
    return {"rolled_over": rolled, "skipped": skipped}
