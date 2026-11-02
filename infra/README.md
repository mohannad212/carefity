# Local infrastructure

Carefity's local development set-up (`prd/11 §3`). Staging and production run on Render and
are described in `render.yaml`, which arrives in M3.

## Postgres for the tests (default)

The DB suites in `backend/tests/db/` need Postgres 17. The owner's machine uses Homebrew:

```bash
brew install postgresql@17
brew services start postgresql@17      # stop with: brew services stop postgresql@17
```

Then run the tests with it:

```bash
cd backend
TEST_DATABASE_URL=postgresql+psycopg://$USER@localhost:5432/postgres .venv/bin/pytest -q
```

Each run creates its own `carefity_test_<random>` database and drops it afterwards. Without
`TEST_DATABASE_URL`, the DB suites are skipped and everything else still runs.

## The full stack with Docker (optional, never started automatically)

`docker-compose.yml` at the repo root runs these services:

| Service | Port | Stands in for |
|---|---|---|
| Postgres 17 | 5433 (5432 is the Homebrew one) | Render Postgres |
| MinIO | 9000 (API), 9001 (console) | Cloudflare R2 |
| Mailpit | 1025 (SMTP), 8025 (inbox UI) | Resend |

```bash
docker compose up -d          # only when you choose to; Docker Desktop must be running
docker compose down           # stop (add -v to delete the data volumes)
```

The credentials in the file are for local use only and are never used anywhere else.

## Migrations

```bash
cd backend
.venv/bin/alembic upgrade head           # uses DATABASE_URL
scripts/squawk_migrations.sh             # lint the migration SQL, as CI does
```

Every migration runs with `lock_timeout = 3s` (retried 5 times) and `statement_timeout = 60s`.
See `backend/alembic/env.py` and `prd/01 §18`.
