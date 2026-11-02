"""
tests/db/conftest.py
====================

WHY THIS FILE EXISTS
--------------------
The DB suites (prd/14 §3) test what only Postgres 17 can show: row-level security, partitions,
locking, the migrations themselves. SQLite can't stand in for any of that, so these tests run
against a real server, and are skipped when there isn't one.

HOW IT WORKS
------------
- `TEST_DATABASE_URL` names a Postgres 17 server and a database to connect to for admin work
  (usually `postgres`). CI always sets it. Locally it's the Homebrew server.
- A **scratch database** is created per test session (`carefity_test_<random>`), migrated
  to head with the real Alembic migrations, and dropped at the end with `WITH (FORCE)`. Tests
  never touch a database anyone uses.
- `alembic_config(url)` gives a test its own Alembic config for the up/down/up check.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import Engine, create_engine, make_url

from alembic import command
from app.config import settings

BACKEND_DIR = Path(__file__).resolve().parents[2]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if settings.test_database_url:
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL is not set (needs Postgres 17)")
    for item in items:
        if "tests/db/" in item.nodeid:
            item.add_marker(skip)


def alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    config.attributes["configure_logger"] = False
    return config


@contextmanager
def scratch_database() -> Iterator[str]:
    """Create an empty, throwaway database on the test server; drop it on exit."""
    admin_url = make_url(settings.test_database_url)
    name = f"carefity_test_{uuid.uuid4().hex[:10]}"
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
    try:
        yield admin_url.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.dispose()


@pytest.fixture(scope="session")
def migrated_url() -> Iterator[str]:
    """A scratch database migrated to head, shared by the session's read-mostly tests."""
    with scratch_database() as url:
        command.upgrade(alembic_config(url), "head")
        yield url


@pytest.fixture(scope="session")
def engine(migrated_url: str) -> Iterator[Engine]:
    # Room for the concurrency suites, whose threads each hold a connection at once
    # (DB-6 runs 20); the default pool of 5 + 10 overflow would leave some waiting forever.
    eng = create_engine(migrated_url, pool_size=25, max_overflow=5)
    yield eng
    eng.dispose()
