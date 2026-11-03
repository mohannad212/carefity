"""
app/db/rls.py
=============

WHY THIS FILE EXISTS
--------------------
Row-level security is the database's second line of defence (prd/01 §16.2): every user-owned
row is visible only when `app.user_id` names its owner. The API sets that once at the start
of each transaction, and this is the one place it does so.

HOW IT WORKS
------------
`set_config('app.user_id', ..., true)`: the `true` limits the setting to the current
transaction, which is what makes it safe behind PgBouncer in transaction mode. The next
transaction on the same pooled connection starts with no user, and the policies then match
nothing.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text

SET_USER = text("SELECT set_config('app.user_id', :user_id, true)")


def set_request_user(conn: Connection, user_id: uuid.UUID) -> None:
    """Scope this transaction's row-level security to `user_id`."""
    conn.execute(SET_USER, {"user_id": str(user_id)})
