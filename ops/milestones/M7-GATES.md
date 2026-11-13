# Gates: M7 body

OWNS: backend/app/body/**, backend/inference/**, backend/scripts/eval_inbody.py, backend/scripts/eval_checkins.py, mobile/src/features/progress/**, mobile/modules/body-capture/**, mobile/.maestro/e2e-7-checkin.yaml, ops/**

Scope: everything in prd/15 M7 and `M7-plan.md` S1-S9 is built, tested, and either proven by a
gate below or handed off with the reason and who picks it up. The definition of done is AI-8
(`07 §2.5`), the `07 §4.6` gates, E2E-7, PR-2, PR-6 and PR-7 (`prd/14`). The per-step ledgers
(`M7-S1-GATES.md` ... `M7-S8-GATES.md`) hold the finer gates; this ledger runs each step's tests
as one gate, plus E2E-7, the whole suites and CI. The backend CHECKs need Postgres; the URL is the
owner's local one (as in `M6-GATES.md`), and CI sets its own.

- [x] G1: S1, the weight trend - the shared vectors on the server and the phone (within 1e-6 kg),
  the 90-day seed equal to the full history, one trend for `GET /weights` and the coach, the
  nightly job in each user's time zone
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/body/test_trend.py tests/api/test_body_trend.py && (cd ../mobile && npx jest --ci tests/progress/trend.test.ts) && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [x] G2: S2-S3, FR-B1 and the AI-8 harness - I1-I10, upload → job → readout → confirm with a
  stub model and the real worker, **nothing unconfirmed reaches the engine**, PR-2 for the sheet;
  the AI-8 scorer, gate maths, reconciliation and command line
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/body/test_inbody_unit.py tests/api/test_inbody.py tests/test_eval_inbody.py && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [x] G3: S4, FR-B4 and PR-2 - every server pose rule and its `PHOTO_REJECTED` reason (every
  failed check listed), a rejection or an analyzer outage stores nothing, the stored bytes carry
  no EXIF, the head blur, the stub analyzer accepting every photo shape (the three body models
  in the inference service need torch: `M7-S4-GATES.md` G5, run in the inference environment)
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/body/test_checkins_unit.py tests/body/test_pose_judge.py tests/api/test_checkins.py && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

- [x] G4: S5, FR-B5, PR-6 and PR-7 - alignment, free vs Pro comparing (`403 PRO_REQUIRED`),
  withdrawing `body_photos_store` deleting every file, the Anthropic clients refusing a body
  image before any network call and no import path from `body/checkins` to `coach/llm`, the sweeps
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/body/test_align.py tests/api/test_checkins_compare.py tests/api/test_consent_cleanup.py tests/body/test_body_image_guard.py tests/api/test_orphans.py && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend

- [x] G5: S6, FR-B3 (phone half) - the shared pose vectors give the same verdict on the phone
  (tolerance 1.0) and the server (1.2); the self-timer, the instant check (tilt first), the native
  contract falling back in Expo Go
  CHECK: .venv/bin/pytest -q -p no:warnings tests/body/test_pose_vectors.py && (cd ../mobile && npx jest --ci tests/progress/capture) && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: backend

- [x] G6: S7, the Progress tab - the chart, adding a weight, InBody upload/review/readout, a
  check-in end to end with injected images, free vs Pro comparing, delete and withdraw, 44 pt
  and 200 %
  CHECK: npx jest --ci tests/progress && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: mobile

- [x] G7: S8, the `07 §4.6` harness - the false-rejection, blur and p95 gate maths on a synthetic
  set through the real `service.process`, both reviewers required, 200 photos minimum, the
  command line skipping loudly with no set
  CHECK: .venv/bin/pytest -q -p no:warnings tests/test_eval_checkins.py && echo GATE_G7_OK
  EXPECT: GATE_G7_OK
  CWD: backend

- [ ] G8 OPEN: E2E-7 on the iOS simulator - a Release build of the app (with the `body-capture`
  module) against the local backend: log in, consent, three photos from the library, "Check-in
  saved", Progress shows it, the comparison opens. The photos (in `.maestro/media/`, gitignored)
  and the account are the owner's local ones, never committed. **Runs to the back photo, which
  the server rejects** (evidence below): it needs a back photo that passes §4.2's light rule
  CHECK: maestro --device "$SIM_UDID" test -e EMAIL="$E2E_EMAIL" -e PASSWORD="$E2E_PASSWORD" .maestro/e2e-7-checkin.yaml && echo GATE_G8_OK
  EXPECT: GATE_G8_OK
  CWD: mobile

- [x] G9: the whole backend - ruff, black, mypy, every pytest suite on Postgres, `openapi/v1.json`
  current
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app inference scripts/eval_inbody.py scripts/eval_checkins.py && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/python -m scripts.export_openapi --check && echo GATE_G9_OK
  EXPECT: GATE_G9_OK
  CWD: backend

- [x] G10: the whole mobile app - tsc, eslint, every Jest suite, the generated API types current
  CHECK: npx tsc --noEmit && npx eslint . && npx jest --ci && npm run -s types:check && echo GATE_G10_OK
  EXPECT: GATE_G10_OK
  CWD: mobile

- [x] G11: CI is green on every M7 pull request, #52 to #65 (#64 is the date-boundary fix M7 S8
  found on `main`)
  CHECK: for pr in 52 53 54 55 56 57 58 59 60 61 62 63 64 65; do out=$(gh pr checks $pr --repo mohannad212/carefity 2>&1); echo "$out" | grep -qE "pass" || exit 1; echo "$out" | grep -qE "	fail	|	pending	" && exit 1; done; echo GATE_G11_OK
  EXPECT: GATE_G11_OK

## Handoffs (the definition of done is not fully met without these)

- [ ] G12 ABANDON: AI-8 on the real model - `ANTHROPIC_API_KEY` and the owner's 60 clear + 20 hard
  sheets and 20 negatives, consented, redacted and typed twice (S3 G4).
- [ ] G13 ABANDON: the real `07 §4.6` run - the owner's 200 consenting sportswear photos, the
  inference service with the three body models, two reviewers; then the tuned threshold in
  `content/body/moderation_v1.yaml` (S8 G4).
- [ ] G14 ABANDON: p95 ≤ 4 s on real check-in photos under real storage - staging (O6) (S4 G7,
  S8 G5).
- [ ] G15 ABANDON: the rest of E2E-7 as prd/14 words it - **a failing photo per view** (the flow
  covers the passing ones), on the owner's iPhone with a development build, and on Android (no
  SDK or phone).
- [ ] G16 ABANDON: the instant check on the iPhone 12 in ≤ 1 s, with the owner's screen recording
  (S6 G7); FR-B3's "under 3 minutes on 4 test phones" (S6 G6); Android (S6 G5).
- [x] G17 DONE (required, prd/07 §2.1): PDF InBody exports through `expo-document-picker`
  ("Choose a PDF" on the upload screen; 10 MB checked on the phone, 1-5 pages by the server).
  The owner's phone runs a development build, which needs rebuilding to include it; until then
  the option is hidden rather than crashing on the missing native module (S7 G11).
- [ ] G18 ABANDON: InBody end to end on the phone - the worker with an Anthropic key (S7 G10).
- [ ] G19 ABANDON: "export my photos" in the data export (`07 §4.7`) - `POST /me/export` isn't
  built and no phase names it (S5 G7). Owner: which milestone builds the export.
- [ ] G20 ABANDON: the `body-trend` cron on staging (O6) (S1 G6); Pro's extra calibration point
  is a prd/06 change (S2 G5); the InBody explainers' clinician review (`12 §8`) (S2 G6).

## Evidence

Run on 2026-11-13 on `feat/m7-s9-closeout` (main after #65, plus this step's fixes), against the
local Postgres on 5432 for the tests and the Docker Postgres on 5433 for E2E-7. Not yet approved
by the owner as a ledger run.

| Gate | Result |
|---|---|
| G1 | 10 passed (server), 11 Jest (phone) |
| G2 | 90 passed |
| G3 | 63 passed (the stub regression test included) |
| G4 | 24 passed |
| G5 | the shared vectors pass on the server; 3 suites, 48 Jest tests |
| G6 | 11 suites, 97 Jest tests |
| G7 | 24 passed |
| G8 | **open**, see below |
| G9 | ruff, black, mypy (184 files) clean; **1418 passed, 50 skipped** in 2 min 35 s; `openapi/v1.json is current` |
| G10 | tsc and eslint clean; 42 suites, **400 Jest tests**; API types current. The first full run had 1 failure that three reruns didn't reproduce (400/400 each); it wasn't identified |
| G11 | #52-#65: api-contract, backend and mobile pass on all fourteen |

**E2E-7 (G8).** The app was built for the simulator (Release, iPhone 17, iOS 26.3, Xcode 27.2):
the `body-capture` module and MediaPipe compile, so S6 G4's blocker (the old macOS) is gone.
Maestro 2.12.1. The flow as S7 wrote it had never run, and needed six fixes before it reached the
check-in:

| Problem | Fix |
|---|---|
| `addMedia` with `${FRONT}`: Maestro resolves media paths when it reads the flow, before `-e` values | fixed paths, `media/*.jpg` next to the flow (gitignored) |
| `tapOn: "Email"` hit the label, not the input (both read "Email") | `index: 1` in `login.yaml` |
| The tap on "Log in" didn't land with the keyboard up | `hideKeyboard` first |
| iOS's "Save Password?" sheet hid the app | wait for "Today" or "Not Now", dismiss it |
| `clearState` keeps the Keychain, so the old session stayed signed in | `clearKeychain` first |
| The tab reads "Progress, tab, 5 of 5"; "New check-in" is below the fold; the picker's grid isn't where the flow tapped, and photos without an EXIF date all take the file's time, so their order is arbitrary | `Progress, tab.*`, `scrollUntilVisible`, picker cells chosen by their EXIF year (front 2001, side 2002, back 2003) |

It also found a **backend bug**: the stub analyzer ("accepts every photo") returned one fixed
pose in normalised coordinates, and the pose rules measure angles in pixels, so on a photo
narrower than 1:2 (the owner's are 947 x 2,048) the stub's own pose failed "arms away". Fixed
(`analyzer.fit_pose`, the pose keeps its 3:4 geometry in any frame) with a test for 12 shapes x
views.

With those fixes the run logs in, opens Progress, starts a check-in, and the front and side
photos pass. **The back photo is rejected** with "Avoid standing in front of a window"
(`backlit`: person 149 vs background 202 against a limit of 48 at tolerance 1.2), and the app
shows the hint with "Retake photo" and "Choose another from library", as B5 says. Under the stub
the "person" is the stub's pose, not the owner's, so this verdict is about the stub's box on that
photo, not a real one. "Check-in saved", Progress and the comparison weren't reached.

To close G8: a back photo that passes (or the real models: `pip install -e ".[inference]"` plus
the model files, which is a download), then the CHECK above. Each run logs in once, and login
allows 5 per email in 15 minutes (`LOGIN_PER_EMAIL`), so runs need spacing.
