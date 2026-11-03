# M1 plan: database baseline

**Specs:** `prd/01` (all), `prd/14 §3` (DB suites), `prd/11 §3, §5.1`, and the items moved
here from M0 (`prd/15` M0)
**Working agreement (`15 §9`):** one PR-sized step at a time (≤ ~400 changed lines,
hand-written). Each step: design → implement → tests → owner review → merge.

## Definition of done (`15` M1)

DB-1 to DB-3 and DB-5 to DB-16 are green in CI against Postgres 17 (`14 §3`). DB-5 and DB-15
were pulled forward, because the schema and Q30 already allowed them. DB-4 (account deletion
end to end, within 5 s on the volume seed) finishes in M2 with the deletion job.

## How the new schema sits next to GP2's

- **A fresh Alembic history** (`01 §18`): GP2's `0001_initial_schema` and `0002_user_anthropometrics`
  are removed (they stay in the GP2 repo), and `0001_baseline` is built up across steps S2–S6.
  Nothing is deployed yet, so editing `0001_baseline` between steps is safe. **It's frozen once
  M1 closes**, and every later change is a new migration.
- GP2's ORM models in `app/db/models.py` and their SQLite tests stay as they are. M2 and M3
  replace them domain by domain. The new schema is defined as SQL in the migration, and the
  ORM mapping for each domain arrives with the code that uses it.
- DB suites live in `tests/db/` and run only when `TEST_DATABASE_URL` points at Postgres 17.
  CI always sets it. Locally they're skipped unless a Postgres is available.

## Steps

