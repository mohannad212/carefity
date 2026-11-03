# M1 report: database baseline

**Closed (pending CI on the last PRs):** 2026-11-02 · **PRs:** #2 to #6 merged, #7 (S6), #8 (S7),
#9 (S8) and the S9 PR open and stacked · **Gates:** `ops/milestones/M1-GATES.md`

## Result

The definition of done in `prd/15` M1 is met locally on Postgres 17.11:
- **DB-1 to DB-3 and DB-5 to DB-16 pass.** DB-5 and DB-15 were pulled forward from M2/M3.
- **DB-4 moves to M2,** as the spec says, because it needs the account-deletion job.

CI confirms each PR as its run completes (G5).

| Gate | Result |
|---|---|
| G1: DB suites | 314 passed |
| G2: DB-12, plans for Q1–Q35 on the volume seed | 45 statements within budget, plus a control showing a dropped index is caught |
| G3: DB-14 and squawk | up/down/up on empty and seeded databases; 0 squawk issues |
| G4: lint, format, types, tests | all clean; 842 passed |
| G5: CI on every PR | #2–#6 green; the rest pending |

## What exists now

- **All ~70 tables in `prd/01`,** in 9 domain SQL files run by `0001_baseline` as `app_owner`.
  Each has its `CHECK`s, composite foreign keys, row-level security, grants, clean-up
  triggers and monthly partitions.
- **35 named queries** in `app/db/queries/`, listed in `catalogue.py`, all proven on the
  volume seed.
- **The write paths with their concurrency rules:** meals and daily totals (DB-7, DB-8),
  plan activation (DB-9), quotas and ad bonuses (DB-6), out-of-order webhooks (DB-10), the
  job queue (DB-11), and the sync pull (DB-15).
- **The test harness:** a scratch database per run, a 50,000-user volume seed, CI with
  Postgres 17, squawk, and the EXPLAIN gate.

## The spec corrections this milestone found

All are recorded in `prd/01` Resolved questions:
1. Pre-sign-in lookups under row-level security: four `SECURITY DEFINER` id lookups.
2. `NO ACTION` alone doesn't avoid the RESTRICT trap in Postgres, so the food references are
   deferrable (caught by DB-5).
3. The day-summary insert inserted nothing for users without a target.
4. `char(n)` codes are now `text` with a format `CHECK`.
5. `app_readonly` needs `BYPASSRLS`, or it sees nothing.
6. Role attributes are always applied, not only when the role is created.
7. `ON CONFLICT` needs `SELECT` on the conflict columns.
8. Trigram search can't use its index under row-level security, so shared-food search runs
   in an owner function (caught by DB-12).

## Measured numbers

- **Volume seed:** about 90 s locally, for 50,000 users, 350,000 foods, 500,000 meals, 1M meal
  items, 600,000 sets and 200,000 messages.
- **Query times on the target user** (two years of history), warm: every statement except Q20
  under 3 ms. Q20 food search is 8–25 ms.

## Follow-ups

- **DB-4 in M2,** with the deletion job.
- **Approve unlazy's `gate-check.mjs`** to get machine-recorded evidence instead of manual
  entries.
- **Retarget the stacked PRs** to `main` as each base merges.
