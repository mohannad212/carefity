# Gates: M3 recognition and nutrition core

OWNS: backend/**, prd/**, training/**, ops/**, render.yaml, .github/workflows/**

Scope: everything in prd/15 M3 and the prd/03 decisions R1-R12 is built, tested, and either proven by a gate below or handed off with the reason and the milestone that picks it up.

- [x] G1: R7, F12 - USDA Foundation, SR Legacy and FNDDS import; every Food-101 label resolves (101/101) on the real release, composite dishes to FNDDS; a release that breaks a label commits nothing
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/nutrition/test_usda_import.py && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend
  EVIDENCE: automatic-evidence=v1; definition-sha256=e751c82517f55318627abf60dde0d068bdaa7eebf73d4c10e9ebe33bba79919a; exit=0; EXPECT=matched; output-sha256=8e490c28052a58044969c8061a9611c0a9d925e3b139f3d532a4f10531c5d5c3; output-bytes=110; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname/backend; path=742828faf773/18 entries

- [x] G2: F16, FR-N6 - Open Food Facts import (streamed, checks, archive after 3 misses) and barcode lookup: p95 under 300 ms on imported products, at most 10 live calls under 100 unknown barcodes a minute
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/nutrition/test_off_import.py tests/api/test_barcode.py && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend
  EVIDENCE: automatic-evidence=v1; definition-sha256=baf70f246ef38b827e6bd467ba59034bda83a18e815622d57a543ae20ec3a8f1; exit=0; EXPECT=matched; output-sha256=0b7cc621ad552eb5812997519155651e2c20b491969bc5dbf4aae872558bcd36; output-bytes=110; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname/backend; path=742828faf773/18 entries

- [x] G3: FR-N7, FR-N8 - search ranking with branded products hidden unless asked for; custom foods; a recipe's per-100 g values equal the weighted sum of its ingredients within 0.1
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_foods.py && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend
  EVIDENCE: automatic-evidence=v1; definition-sha256=0e5d75a117ff85ba57e7c2145aa1784aa40821519703b3dc221cf111b3aafd91; exit=0; EXPECT=matched; output-sha256=dfb74184ee79bb391e33a96d78c0b305f5e52058756974f7748064039ddc8007; output-bytes=110; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname/backend; path=742828faf773/18 entries

- [x] G4: DB-7, DB-15, D18 - meals, days, sync and jobs through the API: ten overlapping saves add up; a late commit with an older updated_at still syncs; editing a food never changes a logged meal
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_meals.py && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend
  EVIDENCE: automatic-evidence=v1; definition-sha256=38bb0a9a999d76211431fa7eabe58205095cc68e161d43eb266ec3df85546f6c; exit=0; EXPECT=matched; output-sha256=a222f508e9634fe5ee05b314eea9a2c13d456ce6d45cd02537c95beea1a1c49e; output-bytes=110; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname/backend; path=742828faf773/18 entries

- [x] G5: DB-12 - EXPLAIN plans for Q1-Q35 (including Q1-Q5, Q20-Q23, Q30-Q32) on the volume seed, with M3's search function
  CHECK: VOLUME_TESTS=1 TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/db/test_explain_plans.py && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: backend
  EVIDENCE: automatic-evidence=v1; definition-sha256=99376bc8e978360c0002aa3d07275430e81b47f8e768d414b7a0b7126a0921d1; exit=0; EXPECT=matched; output-sha256=a8bbd4810f1daaade65ba34650b074d674b1ce05334a8d3feb2894ea6672aef1; output-bytes=122; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname/backend; path=742828faf773/18 entries

- [x] G6: F18, F11, R1, R8, R10, R11, FR-X3 (local) - the inference service: food regions, the registry refuses a tampered artifact, promotion and rollback are one transaction, two instances serve a promotion within the poll, no model without a manifest, the API process imports neither torch nor cv2
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/inference/test_service.py && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: backend
  EVIDENCE: automatic-evidence=v1; definition-sha256=f751233f8ac5ec813e25f7cb51b687a94bbdb3d6762437979d120ec50af16152; exit=0; EXPECT=matched; output-sha256=a39c85495741e7caf96630c07310569e3afef01f866635230447453d381c0c1f; output-bytes=110; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname/backend; path=742828faf773/18 entries

- [x] G7: FR-N1 (local photos) - GP2's real weights, registered and served, give the offline model's answers on the 6 photos in backend/data/weighed (needs the weights in backend/models; none may be skipped)
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/inference/test_real_models.py
  EXPECT: 6 passed in
  CWD: backend
  EVIDENCE: automatic-evidence=v1; definition-sha256=924b01a7bfc26099d0b2dfc6bcac480b513c8697eb8831e515ac1b12f9c843bc; exit=0; EXPECT=matched; output-sha256=04620a329ce3d0bc051b609c3b0c8c395cdbb901f0894aff64604cd47d4b24f1; output-bytes=99; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname/backend; path=742828faf773/18 entries

- [x] G8: R9 (code) - temperature scaling recovers a known over-confidence and brings ECE under the 0.05 gate without changing any ranking
  CHECK: .venv/bin/pytest -q -p no:warnings tests/inference/test_calibration.py && echo GATE_G8_OK
  EXPECT: GATE_G8_OK
  CWD: backend
  EVIDENCE: automatic-evidence=v1; definition-sha256=36987f4a08b034fcb658808918be242ed816e7b59b23164cdcad664e48bac93d; exit=0; EXPECT=matched; output-sha256=f84129909a639f7f98b40af6e32e226a54bbdac09e2ef4106b60b989d623a197; output-bytes=109; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname/backend; path=742828faf773/18 entries

- [x] G9: F10, FR-N2, R2-R6, R12, PR-1 - POST /v1/recognitions: the decision table; each prd/03 §5.5 failure mode's quota effect; the Claude request shape; region and whole-plate modes; no photo stored without images_train consent; stored photos lose their EXIF
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_recognitions.py && echo GATE_G9_OK
  EXPECT: GATE_G9_OK
  CWD: backend
  EVIDENCE: automatic-evidence=v1; definition-sha256=f6b9419f672cd75659ced84936f22742fbb0a7dcc550bb4edc34a3ed11e175e7; exit=0; EXPECT=matched; output-sha256=26e479a6d3c32475e009cc9582e2e4875f1d80df3c4c52dbef5375b33ab514e8; output-bytes=110; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname/backend; path=742828faf773/18 entries

- [x] G10: prd/11 §5-§7 - Sentry never sends personal data; the weekly recognition report raises both alerts and records its cron row; the USDA release check sees only newer releases; storage keys can't escape; the photo checks match OpenCV's blur measure
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/test_sentry.py tests/nutrition/test_crons.py tests/test_storage.py tests/test_quality.py && echo GATE_G10_OK
  EXPECT: GATE_G10_OK
  CWD: backend
  EVIDENCE: automatic-evidence=v1; definition-sha256=5a96318f8beb13776caa797490cf9d846f0b55029c886aaa40e36845dcd26ef1; exit=0; EXPECT=matched; output-sha256=0f2d196b0cad9d2a8eac34d40c1c92b97bd7b6e76284d329c48d731e344cda0f; output-bytes=111; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname/backend; path=742828faf773/18 entries

- [x] G11: the whole backend - ruff, black, mypy (app and inference), squawk on every migration, the committed OpenAPI file current, and the full test suite
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check -q . && .venv/bin/mypy app inference && PATH=$PWD/.venv/bin:$PATH scripts/squawk_migrations.sh && .venv/bin/python -m scripts.export_openapi --check && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && echo GATE_G11_OK
  EXPECT: GATE_G11_OK
  CWD: backend
  EVIDENCE: automatic-evidence=v1; definition-sha256=fba654494b45a3a63a180589a85a0d25bc427b2833a0b52b3be60c4010f00812; exit=0; EXPECT=matched; output-sha256=86d26797f5a0dfed6b14a943c0f2a1589b748c30b6a8d58fe5cfad4d2a33f888; output-bytes=1378; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname/backend; path=742828faf773/18 entries

- [x] G12: CI (backend and api-contract) is green on every M3 pull request, #17 to #23
  CHECK: for pr in 17 18 19 20 21 22 23; do out=$(gh pr checks $pr --repo mohannad212/carefity 2>&1); echo "$out" | grep -qE "pass" || exit 1; echo "$out" | grep -qE "fail|pending" && exit 1; done; echo GATE_G12_OK
  EXPECT: GATE_G12_OK
  EVIDENCE: automatic-evidence=v1; definition-sha256=5870f58ba3b41e168e6d98d06159f9dc4012f22023ba90a6a18f08a36bdca672; exit=0; EXPECT=matched; output-sha256=858fa1dab5cb89c97144cba2857af4d8674c4026b6bec7d159504c27ad85cb33; output-bytes=12; shell=/bin/sh; cwd=/Users/mohannadalhemsi/Desktop/appname; path=742828faf773/18 entries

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
