"""
app/db/session.py
=================

WHY THIS FILE EXISTS
--------------------
Every `/v1` request runs in one transaction on the Carefity schema, as the `app_api` role, with
row-level security scoped to the signed-in user (prd/02 §4.8 step 5, prd/01 §16.2). This is
the one place that opens those transactions, so no handler can forget the scope.

HOW IT WORKS
------------
- `Database` wraps one SQLAlchemy engine. The pool settings follow prd/01 §17.3. `prepare_threshold`
  is off because PgBouncer in transaction mode can't route prepared statements.
- `transaction(user_id=None)` begins a transaction, switches to the configured role
  (`SET LOCAL ROLE`, so it ends with the transaction), and scopes row-level security when a
  user is known. Before sign-in there's no user, and the policies then match nothing.
- `role` is `app_api` for request handlers and `app_worker` for jobs. In production the login
  user is a member of both and starts with neither active; in tests the superuser connection
  switches the same way, so tests exercise the real grants and policies.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, create_engine, text

from app.db.rls import set_request_user

API_ROLE = "app_api"
WORKER_ROLE = "app_worker"


class Database:
    def __init__(self, engine: Engine, role: str = API_ROLE) -> None:
        self.engine = engine
        self.role = role

    @classmethod
    def from_url(cls, url: str, role: str = API_ROLE) -> Database:
        engine = create_engine(
            url,
            pool_size=5,
            max_overflow=5,
            pool_pre_ping=True,
            pool_recycle=1800,
            connect_args={"prepare_threshold": None},
        )
        return cls(engine, role)

    @contextmanager
    def transaction(
        self, user_id: uuid.UUID | None = None, role: str | None = None
    ) -> Iterator[Connection]:
        with self.engine.begin() as conn:
            conn.execute(text(f"SET LOCAL ROLE {role or self.role}"))
            if user_id is not None:
                set_request_user(conn, user_id)
            yield conn

    def ping(self, timeout_ms: int = 1000) -> bool:
        """True when the database answers `SELECT 1` within `timeout_ms` (GET /ready)."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text(f"SET statement_timeout = {int(timeout_ms)}"))
                conn.execute(text("SELECT 1"))
            return True
        except Exception:  # any failure means "not ready"
            return False
