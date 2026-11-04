# Gates: M5 plan engine and training

OWNS: backend/app/engine/**, backend/app/training/**, backend/content/**, backend/app/api/v1/**, mobile/src/**, ops/**

Scope: everything in prd/15 M5 and `M5-plan.md` S1-S10 is built, tested, and either proven by a gate below or handed off with the reason and who picks it up. The definition of done is `prd/06 §14-§15` and E2E-6. The backend CHECKs need Postgres; the URL below is the owner's local one (as in `M3-GATES.md`), and CI sets its own.

- [ ] G1: S1, prd/06 §3, §14.1-§14.2, FR-N9, F15 - energy and macro targets: the 12 hand-worked golden people (male, female, sex not stated; BMI 18-40; with and without lean mass); Hypothesis: kcal ≥ floor, deficit ≤ 25 %, rate ≤ 1 %/week, V2 within ±2 %, no deficit under `no_weight_loss_targets` / `pregnancy_mode` / BMI < 18.5, determinism; the stored `inputs` name the formula; `engine/core` imports nothing from `app.db` and never reads the clock (E2)
  CHECK: .venv/bin/pytest -q -p no:warnings tests/engine/test_targets_golden.py tests/engine/test_targets_properties.py tests/engine/test_purity.py && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [ ] G2: S2, prd/06 §4, §11, E3 - content: every exercise and template file validates against its schema; the template cross-checks (slugs exist, patterns match, every pattern has a bodyweight fallback); seeding twice changes nothing; a template without `reviewed_by` is refused, and `--dev-unreviewed` is refused in production; `GET /v1/exercises` with its ETag
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/engine/test_content.py tests/api/test_training_content.py && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [ ] G3: S3-S4, prd/06 §5, §7, §9-§10, §14.2-§14.3, FR-T2, FR-T3/T4 - the starter plan and progression: every template × 20 equipment and injury profiles (slots fillable, V7, V9); Hypothesis: V3/V4 never violated, the same input gives the same plan; a negative test for each validator rule; the starter plan in < 200 ms; the 10 scripted sessions give §9's loads; every increment, the reduction, bodyweight progressions, related-exercise seeding, Epley with RIR
  CHECK: .venv/bin/pytest -q -p no:warnings tests/engine/test_plans.py tests/engine/test_progression.py && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

- [ ] G4: S5-S6, prd/06 §12, prd/02 §5.3, §5.10, FR-N9 - the profile, plan and workout API on Postgres: one active plan, undo within 7 days, `409 PLAN_NOT_ACTIVATABLE`, the `plan_regen` quota (the first plan free); activation writes `nutrition.target` whose `inputs` name the formula (F15); Katch-McArdle only with a confirmed InBody ≤ 90 days; workouts with `row_version` conflicts, replaced sets, PR detection, and two simultaneous completions with no lost update; DB-12 Q12-Q17
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_plans.py tests/api/test_workouts.py tests/db/test_queries_q1_q17.py && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend

- [ ] G5: S8, prd/06 §3.6, §8, §10, §14.4, FR-T5 - weekly metrics, adaptive targets and block ends: synthetic users converge within ±7 % of the effective TDEE in 21 days (≥ 93 % of 1,200; see prd/06 Resolved questions) and the target never moves > 150 kcal a week; a 6-week simulated user gets exactly the table's changes, each undoable; changes < 50 kcal skipped; the A/B rotation; on Postgres the Sunday job, the review API and its undo (`409 UNDO_NOT_AVAILABLE`)
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/engine/test_weekly.py tests/engine/test_adaptive.py tests/api/test_weekly_review.py && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: backend

- [ ] G6: S9, prd/06 §6, §14.5, V16 - Pro personalisation and the swap: a stubbed model returning valid choices, out-of-space choices (one retry with the violations), malformed output, an error, a refusal and a timeout (each falls back to the deterministic plan); the SDK request shape and its metered cost; the hand-written sample replayed; on Postgres the job (retry, idempotence, `ops.ai_usage_event`), the no-key path, and the swap (`403 PRO_REQUIRED`, applied to every remaining session, `422`, `404`)
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/engine/test_personalise.py tests/api/test_personalise_swap.py && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: backend

- [ ] G7: S7, prd/08 §4.3, prd/14 E2E-6 in Jest - the Train tab and the workout session: an offline session end to end (the session in SQLite, set edits collapsed in the outbox, one PUT when the network returns); the rest timer (end time, notification, +15 s, skip); the profile form and plan build (following the S9 job); discard; 44 pt targets
  CHECK: npx jest --ci tests/train && echo GATE_G7_OK
  EXPECT: GATE_G7_OK
  CWD: mobile

- [ ] G8: S10 - GP2's `/api` is retired: the served app has only `/health` and `/v1` routes, and no GP2 module (`app/services`, `app/schemas`, `app/ml`, `app/deps.py`, `app/security.py`, `app/db/models.py`) is left
  CHECK: .venv/bin/python -c "from app.main import app; extra=[p for p in app.openapi()['paths'] if p != '/health' and not p.startswith('/v1/')]; assert not extra, extra" && test ! -e app/services && test ! -e app/schemas && test ! -e app/ml && test ! -e app/deps.py && test ! -e app/security.py && test ! -e app/db/models.py && echo GATE_G8_OK
  EXPECT: GATE_G8_OK
  CWD: backend

- [ ] G9: the whole backend - ruff, black, mypy, every pytest suite on Postgres, and `openapi/v1.json` current with the code
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app inference && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/python -m scripts.export_openapi --check && echo GATE_G9_OK
  EXPECT: GATE_G9_OK
  CWD: backend

- [ ] G10: the whole mobile app - tsc, eslint, every Jest suite, the generated API types current with `backend/openapi/v1.json`
  CHECK: npx tsc --noEmit && npx eslint . && npx jest --ci && npm run types:check && echo GATE_G10_OK
  EXPECT: GATE_G10_OK
  CWD: mobile

- [ ] G11: CI (mobile, backend, api-contract) is green on every M5 pull request, #31 to #38
  CHECK: for pr in 31 32 33 34 35 36 37 38; do out=$(gh pr checks $pr --repo mohannad212/carefity 2>&1); echo "$out" | grep -qE "pass" || exit 1; echo "$out" | grep -qE "fail|pending" && exit 1; done; echo GATE_G11_OK
  EXPECT: GATE_G11_OK

- [ ] G12: prd/15 M5 "done when", prd/14 §7.2 - E2E-6 (a workout session offline with the rest timer) passes as a Maestro flow on the phones available, against staging. **Handed off:** needs O6 (staging deployed), an EAS development build (Android: Maestro toggles airplane mode there) and O10 (phones). The flow is `mobile/.maestro/e2e-6-workout.yaml`; its Jest equivalent is G7
  CHECK: cd mobile && maestro test .maestro/e2e-6-workout.yaml -e EMAIL="$E2E_EMAIL" -e PASSWORD="$E2E_PASSWORD" -e API_URL="$STAGING_API_URL" && echo GATE_G12_OK
  EXPECT: GATE_G12_OK

- [ ] G13: FR-T1 - 150 catalogue exercises published, each with contraindications and a licence, and the 12 templates each with `reviewed_by`. **Handed off:** O8 (the certified coach). M5 runs on a 49-exercise, 5-template `source: carefity-dev` set; the coach's files replace it through `scripts/seed_exercises.py` and `scripts/publish_templates.py` (no `--dev-unreviewed`)
  CHECK: .venv/bin/python -c "from app.engine.content import load_content; c=load_content(); ex=list(c.exercises.values()); assert len(ex) >= 150 and all(e.contraindicated_regions is not None and e.source != 'carefity-dev' for e in ex), len(ex); assert len(c.templates) >= 12 and all(t.reviewed_by for t in c.templates), len(c.templates)" && echo GATE_G13_OK
  EXPECT: GATE_G13_OK
  CWD: backend

## Evidence (2026-11-04, run on `claude/vibrant-cannon-dag62r`; CHECKs not yet owner-approved)

- G1, G3, G8: passed (no database needed). G7: passed (in the full Jest run below).
- G9: ruff, black, mypy and `export_openapi --check` passed; pytest without a database: 345 passed, 647 skipped. The Postgres suites (G2, G4-G6, the rest of G9) need Postgres 17 (migration 0003 grants `MAINTAIN`), and only 16 is installed here; CI's `backend` job runs them on 17
- G10: tsc, eslint, types current, 261 Jest tests in 25 suites
- G11: CI green on #31-#38 (checked through the GitHub API)
- G12, G13: not run (handed off)