| # | Step | What changes | Tests |
|---|---|---|---|
| S1 | **Core utilities** (from M0, `01 §2.2, §2.6`) | `app/core/uuid7.py` (`uuid-utils`) and the client-ID check (version 7, −30 days … +5 min), `app/core/logging.py` (`structlog` JSON, request id), `app/db/naming.py` (`MetaData` naming convention), and new settings (`test_database_url`, `log_json`) in `app/config.py` | UUIDv7 version bits and ordering, client-ID window edges, the naming convention's output for pk/fk/ck/ux/ix, the log line's JSON shape |
| S2 | **Postgres harness and baseline frame** (`01 §3.1, §14, §16.1, §18`) | CI `postgres:17` service and `TEST_DATABASE_URL`; `tests/db/conftest.py` (migrate a scratch DB, a transaction per test); the fresh Alembic env; the migration helper (`lock_timeout '3s'` + 5 retries); `0001_baseline` part 1: extensions (`citext`, `pgcrypto`, `pg_trgm`), the 8 schemas, `ops.touch_updated_at()`, `ops.ensure_partitions()`, roles; CI `squawk` + migrations up/down/up (DB-14); `docker-compose.yml` + `infra/README.md` (**documented, never started without the owner's say-so**) | DB-14 (up/down/up on an empty DB), `ensure_partitions` makes 3 months (DB-13 part 1) |
| S3 | **`identity` and P0 `ops`** (`01 §3, §10.1, §10.2, §10.5, §10.9, §16.2`) | app_user, auth_identity, device, refresh_token, one_time_token, consent_event, staff_role; ops.job, object_gc (+ trigger), idempotency_key, rate_limit; row-level security policies and the `app.user_id` setting | DB-1, DB-2 and DB-3 for these tables; DB-11 (4 workers, 1,000 jobs, the reaper). **Q25 (take ready jobs) and the reaper are pulled forward from S8**, because DB-11 needs them. Also the pre-sign-in lookup functions (`01` Resolved questions). |
| S4 | **`nutrition` and `ml`** (`01 §5, §6`) | food, food_barcode, label_food_map, meal, meal_item, daily_summary, target (**its FK to `training.plan` is added in S5**), user_food_recent, recipe_ingredient; model_version, label, recognition_event (monthly partitions), training_sample; Food-101 label seed rows; the meal write path (`app/db/queries/meals.py`, `01 §15.1`) | DB-1, DB-2 and DB-3 (composite FK) for these tables; **DB-5** (the schema half: deleting a user whose meals use their custom food); DB-7 (daily-summary race); DB-8 (moving meals in opposite directions, no deadlock, with a deadlocking control) |
| S5 | **`training` and `body`** (`01 §7, §8.1–§8.3`) | exercise, program_template, plan, plan_session, plan_exercise, workout, workout_set, exercise_progress; weight_entry, trend_daily, inbody_result, checkin, photo; **the `nutrition.target → training.plan` FK**; `activate_plan` (`app/db/queries/training.py`) | DB-1, DB-2 and DB-3 for these tables; DB-9 (one active plan, plus a 2-way activation race); what `app_readonly` may not see |
| S6 | **`coach`, `billing`, remaining `ops`** (`01 §4, §8.4–§8.5, §9, §10.3–§10.8`) | coach profile/screening/injury/food_exclusion/message (partitioned)/api_turn (partitioned)/context_state/memory_fact/safety_event/weekly_review; billing plan_limit (+ seed)/entitlement/subscription/provider_event/usage_counter/ad_reward; ops notification, prompt_impression, notification_preference, ai_usage_event (partitioned), audit_log, sync_tombstone | DB-1 and DB-2 for these tables; the grants that narrow the API's writes; DB-6 (quota: 20 parallel at limit 5 → exactly 5); DB-10 (webhook order); DB-13 (partition runway alert, retention drops); DB-16 (`api_turn` byte-identical JSON); queries Q7 (use a quota unit), refund, the shared ad cap and the webhook-order guard (`app/db/queries/billing.py`); `ops.partition_runway()` and `ops.drop_partitions_older_than()` |
| S7 | **Named queries Q1–Q17** (`01 §12`) | `app/db/queries/` for nutrition (Q1–Q5), billing (Q6), identity (Q8, Q9 with reuse detection), coach (Q10, Q11) and training (Q12–Q17); `app/db/rls.py` (`set_request_user`); `app/db/queries/catalogue.py`, the Q-number list the EXPLAIN harness walks. (Q7 was done in S6.) | Each query returns the expected rows, in order, as `app_api` and scoped to one user, over data that includes another user's rows |
| S8 | **Named queries Q18–Q35** (Q25 was done in S3) | `app/db/queries/` for body (Q18, Q19), foods (Q20 search as `UNION ALL`, Q21 GTIN normalisation, Q22, Q23), identity (Q24), ops (Q26–Q28, Q33, Q34), billing (Q29 inbox), sync (Q30), ml (Q31, Q32) and coach (Q35); the catalogue now lists Q1–Q35; CI runs on every PR, so stacked steps get checked | Each query returns the expected rows; **DB-15** (sync overlap) moved forward from M2/M3, with a control showing the change is lost without the overlap |
| S9 | **Volume seed and EXPLAIN harness** (`01 §13`) | `scripts/seed_volume.py` (50,000 users, 300,000 branded and 20,000 generic foods, ~500k meals and 1M items, ~600k sets, ~200k messages, plus one target user with 2 years of history; ~90 s); `tests/db/test_explain_plans.py` walks every catalogue statement as its production role, and the CI job sets `VOLUME_TESTS=1` | DB-12 on Q1–Q35 (no `Seq Scan` over 10k rows, buffer and time budgets), with a permanent control (a dropped index is caught); DB-14 on the seeded DB |
| — | **Close-out** | `ops/milestones/M1-report.md` and `M1-GATES.md` evidence | All of the DoD suites green on one CI run |

## Risks

- **The baseline is long** (≈ 60 tables). Splitting it by domain keeps each review readable.
- **The volume seed in CI** must stay under a few minutes. If it doesn't, the EXPLAIN job runs
  only when `alembic/**` or `app/db/queries/**` change.
- **Local feedback needs a Postgres.** The owner chooses how (see the question in the S1 PR).
