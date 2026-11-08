# Gates: M7 S2 InBody backend

OWNS: backend/app/body/inbody/**, backend/app/api/v1/body.py, backend/app/worker.py, backend/app/api/v1/sync.py, backend/alembic/versions/0012_inbody_keep_source.py, backend/content/body/**, backend/scripts/sweep_inbody_sources.py, backend/tests/body/**, backend/tests/api/test_inbody.py, prd/01-database.md, prd/02-api.md, render.yaml

Scope: FR-B1 except its evaluation half (`prd/07 §2.1-§2.4`, B1, B2, B8; `prd/02 §5.11`), and PR-2 for InBody sheets. The real extraction on real sheets and the §2.5 gates are S3 (AI-8) and need the key and the sheets.

What S2 adds or changes outside the InBody module:
- **`JobFailed`** (`app/worker.py`): a handler can end a job `failed` at once, with a user-facing `{code, message}` in `ops.job.result`. `GET /v1/jobs/{id}` shows that code; other failures still read `INTERNAL_ERROR`. `run_once` now also counts `failed`.
- **Migration 0012:** `body.inbody_result.keep_source boolean NOT NULL DEFAULT false`.
- **New dependency:** `pypdf>=6` (BSD), to count PDF pages and rewrite a PDF without its metadata.
- **New error code:** `INBODY_ALREADY_CONFIRMED` (409); `INBODY_UNREADABLE` as a job error. Both are in `prd/02 §3.2`.
- **Confirming needs `reviewed_fields`** to cover `fields_needing_review` (`409 CONFIRMATION_REQUIRED`). The spec said each flagged field must be confirmed or corrected; this is where the server enforces it.
- **The target is recomputed in the confirm transaction** for the active plan, rather than by a queued job: the user sees the Katch-McArdle target in the confirm response.

Design choices to defend:
- **The sheet's printed date wins over the upload's `measured_at`** when it parses; the source is recorded in `raw_extraction.measured_at_from`.
- **A value the database can't hold** (out of its CHECK range, or lean + fat more than 0.5 kg off the weight) stays out of the column and is flagged. The model's reading stays in `raw_extraction`, and `GET` returns it as `extracted` for the review screen.
- **I9 is never blocking:** it sets `weight_mismatch` and is left out of `fields_needing_review`.
- **A model refusal reads as `INBODY_UNREADABLE`** (and is refunded): the user's next step is the same.
- **Unconfirmed readings lose their sheet 30 days after upload** (B2 minimisation; the spec only named confirmed ones).

- [x] G1: the validator and the upload, unit - I1-I10 each flag their fields (and a consistent sheet has none); lb to kg; unit and range problems; lean + fat beyond 0.5 kg kept out of the row; I6's typical band is a note; I9 isn't for review; PR-2 for photos (no EXIF, GPS or maker bytes, upright, 2,048 px) and PDFs (metadata gone, 5 pages at most); bad types, oversize and decompression bombs refused; the Claude request shape (structured output, effort medium, cached system prompt, image vs document block, no SDK retries, refusal)
  CHECK: .venv/bin/pytest -q -p no:warnings tests/body/test_inbody_unit.py && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [x] G2: FR-B1 on Postgres, with a stub model and the real worker - upload, the job, the readout, confirm: the weight entry (`source = 'inbody'`), today's target now `katch_mcardle`, metering; **nothing unconfirmed reaches the engine**; the stored sheet has no EXIF (PR-2); flagged fields block confirm until reviewed; corrections re-run the rules and are kept next to the raw read; version conflicts; `INBODY_ALREADY_CONFIRMED`; a non-InBody sheet fails as `INBODY_UNREADABLE`, refunded and deleted; errors retried 3 times then `SERVICE_UNAVAILABLE`, refunded; consent, the monthly quota, bad files at no cost; list, delete, the 30-day sweep (kept sheets stay)
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_inbody.py && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [x] G3: nothing else broke - the whole backend (ruff, black, mypy, every suite, OpenAPI current) and the app's API types current
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app inference && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/python -m scripts.export_openapi --check && cd ../mobile && npm run -s types:check && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

## Gate run (owner-approved, 2026-11-08)

The CHECKs ran as written on `feat/m7-s2-inbody`: G1 PASS (24 passed), G2 PASS (9 passed), G3 PASS (1331 passed, 48 skipped; lint, types, OpenAPI and the app's API types current).

## Evidence (development runs, 2026-11-08)

- G1: 24 passed. G2: 9 passed.
- **Negative controls**, each a one-line break in `service.py`, restored afterwards:

  | Break | Caught by |
  |---|---|
  | No consent check | the consent test |
  | No `reviewed_fields` check | the review test |
  | No re-encode (the raw upload stored) | the PR-2 unit test and the end-to-end test |
  | No refund | the unreadable test and the retry test |
  | No target recalculation | the end-to-end test |

  A first try at these controls ran with no script, so nothing was actually changed and all 33 passed. They were rerun with a real replace and every break was caught.
- G3: backend 1331 passed, 48 skipped (the opt-in volume tests and the live key); ruff, black and mypy clean; OpenAPI current. Two `test_deletion.py` tests compared `run_once`'s counts and were updated for the new `failed` count. Mobile: 314 passed, tsc and eslint clean, `api.gen.ts` regenerated and current.

## Finding from the owner's own sheets (2026-11-08)

The owner supplied 6 real InBody 370S tests (2023-07 to 2026-10) as photos and scans. No API key exists yet, so Sonnet's read wasn't run: the printed values were transcribed by hand (kept outside the repo in the session scratchpad, since they are personal health data) and run through the real code.

- **The validator agrees with all 6 real sheets.** No false flags; the margins are wide (BMR within 0.1 % of InBody's formula against a 2 % tolerance, water within 0.4 % against 6 %, lean + fat = weight to the printed 0.1 kg). The four 2023 sheets are flagged I8 (over 2 years old), as they should be.
- **PR-2 on real phone photos:** all 5 HEIC photos (converted to JPEG) carried GPS and maker EXIF; after `sanitise` none did.
- **Bug found and fixed:** InBody prints the test date in two orders on the same model (`2026.09.26. 14:06`, `11.07.2023. 18:51`), and the parser only read ISO, so **every** real date was unreadable. The reading silently took the upload time, so a 2023 sheet counted as measured today and slipped past I8. Now the model copies the date as printed (prompt rule 7), `app/body/inbody/dates.py` reads both orders, and an ambiguous (`04.09.2023`), unreadable or missing date is flagged `date:measured_at` for review. `PATCH` takes `measured_at` to set it. 23 tests added (the 6 real date strings among them); **negative control:** ignoring the printed date fails 2 of them.
- **A case for AI-8's negatives:** one of the owner's files is a re-typeset "Body Composition Report" with the same numbers as a real test but no InBody branding. Whether that counts as `is_inbody_report` (prd/07 §2.1 accepts InBody printouts and LookinBody exports) is the owner's call.

After the fix: backend 1348 passed, 48 skipped; OpenAPI and the app's API types regenerated; tsc clean.

## Handoffs

- [ ] G4 ABANDON: the real extraction (Sonnet 5.5 on real sheets) and AI-8's gates - S3 builds the evaluation; running it needs `ANTHROPIC_API_KEY` and the owner's 60 + 20 sheets.
- [ ] G5 ABANDON: Pro's "extra calibration point" for the adaptive engine (`07 §2.4`) - the adaptive estimate reads weigh-ins, and the reading's weight entry is one; anything more is a prd/06 change.
- [ ] G6 ABANDON: the explainer texts' review - `content/body/inbody_explainers_v1.yaml` is `reviewed_by: null` until the clinician (`12 §8`).
- [ ] G7 ABANDON: the screens (upload, review over the zoomed sheet, readout) - S7.
