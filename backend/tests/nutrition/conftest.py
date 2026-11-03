"""
tests/nutrition/conftest.py
===========================

The nutrition suites (prd/14 §3) import into a real Postgres 17 with the Carefity schema,
because the import, the label map and its check are SQL. Skipped without
`TEST_DATABASE_URL`, like `tests/db/`.

One scratch database per session, migrated to head. `db` empties the shared catalogue
before each test, so every test starts from no foods and no label rows.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from alembic import command
from app.config import settings
from app.db.session import WORKER_ROLE, Database
from tests.db.conftest import alembic_config, scratch_database

FIXTURES = Path(__file__).parent / "fixtures"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if settings.test_database_url:
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL is not set (needs Postgres 17)")
    for item in items:
        if "tests/nutrition/" in item.nodeid:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def nutrition_database() -> Iterator[Database]:
    with scratch_database() as url:
        command.upgrade(alembic_config(url), "head")
        db = Database(create_engine(url, pool_size=5), WORKER_ROLE)
        yield db
        db.engine.dispose()


def empty_catalogue(db: Database) -> None:
    with db.engine.begin() as conn:
        conn.execute(text("DELETE FROM nutrition.label_food_map"))
        conn.execute(text("DELETE FROM nutrition.food_barcode"))
        conn.execute(text("DELETE FROM identity.app_user"))
        conn.execute(text("DELETE FROM nutrition.food"))
        conn.execute(text("DELETE FROM ml.label WHERE taxonomy <> 'food101'"))
        conn.execute(text("DELETE FROM ops.job"))
        conn.execute(text("DELETE FROM ops.rate_limit"))


@pytest.fixture
def db(nutrition_database: Database) -> Database:
    empty_catalogue(nutrition_database)
    return nutrition_database
