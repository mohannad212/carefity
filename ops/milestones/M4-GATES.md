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

- [ ] G7: S6, prd/08 §3, §4.1, §7 - the core loop: the tabs with `+ Log` in the middle; Today's ring, macros and meals from `/days/{today}` with this phone's unsynced changes on top (a new meal adds, an edit replaces, a delete hides; marked "Not synced yet"); `+ Log` → Photo → shutter → Save is three taps on a confident item, with one `PUT /meals` carrying `recognition_id` and `chosen_label`; an uncertain item blocks Save until its food is chosen (a candidate, or search); offline, the photo waits on the phone, is recognised when the network returns and waits for confirmation; a meal saved offline syncs once with no duplicate; food search starts a meal; barcode (scan or typed: found at its serving with the ODbL line; unknown, invalid and offline each offer search) (E2E-9 in Jest); the meal editor (one PUT with its `row_version` and the same item ids; delete, also offline); day history by cursor, grouped by day; 44 pt targets and 200% text on Barcode, the editor and History
  CHECK: npx jest --ci tests/log tests/offline/photos.test.ts && echo GATE_G7_OK
  EXPECT: GATE_G7_OK
  CWD: mobile

- [ ] G8: S7, prd/08 §3, §4.6, §6.1, §11, prd/14 PR-4, PR-5, PR-8 - settings and reporting: the name by `PATCH /me` with its `row_version` (re-read once on a conflict); the AI-fallback switch; `images_train` at its document version, withdrawing asks first and then sends `confirm_delete`; the required consents listed with their versions; delete account (wrong password refused; re-auth, `DELETE /me` with the one-use token, the phone wiped, Welcome says so; the renewing-subscription notice); a `426` replaces the app with Update required (E2E-10 in Jest); Sentry scrubbing through the real SDK (PR-4); the analytics allowlist rejects unknown and health properties (PR-5); in the EEA, UK and Switzerland PostHog isn't created before the `analytics` consent (PR-8); 44 pt targets and 200% text on Settings, Privacy and Delete account
  CHECK: npx jest --ci tests/settings tests/privacy && echo GATE_G8_OK
  EXPECT: GATE_G8_OK
  CWD: mobile

- [ ] G9: S8, prd/15 M4 "done when", prd/14 §7.2 - E2E-2, E2E-3, E2E-9 and E2E-10 pass as Maestro flows on the phones available, against staging. **Handed off:** needs O6 (staging deployed), an EAS account (development and `e2e-old-version` builds) and O10 (phones); E2E-2 also needs a staging fixture mode for recognition (see `M4-report.md`). The flows are in `mobile/.maestro/`; their Jest equivalents are in G7 and G8
  CHECK: cd mobile && maestro test .maestro/ -e EMAIL="$E2E_EMAIL" -e PASSWORD="$E2E_PASSWORD" -e API_URL="$STAGING_API_URL" && echo GATE_G9_OK
  EXPECT: GATE_G9_OK

## Evidence (2026-11-03, owner-approved CHECKs, run on `feat/m4-s3-outbox`)

- G1: GATE_G1_OK (4 suites, 62 tests)
- G2: GATE_G2_OK (2 suites, 30 tests)
- G3: GATE_G3_OK (tsc, eslint, 101 Jest tests, types current, iOS Metro export)
- G4: GATE_G4_OK (re-run 2026-11-03 after the #26 run finished; #24-#27 then merged into main)

## Evidence (2026-11-03, run on `claude/vibrant-cannon-dag62r`; G5-G8 CHECKs not yet owner-approved)

- G1: GATE_G1_OK (62 tests) · G2: GATE_G2_OK (36 tests, the photo queue added) · G5: GATE_G5_OK (50 tests)
- G3: GATE_G3_OK (tsc, eslint, 241 Jest tests in 22 suites, types current, iOS Metro export: 5.2 MB of Hermes bytecode, under the 8 MB budget)
- G6: GATE_G6_OK (34 tests) · G7: GATE_G7_OK (33 tests) · G8: GATE_G8_OK (25 tests)
- G9: not run (handed off, above)
