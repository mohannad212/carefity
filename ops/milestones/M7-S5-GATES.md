# Gates: M7 S5 the vault, comparing, deletion (FR-B5, PR-6, PR-7)

OWNS: backend/app/body/checkins/**, backend/app/api/v1/checkins.py, backend/app/identity/consent_cleanup.py, backend/app/jobs.py, backend/app/core/body_images.py, backend/app/recognition/fallback_llm.py, backend/app/body/inbody/extract.py, backend/app/coach/llm.py, backend/app/storage.py, backend/app/ops/orphans.py, backend/scripts/run_object_gc.py, backend/scripts/sweep_orphans.py, render.yaml, backend/tests/body/test_align.py, backend/tests/body/test_body_image_guard.py, backend/tests/api/test_checkins_compare.py, backend/tests/api/test_consent_cleanup.py, backend/tests/api/test_orphans.py, prd/02-api.md, prd/07-body.md, ops/milestones/M7-S5-GATES.md

Scope: `prd/07 §4.7-§4.8`, `02 §5.12` item 5, `14` PR-6 and PR-7, `01 §10.2`'s weekly sweep. The app screens are S7.

Found while planning (both existed before M7):
- **Withdrawing a data consent deleted nothing.** `PUT /v1/me/consents/{body_photos_store|images_train}` queues a `delete_consented_data` job, but no handler was registered, so the job waited forever.
- **Nothing ran the object cleanup.** The triggers queue every deleted row's files in `ops.object_gc` (M1), but no cron or job called `object_gc.sweep`, so no queued file was ever removed from storage.

- [x] G1: alignment, unit - for any two poses (different distances, positions and image sizes) the crop boxes have the same aspect ratio, put the mid-hip at the same place, and make the nose-to-mid-ankle heights equal within 3 % once each crop is scaled to the same output height; a view without landmarks has no alignment
  CHECK: .venv/bin/pytest -q -p no:warnings tests/body/test_align.py && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [x] G2: comparing, on Postgres (FR-B5) - free users may compare only their first complete check-in with their latest; **every other free pair is `403 PRO_REQUIRED`** with `upgrade_prompt_key: compare_any_checkins`; Pro may compare any two; both must be complete; the answer has both check-ins' signed URLs and an `alignment` per view; another user's check-in is a 404
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_checkins_compare.py && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [x] G3: PR-7, on Postgres with the real worker - withdrawing `body_photos_store` (with `confirm_delete`) deletes every check-in photo row and, after the object cleanup runs, **every file is gone from storage**; the check-in rows stay with their dates; an upload racing the withdrawal stores nothing; withdrawing `images_train` deletes the training samples and the kept recognition photos, files included; another user's data is untouched
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_consent_cleanup.py && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

- [x] G4: PR-6 - the Anthropic clients (the recognition fallback, the InBody reader, the coach) refuse a body image before any network call, whether it arrives as bytes or as a Pillow image; and a static check finds no import path from `app/body/checkins` to `anthropic`, `app.coach.llm`, `app.recognition.fallback_llm` or `app.body.inbody.extract`
  CHECK: .venv/bin/pytest -q -p no:warnings tests/body/test_body_image_guard.py && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend

- [x] G5: the sweeps, on Postgres - the object cleanup cron deletes queued files; the weekly orphan sweep deletes objects under `u/` older than 24 hours that no row references and nothing has queued, and keeps referenced, recent and non-user objects
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_orphans.py && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: backend

- [x] G6: nothing else broke - ruff, black, mypy, the whole backend suite, OpenAPI current, the app's API types current
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app inference && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/python -m scripts.export_openapi --check && cd ../mobile && npm run -s types:check && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: backend

## Handoffs

- [ ] G7 ABANDON: "export my photos" in the data export (`07 §4.7`) - `POST /me/export` (`02 §5.2`, P1) isn't built yet and no build phase names it; S5 doesn't add a photo-only export. Owner: which milestone builds the export.
- [ ] G8 ABANDON: the comparison screens (side by side, overlay slider, timeline) - S7.

Design choices to defend:
- **Free = the first complete check-in with the latest, in either order**; every other pair is `403 PRO_REQUIRED` (`details.feature` and `upgrade_prompt_key` both `compare_any_checkins`). Both must be complete. `from` in the answer is always the earlier one.
- **Alignment is one rule for every photo:** the crop is the person's nose-to-mid-ankle height ÷ 0.75 tall, 3:4, centred on the mid-hip. Scaled to a common height, both people are exactly the same size with the hips in the same place. A box may run past the photo (`padded: true`) and the app fills the margin, rather than the two photos being cropped differently.
- **A withdrawal deletes what existed when the user withdrew** (rows created up to the job's `created_at`): opting in again before the job runs keeps the newer photos. The check-in rows stay with their dates and go back to `capturing`.
- **An upload racing a withdrawal stores nothing:** consent (and age) are checked again in the transaction that inserts the photo, and the new files are deleted when it fails.
- **`images_train` keeps the recognition events' numbers** (the model's evaluation needs them) and drops only their photos (`image_object_key` set to null, which queues the file).
- **PR-6 is two defences:** a mark on the data (a `bytes` subclass and a flag in the Pillow image's `info`, surviving `copy`/`convert`/`resize`/`thumbnail`; a `u/*/checkins/` key counts too) that the recognition fallback, the InBody reader and the coach's request builder refuse before any call; and a static walk of the import graph from `app/body/checkins` (plus `app/api/v1/checkins.py` and `app/media.py`) that must not reach `anthropic` or any client, with a negative control in the test itself. **The coach refuses any image or document block**, body photo or not: it's text only.
- **The orphan sweep keeps** anything a row, the cleanup queue or a queued/running job's `object_key` names (an InBody sheet waiting for a stopped worker isn't an orphan), only sweeps `u/`, and holds no transaction while calling storage (`01 §15.3`). `Storage` gained `list(prefix)`.
- **The object cleanup runs every 15 minutes** (`run-object-gc`, `*/15`), up to 20 batches of 500, stopping early when only failures are left (retried next run). The orphan sweep is weekly (`20 3 * * 0`).

## Gate run (owner-approved, 2026-11-09)

The CHECKs ran as written at `29b7041` (merged main): G1 PASS (7), G2 PASS (5), G3 PASS (4), G4 PASS (6), G5 PASS (2), G6 PASS (ruff, black, mypy clean; 1456 passed, 48 skipped; OpenAPI and the app's API types current). #59's CI needed one re-run: `test_prescreen.py`'s p99 timing test measured 5.20 ms against 5 ms on the runner; S5 changed nothing under `app/coach/safety` or `tests/coach`.

## Evidence (development runs, 2026-11-09)

- G6-style run: backend 1456 passed, 48 skipped (pytest exit 0); ruff, black, mypy clean; OpenAPI and `api.gen.ts` regenerated and current.
- G1 7 passed, G2 5 passed, G3 4 passed, G4 6 passed, G5 2 passed; with the S4 check-in tests they share fixtures with, 42 passed.
- **Negative controls**, each a one-line break, restored afterwards (a real script file); all 14 caught:

  | Break | Caught by |
  |---|---|
  | Free users compare any pair | the free-tier test |
  | Incomplete check-ins compared | the completeness test |
  | The crop centred on the nose, not the hips | the alignment test |
  | The crop sized by the photo, not the person | 4 alignment tests |
  | The withdrawal handler unregistered | 3 PR-7 tests |
  | A withdrawal deleting photos taken after opting in again | the re-opt-in test |
  | No consent re-check at insert | the race test |
  | Kept recognition photos left behind | the `images_train` test |
  | The recognition fallback's guard removed | its PR-6 test |
  | The coach allowing image blocks | the coach PR-6 test |
  | The orphan sweep ignoring pending jobs | the orphan test |
  | The orphan sweep ignoring age | the orphan test |
  | The cleanup cron doing nothing | 3 tests |
  | `import anthropic` added to `body/checkins` | the static import check |

- Two of my own test mistakes, fixed before the controls: the re-opt-in test first backdated the job before the old photos (so it tested nothing), and sharing fixtures by import tripped ruff's F811; they're now assigned from `test_checkins`.
