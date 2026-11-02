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

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from alembic import command
from app.api.v1.app import create_v1_app
from app.config import settings
from app.db.session import Database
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


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)
