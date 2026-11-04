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

Pro's 4-week block review (personalised by the model) arrives with M5 S9 / M6; until then
Pro blocks roll over the same way.
"""

from __future__ import annotations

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
    targets = compute_targets(inp)
    report = validate(inp, plan=plan, template=template, catalogue=catalogue, targets=targets)
    if not report.ok:
        return {"status": "skipped", "reason": "validation_failed"}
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
