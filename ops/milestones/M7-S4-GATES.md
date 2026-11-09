# Gates: M7 S4 check-in server pipeline (FR-B4)

OWNS: backend/app/body/checkins/**, backend/app/api/v1/checkins.py, backend/app/media.py, backend/app/core/problems.py, backend/app/config.py, backend/app/main.py, backend/content/body/moderation_v1.yaml, backend/tests/body/test_checkins_unit.py, backend/tests/api/test_checkins.py, prd/07-body.md, prd/11-infrastructure.md, prd/12-security-privacy-legal.md, prd/13-costs-and-metrics.md, prd/02-api.md, ops/milestones/M7-plan.md, ops/milestones/M7-S4-GATES.md

Scope, split in two (owner, 2026-11-09):
- **S4a (this ledger's G1-G4):** the B6 amendment (no AWS: `Marqo/nsfw-image-detection-384`, Apache-2.0, in our inference service), and the whole API side of `prd/07 §4.3-§4.5` and `02 §5.12` items 1-4 and 6: consent and age checks, decode with the bomb guard, EXIF strip, upright, re-encode at 2,048 px, the server pose check (tolerance 1.2), the moderation decision, face and head blur, the 512 px thumbnail, store then insert, 5-minute signed URLs. The models are behind a `BodyAnalyzer` interface (the inference service's `POST /internal/v1/body/analyze`), stubbed in tests.
- **S4b (handoff G5-G6):** the real models in the inference service (MediaPipe Pose Landmarker full, MediaPipe Face Detector, the Marqo classifier; registry tasks, migration), p95 ≤ 4 s. Needs the owner's OK to download the packages and weights.
- Comparing check-ins is S5.

Owner decisions (2026-11-09): **`Marqo/nsfw-image-detection-384`** for B6 (Apache-2.0, checked on its model card; NudeNet ruled out as AGPL-3.0); detection evidenced by **the model card (unverified) plus the low cost of a miss** (photos are private to their owner); **`11` I4's AWS backups left open** for M8.

Design choices to defend:
- **The models run in the inference service**, not the API: torch, MediaPipe and timm are in the `inference` extra only. The API does everything else (decode, EXIF, blur, thumbnail, storage) with Pillow, so the API image stays small and a photo never leaves our infrastructure.
- **Server limits are the phone's loosened by 1.2** (deviations × 1.2, minimums ÷ 1.2, capped where a limit can't go further: 97 % height, 255 brightness). The phone's tilt can't be seen in pixels, so `too_tilted` uses the pitch and roll the phone reports in `capture_meta`; steadiness is a video rule and isn't repeated.
- **Light failures read `too_dark`** (the spec's closest reason; nearly always a window behind the person), with `details.check` = `light` or `backlit` so the app shows the right hint. Every rejection carries `details.check`, a small addition to `02 §3.2`.
- **No score means no photo:** a missing score, a malformed answer, or a moderation model other than the one `content/body/moderation_v1.yaml` pins is `503`, never a pass. Production refuses `BODY_ANALYZER=stub` at startup.
- **The blur is pixelation then a Gaussian:** the detail is gone, not hidden; the head region (never under 15 % of the person's height) is blurred on every view whatever the face detector found.
- **The stored landmarks are the server's**, in `capture_meta.server`, next to the phone's `capture_meta.client`: alignment and the ghost overlay use what the server measured, not what the app claimed.
- **Signed URLs:** R2 presigns; local storage serves `GET /v1/media/{token}` (HMAC-SHA256 under a key derived from `SECRET_KEY`, 5 minutes). The list returns thumbnails only; full-size URLs come from `GET /checkins/{id}`.
- **Never upscaled:** "a 2,048 px long edge" is a ceiling; photos under 480 px on the short edge are refused as `IMAGE_TOO_SMALL`.
- **Deleting one view of a complete check-in reopens it** (`capturing`): a check-in is three photos.
- **New code `CHECKIN_NOT_CAPTURING` (409):** adding a photo to a finished check-in. Added to `02 §3.2`.

- [ ] G1: the pure parts, unit - every server pose rule (one person, whole body, distance, front / side / back pose, light, tilt) passes a good pose and fails each bad one with its `PHOTO_REJECTED` reason, the 1.2 tolerance loosens each limit (a pose just outside the phone's limit passes, one outside the server's fails); the moderation threshold (at the line rejects, just under passes, no score refuses); the blur covers the head region from the landmarks on every view and the enlarged face boxes on front and side, and isn't reversible by sharpening (pixelated); PR-2: the prepared JPEG has no EXIF, GPS or maker bytes, is upright and at most 2,048 px; non-JPEG, oversize and bomb images refused; signed media tokens verify, expire after 5 minutes and fail when tampered; production refuses the stub analyzer
  CHECK: .venv/bin/pytest -q -p no:warnings tests/body/test_checkins_unit.py && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [ ] G2: FR-B4 on Postgres with the stub analyzer - create a check-in (next `sequence_no`, idempotent on its id); upload the three views; **a rejection (each reason) or an analyzer outage (503) stores nothing**: no object, no row; the stored bytes have no EXIF (PR-2); `face_redacted` is always true and `nudity_score` is stored; re-uploading a view replaces it and the old objects go to the cleanup queue; `CHECKIN_INCOMPLETE` lists the missing views; complete; list and get return signed URLs that serve the image with `Cache-Control: private, max-age=300` and stop working after 5 minutes; consent (`403 CONSENT_REQUIRED`), under 18 (`403 AGE_RESTRICTED`), another user's check-in is a 404; deleting a photo or a check-in removes the rows and queues the objects
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_checkins.py && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [ ] G3: nothing else broke - ruff, black, mypy, the whole backend suite, OpenAPI current, the app's API types current
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app inference && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/python -m scripts.export_openapi --check && cd ../mobile && npm run -s types:check && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

- [ ] G4: the spec no longer names AWS for moderation - no `Rekognition`, `MODERATION_EXPLICIT_MIN` or `moderation_labels` left in `prd/`
  CHECK: ! grep -rn "Rekognition\|MODERATION_EXPLICIT_MIN\|moderation_labels" ../prd | grep -v "replaces AWS Rekognition" && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend

## Handoffs

- [ ] G5 ABANDON: S4b, the real models in the inference service and p95 ≤ 4 s on the test machine - needs the owner's OK to download `mediapipe`, `timm` and the three weight files.
- [ ] G6 ABANDON: the `07 §4.6` gates (200 sportswear photos, 2 reviewers) - S8 builds the evaluation; the set is the owner's.

## Evidence (development runs, 2026-11-09; the CHECKs above are not owner-approved yet)

- G1: `tests/body/test_checkins_unit.py` 22 passed. G2: `tests/api/test_checkins.py` 18 passed.
- **Negative controls**, each a one-line break, restored afterwards (a real script file):

  | Break | Caught by |
  |---|---|
  | Nudity never rejected | the rejection test |
  | The raw upload stored (no re-encode) | the PR-2 unit and API tests |
  | No blur | the stored-photo blur test |
  | An analyzer outage swallowed and the photo stored | both outage tests (a first version of this control still re-raised the 503, so it changed nothing; redone as a real break) |
  | The 1.2 tolerance ignored | the tolerance API test and a unit test |
  | No consent check | the consent test |
  | No age check | the under-18 test |
  | A failed insert keeps the new objects | the failed-insert test |
  | The pose check skipped | 4 tests |
  | The head region skipped on the back view | 2 unit tests |
  | The threshold compared with `>` | the threshold test |
  | Media URLs never expire | the unit and API expiry tests |

- Two gaps found by reading the tests before the controls, then filled: nothing checked the **stored** photo was blurred (only `redact` directly), and nothing checked the service used its own tolerance (the stub's poses pass at 1.0 too).
- G3: backend 1427 passed, 48 skipped (pytest exit 0); ruff, black, mypy clean; OpenAPI regenerated and current; `api.gen.ts` regenerated, `types:check` current, `tsc` clean.
- G4: no `Rekognition`, `MODERATION_EXPLICIT_MIN` or `moderation_labels` left in `prd/` except the amendment note.
