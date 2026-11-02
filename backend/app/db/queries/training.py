"""
app/db/queries/training.py
==========================

WHY THIS FILE EXISTS
--------------------
A user follows one plan at a time. `ux_plan__one_active` makes a second active plan
impossible in the database itself (prd/01 §7.3), and this is the one way the app changes
which plan is active.

HOW IT WORKS
------------
`activate_plan` supersedes whatever plan is active, then activates the new one, **in that
order and in one transaction**. Reversing the order would trip the unique index on every
switch.

When two activations race (two phones, a double tap), the second one's supersede step runs
before the first commits, so it sees nothing to supersede. Its activate step then waits on
the unique index, and fails with a unique violation once the first commits. The database
never holds two active plans. The API retries the loser like any other retryable
transaction (prd/01 §15.5), and the retry supersedes the winner.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text

SUPERSEDE_ACTIVE = text("""
    UPDATE training.plan SET status = 'superseded', row_version = row_version + 1
     WHERE user_id = :user_id AND status = 'active' AND id <> :plan_id
    """)

ACTIVATE = text("""
    UPDATE training.plan SET status = 'active', row_version = row_version + 1
     WHERE user_id = :user_id AND id = :plan_id AND status IN ('draft', 'active')
    """)


def activate_plan(conn: Connection, user_id: uuid.UUID, plan_id: uuid.UUID) -> bool:
    """Make `plan_id` the user's only active plan. False if it isn't a draft or active plan."""
    params = {"user_id": user_id, "plan_id": plan_id}
    conn.execute(SUPERSEDE_ACTIVE, params)
    return conn.execute(ACTIVATE, params).rowcount == 1
