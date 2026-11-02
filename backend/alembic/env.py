"""
alembic/env.py
==============

WHY THIS FILE EXISTS
--------------------
Carefity starts a fresh migration history (prd/01 §18): `0001_baseline` builds the schema
that `01` describes, and GP2's migrations stay in the GP2 repo. This file tells Alembic which
database to migrate and how to do it without blocking live traffic.

HOW IT WORKS
------------
- **The URL** comes from `settings.database_url`, unless the caller has already set
  `sqlalchemy.url` (the DB test suites point Alembic at a scratch database this way).
- **No autogenerate.** The schema is written as SQL in the migrations, because `01` relies on
  things the ORM can't express (row-level security, partitions, composite foreign keys with
  `SET NULL (column)`, functions). So there is no `target_metadata`.
- **`SET lock_timeout = '3s'`** before every migration (prd/01 §18). A migration that can't
  get its lock gives up after 3 seconds instead of queueing behind a long query while every
  request queues behind it. It then retries up to 5 times with backoff.
- **`SET statement_timeout = '60s'`** so a migration can't run unbounded. `01 §17.4` leaves the
  migration role's limit session-specific: a migration that needs longer (a concurrent index
  on a big table) raises it for itself. Data backfills are jobs, never migrations (`01 §18`).
- **One transaction per migration,** so a retry resumes after the last migration that
  committed.
- **Offline mode** (`alembic upgrade head --sql`) prints the SQL, which CI feeds to `squawk`.
"""

import time
from logging.config import fileConfig

import psycopg.errors
from sqlalchemy import engine_from_config, pool
from sqlalchemy.exc import OperationalError

from alembic import context
from app.config import settings

LOCK_TIMEOUT = "3s"
STATEMENT_TIMEOUT = "60s"
LOCK_RETRIES = 5
LOCK_BACKOFF_SECONDS = (1, 2, 4, 8)

config = context.config
if not config.get_main_option("sqlalchemy.url"):
    config.set_main_option("sqlalchemy.url", settings.database_url)

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=None,
        literal_binds=True,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
        context.execute(f"SET statement_timeout = '{STATEMENT_TIMEOUT}'")
        context.run_migrations()


def _is_lock_timeout(exc: OperationalError) -> bool:
    return isinstance(exc.orig, psycopg.errors.LockNotAvailable)


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    for attempt in range(1, LOCK_RETRIES + 1):
        try:
            with connectable.connect() as connection:
                connection.exec_driver_sql(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
                connection.exec_driver_sql(f"SET statement_timeout = '{STATEMENT_TIMEOUT}'")
                connection.commit()
                context.configure(
                    connection=connection,
                    target_metadata=None,
                    transaction_per_migration=True,
                )
                with context.begin_transaction():
                    context.run_migrations()
            return
        except OperationalError as exc:
            if not _is_lock_timeout(exc) or attempt == LOCK_RETRIES:
                raise
            time.sleep(LOCK_BACKOFF_SECONDS[attempt - 1])


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
