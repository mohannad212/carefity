# Gates: M7 S6 the guided body-photo camera (FR-B3, phone half)

OWNS: mobile/src/features/progress/capture/**, mobile/src/i18n/en.json, mobile/tests/progress/capture/**, backend/tests/vectors/pose_frames_v1.json, backend/tests/vectors/make_pose_frames.py, backend/tests/body/test_pose_vectors.py, ops/milestones/M7-S6-GATES.md

Scope (owner, 2026-11-10: Xcode installed, carry on with the native path), in two halves:
- **S6a (G1-G3):** the `prd/07 §4.2` checks as pure TypeScript, fed by landmark frames; the capture state machine (steadiness, the 3-second countdown, auto-capture only when every check passes, the manual shutter); the ghost overlay's outline; the TypeScript interface the native module fills. The phone and the server judge the same recorded frames the same way (shared vectors, like S1's trend).
- **S6b:** the Swift module (`mobile/modules/body-capture`: Expo Modules API, MediaPipe Pose Landmarker lite at about 10 fps, the motion sensor, an image-injection hook for E2E-7) and an iOS development build. Needs the owner's OK for its downloads. **Android/Kotlin waits:** there's no Android SDK here, and the owner asked not to write native code nothing can compile.

- [ ] G1: the shared pose vectors - every recorded frame (a pass for each view and a failure for each rule) gets the same verdict from the phone's checks (tolerance 1.0) and the server's `pose.check`; with the server's tolerance 1.2, the frames just outside the phone's limits pass on the server
  CHECK: .venv/bin/pytest -q -p no:warnings tests/body/test_pose_vectors.py && cd ../mobile && npx jest tests/progress/capture/vectors.test.ts && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [ ] G2: the capture state machine - all checks pass and the landmarks stay within 1 % of the frame for 1.5 s → a 3-second countdown with a beep each second → one capture; any check failing or movement during the countdown cancels it; **no frame sequence with a failing check ever auto-captures** (a property test over random frames); the manual shutter captures at any time; the first failing check's hint is shown, in the server's order
  CHECK: npx jest tests/progress/capture && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: mobile

- [ ] G3: nothing else broke - the whole mobile suite, tsc, eslint; the backend suite
  CHECK: npx jest && npx tsc --noEmit -p . && npx eslint . && cd ../backend && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: mobile

## Handoffs

- [ ] G4 ABANDON: S6b, the native module and the iOS development build - waits for the owner's OK to download MediaPipe's pods (368 MB) and the lite model (5.8 MB), and the app's first native build.
- [ ] G5 ABANDON: Android - needs the Android SDK (and a phone for FR-B3's timing).
- [ ] G6 ABANDON: FR-B3's "under 3 minutes on 4 test phones" - one iPhone today.

Design choices to defend (S6a):
- **One rule set, two tolerances:** `checks.ts` is a line-for-line port of the server's `pose.py` (same order, same limits, same tie-break on the side view). The shared vectors state every verdict **by hand** for both tolerances, and the generator refuses to write a frame the server judges differently; the phone then has to match the same file.
- **Light isn't in the vectors**: the phone measures it from the camera's own statistics, the server from the stored image. It has its own tests on both tolerances.
- **Stillness is measured against an anchor** (where the person was when stillness began), not frame-to-frame, so a slow drift can't sneak past the 1 % rule. Any landmark of the nose and the body moving more than 1 % of the frame restarts it.
- **The countdown beeps at 3, 2, 1**, and capture happens at 3 s; a failed check or movement during it cancels it and stillness starts over.
- **The manual shutter always works**: the server repeats every check (B5), so a manual photo outside the limits is rejected there with the hint.
- **The ghost uses the server's stored landmarks** for the previous check-in's view, at 30 % opacity, leaving out segments with a hidden end.
- **The native contract** (`native.ts`) is `requireOptionalNativeModule('BodyCapture')`, so in Expo Go it's null and the screen offers the plain camera and the shutter.

## Evidence (development runs, 2026-11-10; the CHECKs above are not owner-approved yet)

- G1: the server's side, `tests/body/test_pose_vectors.py` 26 passed; the phone's side, `vectors.test.ts` 25 passed (24 frames, identical verdicts at 1.0 and 1.2).
- G2: `tests/progress/capture` 38 passed. The property run covers 300 seeded random sequences with failing frames mixed in, and checks that every capture had 4.5 s of passing frames before it (it captured more than 20 times, so it isn't vacuous).
- **Negative controls**, each a one-line break in the TypeScript, restored afterwards; all 9 caught:

  | Break | Caught by |
  |---|---|
  | The tolerance ignored | 6 tests (the server-side vectors) |
  | The arm angle measured from the vertical, not the torso | 12 tests |
  | The backlight check dropped | the light test (added because the property test shares `evaluate` and the vectors leave light out) |
  | The tilt check dropped | 2 tests |
  | Stillness never checked | the movement test |
  | No wait for stillness | 4 tests |
  | A failed check not cancelling the countdown | 2 tests |
  | Capture after 2 s instead of 3 | 2 tests |
  | The ghost keeping hidden limbs | the ghost test |

- Two of my test mistakes, fixed before the controls: two expectations assumed two beeps where the timeline only allows one, and an apostrophe in a single-quoted test title stopped the suite from parsing.
- G3-style run: mobile 352 passed, tsc and eslint clean; backend 1482 passed, 48 skipped (pytest exit 0); ruff clean after two long lines were wrapped.
- **One unexplained run:** the first full mobile run had 17 failures in 2 suites. That run's output kept only the summary, so the suites aren't known. Three full runs right after passed 352/352. It matches the earlier note that the mobile suite fails spuriously under load, but that isn't proven.
