# Gates: M7 S1 the weight trend

OWNS: backend/app/body/**, backend/scripts/run_body_trend.py, backend/tests/body/**, backend/tests/vectors/**, backend/tests/api/test_body_trend.py, mobile/src/features/progress/trend.ts, mobile/tests/progress/**, render.yaml, ops/milestones/M7-*

Scope: FR-B2's trend half (`prd/07 §3`, B3; `prd/14 §6`): one EWMA everywhere, loaded the same way by every reader, written nightly to `body.trend_daily`, and matched by the phone through shared vectors. The Health-app half of FR-B2 (imports) is P2 (`07 §6`); `external_id` dedup is already proven in M5 (`tests/api/test_plans.py::test_a_retried_health_import_adds_nothing`).

**Finding fixed here.** Four readers loaded four history windows: the engine and the weekly job 60 days, the coach's `get_trends` and `GET /weights` only the range asked for. A short window restarts the EWMA on its first weigh-in. For a steady 10 kg loss over 120 days, the 7-day chart came out 0.35-0.66 kg below the engine's trend (measured). Now `app/body/trend.py` seeds every trend with 90 days before its window, which stays within 0.01 kg of the full history for any swing up to 100 kg (0.9^90 ≈ 7.6e-5).

- [x] G1: the shared vectors on the server - every case in `tests/vectors/trend_v1.json` (the trend and the weekly rate) within 1e-6 kg; the hand-worked 79.9 and 79.3851; Hypothesis: the 90-day seed equals the full history within 0.01 kg
  CHECK: .venv/bin/pytest -q -p no:warnings tests/body/test_trend.py && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [x] G2: the same vectors on the phone - `trend.ts` matches every case; the 3 % note
  CHECK: npx jest --ci tests/progress && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: mobile

- [x] G3: one trend for every reader, on Postgres - `GET /weights` over 7 days and the coach's `get_trends` give the trend the full history gives; the nightly job writes yesterday in each user's own time zone (UTC+14 included), leaves the weekly job's TDEE alone, changes nothing on a second run, reflects a late weigh-in, and skips users not weighed in 90 days
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_body_trend.py && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

- [x] G4: nothing else broke - the whole backend (ruff, black, mypy, every suite, OpenAPI current) and the whole mobile app (Jest, tsc, eslint, API types)
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app inference && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/python -m scripts.export_openapi --check && cd ../mobile && npx jest --ci && npx tsc --noEmit && npx eslint . && npm run -s types:check && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend

## Gate run (owner-approved, 2026-11-08)

All four CHECKs ran as written on `feat/m7-s2-inbody` at `96bb77c` (S1 is merged into it), so G4 also covers S2's code: G1 PASS (5 passed), G2 PASS (11 passed), G3 PASS (5 passed), G4 PASS (backend full suite plus mobile 314 passed).

## Evidence (development runs, 2026-11-08)

- G1 + G3: 10 passed. **Negative control:** with `SEED_DAYS = 0` (the old behaviour) 5 of the 10 fail: the seed property, the short window, the coach, and both nightly-job tests.
- G2: 11 passed. **Negative control:** with α = 0.11 on the phone, 8 of the 11 fail.
- G4: backend 1298 passed, 48 skipped (the opt-in volume tests and the live key), ruff, black, mypy and OpenAPI clean; mobile 314 passed in 32 suites, tsc, eslint and the types clean. A first mobile run, made alongside the 3-minute backend suite, had 43 failures. Two reruns on their own were 314/314, so it was load, not this change.

## Handoffs

- [ ] G5 ABANDON: the chart itself (dots, line, weekly rate text, the note) - S7, the Progress tab, built on `trend.ts`.
- [ ] G6 ABANDON: the `body-trend` cron on staging - needs O6.
