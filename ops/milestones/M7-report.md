# M7 report: body

**Dates:** 2026-11-08 to 2026-11-13. **Plan:** `M7-plan.md`. **Gate ledger:** `M7-GATES.md`
(the per-step ledgers `M7-S1-GATES.md` to `M7-S8-GATES.md` hold the finer gates).
**Pull requests:** #52 S1 · #53 S2 · #54/#55 S3 · #56/#57/#58 S4 · #59/#60 S5 · #61 S6 ·
#62 photo upload and every failed check · #63 S7 · #64 the date-boundary fix on `main` · #65 S8 ·
S9 on `feat/m7-s9-closeout`.

## Result

M7 is **built and tested on a stub body analyzer and a stubbed InBody model**. What needs a real
model, the owner's photo and sheet sets, reviewers, staging or more phones is handed off below.
On 2026-11-13 ten of the eleven runnable gates passed (evidence in `M7-GATES.md`): **1,418
backend tests** on Postgres with ruff, black, mypy and the OpenAPI check clean; **400 Jest
tests** in 42 suites with tsc, eslint and the API types clean; CI green on every M7 pull
request, #52 to #65.

E2E-7 ran on the iOS simulator for the first time, against a Release build with the native
`body-capture` module. It reaches the third photo and stops there: the server rejects the back
photo on the light rule. It also turned up six flow bugs and one backend stub bug, all fixed
here.

The milestone's definition of done (prd/15 M7) is **not yet met**: AI-8 and the `07 §4.6` gates
need the owner's data sets and reviewers, and E2E-7 needs a passing back photo.

## The plan, step by step

| Step | Built | Proven by |
|---|---|---|
| S1 Weight trend | The EWMA trend and weekly rate on server and phone from shared vectors, the 90-day seed, the nightly job per time zone | G1 |
| S2 InBody backend | Upload → extraction job → validator (I1-I10) → readout → confirm; nothing unconfirmed reaches the engine | G2 |
| S3 InBody evaluation | The AI-8 scorer, gate maths, double-entry reconciliation, the CLI | G2 |
| S4 Check-in pipeline | Pose rules, moderation (Marqo NSFW, replacing AWS), head blur, EXIF strip, the three models in the inference service | G3 |
| S5 Vault | Alignment, free vs Pro comparing, withdrawal deleting every file (PR-7), body images refused by every Anthropic client (PR-6), the sweeps | G4 |
| S6 Capture | The §4.2 checks in TypeScript on shared vectors, the self-timer and instant check, the `body-capture` Swift module | G5 (Jest half); the module now compiles (S9) |
| S7 Progress tab | Chart, weights, InBody screens, check-ins, comparing, delete and withdraw, 44 pt and 200 %, the E2E-7 flow | G6 |
| S8 §4.6 harness | False rejection, blur review, p95, threshold sweep and group split, through the real `service.process` | G7 |
| S9 Close-out | E2E-7 on the simulator (six flow fixes, the stub fix), `M7-GATES.md`, this report | G8 (open), G9-G11 |

## The definition of done

| Item | Status |
|---|---|
| AI-8 InBody extraction | Harness **met** (G2); the real run **open** (G12): the key and the owner's 100 sheets |
| `07 §4.6` moderation and blur | Harness **met** (G7); the real run **open** (G13): 200 photos, two reviewers; p95 on staging **open** (G14) |
| E2E-7 | **Open** (G8): runs on the simulator to the back photo, which the server rejects (`backlit`); the front and side pass and the rejection hint shows. A failing photo per view, the iPhone and Android **open** (G15) |
| PR-2 EXIF removed | **Met** (G2 for the sheet, G3 for check-in photos: the stored bytes are inspected) |
| PR-6 no body photo to Anthropic | **Met** (G4) |
| PR-7 withdrawing consent | **Met** (G4, with the worker's cleanup) |

## Findings to defend or decide

- **E2E-7 had never run.** S7 wrote it without Maestro or a build, and six things in it were wrong
  (see `M7-GATES.md`). Two of them affect every flow through `login.yaml` (E2E-1, E2E-3, E2E-6,
  E2E-9, E2E-10): the label-vs-input tap and the Keychain. `login.yaml` is fixed for all of
  them, but `e2e-1` and `e2e-10` type into "Email" themselves and still have the label tap.
- **The stub analyzer rejected narrow photos** (fixed). Any local test with real phone photos on
  `BODY_ANALYZER=stub` hit it.
- **The light rule under the stub** judges the stub's pose box, not the person. A local
  rejection like the back photo's says little about a real one; the real models are the test.
- **The login limit** (5 per email per 15 minutes) throttles repeated E2E runs on one account.
  A dedicated test account per flow, or a test-only exemption, is the owner's call.
- **One Jest failure in one run** of the full suite didn't recur in three reruns and wasn't
  identified.
- **G17 is required** (owner, 2026-11-13): PDF InBody exports need a document picker and a new
  development build.

## Handoffs

| Gate | Needs | Who |
|---|---|---|
| G8 | A back photo that passes §4.2's light rule, or the real models installed locally | Owner |
| G12 | `ANTHROPIC_API_KEY`; 60 clear + 20 hard sheets and 20 negatives, typed twice | Owner |
| G13 | 200 consenting sportswear photos, the inference service with the body models, two reviewers | Owner arranges |
| G14 | Staging (O6) | Owner |
| G15, G16 | The iPhone with a development build and a screen recording; an Android SDK and phone; 4 test phones | Owner |
| G17 | `expo-document-picker` and a new development build | Next mobile step |
| G18 | The extraction worker with the key | Owner |
| G19 | Which milestone builds `POST /me/export` | Owner |
| G20 | Staging; a prd/06 change; the clinician (`12 §8`) | Owner |

## Known local state

- The backend on :8000 (tab c10) runs `main` plus this branch, on the Docker Postgres (5433) with
  `BODY_ANALYZER=stub`. `backend/.env` must be moved aside before pytest (it changes
  `meta/config`'s answer).
- The owner's local account has 3 unfinished check-ins from the E2E-7 runs (status `capturing`,
  front and side stored), beside its one complete check-in.
- The simulator "Carefity E2E iPhone 17" has the Release build and the three dated test photos.
  `mobile/ios` was regenerated with `pod install` (the project moved from `~/Desktop`).
- Maestro is in `~/.maestro/maestro/bin` and needs `JAVA_HOME=/opt/homebrew/opt/openjdk@17`.
