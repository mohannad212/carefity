"""
tests/api/conftest.py
=====================

WHY THIS FILE EXISTS
--------------------
The API suites (prd/14 §4) call the `/v1` routes over HTTP against a real Postgres 17 with the
Carefity schema, so they exercise the same grants, policies and constraints production does.
Like `tests/db/`, they're skipped when `TEST_DATABASE_URL` isn't set.

HOW IT WORKS
------------
- One scratch database per test session, migrated to head. Each test gets a fresh `/v1` app
  (`create_v1_app`) over it, and a `client`.
- Tests that need a clean slate call `wipe_users`, which deletes every user (the cascade
  takes their rows) plus the rate-limit and job tables. Users are never shared between tests.
"""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from alembic import command
from app.api.v1.app import create_v1_app
from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.engine.content import load_content
from app.engine.release import publish_templates, seed_exercises
from tests.db.conftest import alembic_config, scratch_database


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if settings.test_database_url:
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL is not set (needs Postgres 17)")
    for item in items:
        if "tests/api/" in item.nodeid:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def api_database() -> Iterator[Database]:
    with scratch_database() as url:
        command.upgrade(alembic_config(url), "head")
        db = Database(create_engine(url, pool_size=10, max_overflow=10))
        yield db
        db.engine.dispose()


def wipe_users(db: Database) -> None:
    with db.engine.begin() as conn:
        conn.execute(text("DELETE FROM identity.app_user"))
        conn.execute(text("DELETE FROM ops.rate_limit"))
        conn.execute(text("DELETE FROM ops.job"))
        conn.execute(text("DELETE FROM ops.object_gc"))


@pytest.fixture
def app(api_database: Database) -> Iterator[FastAPI]:
    wipe_users(api_database)
    yield create_v1_app(api_database)


class AppClient(TestClient):
    """Like the app: every mutating request carries a fresh Idempotency-Key unless the test
    sets one (prd/02 §7.3). Tests of idempotency itself pass their own keys."""

    def request(self, method: str, url: Any, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        if method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            headers = dict(kwargs.pop("headers", None) or {})
            if not any(k.lower() == "idempotency-key" for k in headers):
                headers["Idempotency-Key"] = str(uuid.uuid4())
            kwargs["headers"] = headers
        return super().request(method, url, *args, **kwargs)


def app_client(app: FastAPI) -> AppClient:
    return AppClient(app, raise_server_exceptions=False)


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return app_client(app)


# ---- M5: the training catalogue and a person ready for the plan engine ----


@pytest.fixture
def catalogue(api_database: Database) -> Database:
    with api_database.engine.begin() as conn:
        conn.execute(text("DELETE FROM training.plan"))
        conn.execute(text("DELETE FROM training.program_template"))
        conn.execute(text("DELETE FROM training.exercise"))
    worker = Database(api_database.engine, WORKER_ROLE)
    content = load_content()
    with worker.transaction() as conn:
        seed_exercises(conn, content)
        publish_templates(conn, content, allow_unreviewed=True, app_env="test")
    return api_database


@pytest.fixture
def person(client, catalogue):  # type: ignore[no-untyped-def]
    """A signed-in user with height and sex set, and nothing else."""
    from tests.api.test_auth import _register

    session = _register(client).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    me = client.get("/v1/me", headers=headers).json()["user"]
    patched = client.patch(
        "/v1/me",
        headers=headers,
        json={"row_version": me["row_version"], "height_cm": 165, "sex": "female"},
    )
    assert patched.status_code == 200, patched.text
    return client, headers, uuid.UUID(session["user_id"]), catalogue
