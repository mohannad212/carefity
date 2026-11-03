# Gates: M3 recognition and nutrition core

OWNS: backend/**, prd/**, training/**, ops/**, render.yaml, .github/workflows/**

Scope: everything in prd/15 M3 and the prd/03 decisions R1-R12 is built, tested, and either proven by a gate below or handed off with the reason and the milestone that picks it up.

- [ ] G1: R7, F12 - USDA Foundation, SR Legacy and FNDDS import; every Food-101 label resolves (101/101) on the real release, composite dishes to FNDDS; a release that breaks a label commits nothing
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/nutrition/test_usda_import.py && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend
  EVIDENCE: pending

- [ ] G2: F16, FR-N6 - Open Food Facts import (streamed, checks, archive after 3 misses) and barcode lookup: p95 under 300 ms on imported products, at most 10 live calls under 100 unknown barcodes a minute
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/nutrition/test_off_import.py tests/api/test_barcode.py && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend
  EVIDENCE: pending

- [ ] G3: FR-N7, FR-N8 - search ranking with branded products hidden unless asked for; custom foods; a recipe's per-100 g values equal the weighted sum of its ingredients within 0.1
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_foods.py && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend
  EVIDENCE: pending

- [ ] G4: DB-7, DB-15, D18 - meals, days, sync and jobs through the API: ten overlapping saves add up; a late commit with an older updated_at still syncs; editing a food never changes a logged meal
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_meals.py && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend
  EVIDENCE: pending

- [ ] G5: DB-12 - EXPLAIN plans for Q1-Q35 (including Q1-Q5, Q20-Q23, Q30-Q32) on the volume seed, with M3's search function
  CHECK: VOLUME_TESTS=1 TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/db/test_explain_plans.py && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: backend
  EVIDENCE: pending

- [ ] G6: F18, F11, R1, R8, R10, R11, FR-X3 (local) - the inference service: food regions, the registry refuses a tampered artifact, promotion and rollback are one transaction, two instances serve a promotion within the poll, no model without a manifest, the API process imports neither torch nor cv2
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/inference/test_service.py && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: backend
  EVIDENCE: pending

- [ ] G7: FR-N1 (local photos) - GP2's real weights, registered and served, give the offline model's answers on the 6 photos in backend/data/weighed (needs the weights in backend/models; none may be skipped)
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/inference/test_real_models.py
  EXPECT: 6 passed in
  CWD: backend
  EVIDENCE: pending

- [ ] G8: R9 (code) - temperature scaling recovers a known over-confidence and brings ECE under the 0.05 gate without changing any ranking
  CHECK: .venv/bin/pytest -q -p no:warnings tests/inference/test_calibration.py && echo GATE_G8_OK
  EXPECT: GATE_G8_OK
  CWD: backend
  EVIDENCE: pending

- [ ] G9: F10, FR-N2, R2-R6, R12, PR-1 - POST /v1/recognitions: the decision table; each prd/03 §5.5 failure mode's quota effect; the Claude request shape; region and whole-plate modes; no photo stored without images_train consent; stored photos lose their EXIF
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_recognitions.py && echo GATE_G9_OK
  EXPECT: GATE_G9_OK
  CWD: backend
  EVIDENCE: pending

- [ ] G10: prd/11 §5-§7 - Sentry never sends personal data; the weekly recognition report raises both alerts and records its cron row; the USDA release check sees only newer releases; storage keys can't escape; the photo checks match OpenCV's blur measure
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/test_sentry.py tests/nutrition/test_crons.py tests/test_storage.py tests/test_quality.py && echo GATE_G10_OK
  EXPECT: GATE_G10_OK
  CWD: backend
  EVIDENCE: pending

- [ ] G11: the whole backend - ruff, black, mypy (app and inference), squawk on every migration, the committed OpenAPI file current, and the full test suite
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check -q . && .venv/bin/mypy app inference && PATH=$PWD/.venv/bin:$PATH scripts/squawk_migrations.sh && .venv/bin/python -m scripts.export_openapi --check && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && echo GATE_G11_OK
  EXPECT: GATE_G11_OK
  CWD: backend
  EVIDENCE: pending

- [ ] G12: CI (backend and api-contract) is green on every M3 pull request, #17 to #23
  CHECK: for pr in 17 18 19 20 21 22 23; do out=$(gh pr checks $pr --repo mohannad212/carefity 2>&1); echo "$out" | grep -qE "pass" || exit 1; echo "$out" | grep -qE "fail|pending" && exit 1; done; echo GATE_G12_OK
  EXPECT: GATE_G12_OK
  EVIDENCE: pending

- [x] G13: the real stack end to end on this machine - API and inference service as processes, GP2's weights from the registry, the real USDA import: the staging smoke test passes, recognition p95 is under 3 s
  EVIDENCE: 2026-11-03, M3 S7: `scripts/smoke_staging.py http://127.0.0.1:8000` printed ok for /ready, sign up, recognition (200), log the meal, day total, delete the throwaway account. 18 recognitions of the 6 weighed photos through the API: p50 1.21 s, p95 1.88 s; 5 of 6 labelled correctly at >= 0.69 with no confirmation; the soup photo (true lobster bisque) answered panna cotta at 0.36 and was correctly sent to confirmation, with the fallback skipped as unavailable (no API key).

- [ ] G14: AI-5 - the fallback evaluation gate on 300 labelled photos (prd/03 §5.7)
  EVIDENCE: pending
ABANDON: G14 needs O11's 300 labelled photos and an Anthropic API key; scripts/eval_fallback.py is ready and tested. The fallback ships behind LLM_FALLBACK_ENABLED and AI-5 moves to M6 under prd/15 S5.

- [ ] G15: staging - a deploy from render.yaml, the staging smoke test, and FR-X3 measured on staging
  EVIDENCE: pending
ABANDON: G15 needs O6 (Render, R2, Sentry accounts and the deploy secrets). The blueprint, images, workflow and smoke test exist; FR-X3 is proven locally by G6. Picked up as soon as O6 lands.

- [ ] G16: R9 measured - the current classifier's temperature fitted on the Food-101 validation split, ECE <= 0.05
  EVIDENCE: pending
ABANDON: G16 needs a Colab run over the Food-101 validation split (about 5 GB). training/calibrate.py is ready; the model is registered with temperature 1.0 and calibrated false until then.

- [ ] G17: the photo sets - FR-N3 on 50 mixed plates, FR-N1 on 20 photos, portion M1's card error <= 10% with 0 false positives on 300 photos
  EVIDENCE: pending
ABANDON: G17 needs the owner's photos (O11). M3 ran FR-N1 on the 6 photos available (G7); the card detector is wired (prd/04 M1) and the dead references are already out of the table (M2).

- [ ] G18: the first full Open Food Facts import (~8 GB)
  EVIDENCE: pending
ABANDON: G18 - the owner approved the USDA downloads only. The importer is proven on fixtures (G2); its first full run is the staging cron (needs O6).
