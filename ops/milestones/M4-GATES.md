# Gates: M4 mobile foundation

OWNS: mobile/**, ops/**, .github/workflows/**

Scope: everything in prd/15 M4 and `M4-plan.md` S1-S8 is built, tested, and either proven by a gate below or handed off with the reason and the milestone that picks it up. S1's checks run as part of G3; S4-S8 add their gates when they start.

- [x] G1: S2, prd/08 §6.1, F2 - the API client: ten concurrent TOKEN_EXPIRED requests make one refresh and none signs out; sign-out only on REFRESH_TOKEN_INVALID / REFRESH_TOKEN_REUSED / ACCOUNT_DELETION_PENDING; one idempotency key per operation across retries; Retry-After; 426; a cold start restores the session; the SSE parser on every chunk split; the error mapping
  CHECK: npx jest --ci tests/api && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: mobile

- [x] G2: S3, prd/08 §7, prd/02 §7 - the outbox on real SQLite against a fake server with the backend's idempotency and version rules: 100 queued operations under network drops, lost responses and 503s sync with no duplicates and no losses (8 seeds); collapsing; strict per-entity order with up to 3 in parallel; Keep mine / Use theirs; the 10-minute and 30-day windows; the 25-day warning; the clock check; the pull merge; the flush triggers
  CHECK: npx jest --ci tests/offline && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: mobile

- [x] G3: the whole mobile app - tsc, eslint (incl. the S1 lint rules), every Jest suite, the generated API types current with backend/openapi/v1.json, and a Metro bundle for iOS
  CHECK: npx tsc --noEmit && npx eslint . && npx jest --ci && npm run types:check && npx expo export --platform ios --output-dir "${TMPDIR:-/tmp}/carefity-m4-export" && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: mobile

- [x] G4: CI (mobile, backend, api-contract) is green on every M4 pull request so far, #24 to #26
  CHECK: for pr in 24 25 26; do out=$(gh pr checks $pr --repo mohannad212/carefity 2>&1); echo "$out" | grep -qE "pass" || exit 1; echo "$out" | grep -qE "fail|pending" && exit 1; done; echo GATE_G4_OK
  EXPECT: GATE_G4_OK

- [ ] G5: S4, prd/08 §8-§9, Direction A (`M4-S4-direction.md`) - the Ledger tokens and the component library: every text/background pair meets WCAG AA in both schemes (macro colours 3:1 as graphics); `CalorieRing`, `MacroBar`, `RangeSlider`, `FoodClassPicker`, `CookingMethodPicker`, the six screen states, `Sheet` and `Button` render in light and dark, expose their state to screen readers, have 44 pt targets, and lay out at 200% text
  CHECK: npx jest --ci tests/theme.test.ts tests/components && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: mobile

- [ ] G6: S5, prd/08 §2-§3, prd/02 §4.4 - sign up and log in: the sign-up flow (name, email, password; birth date; the three required consents at the versions `/meta/config` names) sends one `POST /auth/register`; under 18 is refused on the phone with nothing sent; a retried register that gets `EMAIL_TAKEN` logs in with the same credentials; each server error lands on its field or as a plain message; log in, forgot password; a returning user is signed in from the keychain with no network; signing out (or a sign-out code from S2) clears the session, the cache and the outbox, after a warning when changes are unsynced; every auth screen has 44 pt targets and no literal strings
  CHECK: npx jest --ci tests/auth && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: mobile

- [ ] G7: S6 part 1, prd/08 §3, §4.1, §7 - Today and photo logging: the tabs with `+ Log` in the middle; Today's ring, macros and meals from `/days/{today}` plus meals saved on the phone and not yet synced (shown at once, marked "Not synced yet"); `+ Log` → Photo → shutter → Save is three taps on a confident item, with one `PUT /meals` carrying `recognition_id` and `chosen_label`; an uncertain item blocks Save until its food is chosen (a candidate, or search); offline, the photo waits on the phone, is recognised when the network returns and waits for the user's confirmation; a meal saved offline syncs once with no duplicate; food search starts a meal; 44 pt targets. Barcode, the meal editor and day history are S6 part 2
  CHECK: npx jest --ci tests/log tests/offline/photos.test.ts && echo GATE_G7_OK
  EXPECT: GATE_G7_OK
  CWD: mobile

## Evidence (2026-11-03, owner-approved CHECKs, run on `feat/m4-s3-outbox`)

- G1: GATE_G1_OK (4 suites, 62 tests)
- G2: GATE_G2_OK (2 suites, 30 tests)
- G3: GATE_G3_OK (tsc, eslint, 101 Jest tests, types current, iOS Metro export)
- G4: GATE_G4_OK (re-run 2026-11-03 after the #26 run finished; #24-#27 then merged into main)
