# Gates: M6 S10, the app's onboarding

OWNS: mobile/src/features/onboarding/**, mobile/src/navigation/**, mobile/src/i18n/en.json, mobile/tests/onboarding/**, mobile/.maestro/**, ops/milestones/M6-S10-GATES.md

Scope: `M6-plan.md` S10, `prd/05 §9` (the flow, the limits, the screening forms), `prd/08 §2` (Goal chat → Summary card → PAR-Q+ → ED screen → Body basics → Plan reveal), `prd/02 §5.4` (the onboarding routes), decision 4 (chat first, the M5 form kept under Settings). Every test drives the real navigator and API client against a fake `/v1`. The mobile CHECKs need no database.

Design (to defend):
- **Who sees it.** A signed-in account goes to onboarding while `/me` says `onboarding.completed` is false **and** `has_active_plan` is false. The M5 form never stamped completion, so without the second condition everyone who set up through the M5 form would be pushed back into onboarding. Once the plan is revealed and accepted, `/me` is read again and the app opens.
- **The summary card is the form.** `prd/05 §9` says every field on the summary is editable and the form covers every required field. So "Review my summary" (when the draft has nothing missing) and "Skip to the form" (always visible) open the same screen, pre-filled from the draft (`GET /onboarding`). The injuries and foods the chat drafted are listed for the person to keep or remove.
- **Body basics live on the same screen.** Height and sex go through `PATCH /me` (the engine needs the height); the first weight goes in `POST /onboarding/complete`.
- **The screening forms show the server's wording, unchanged.** The app renders `GET /screenings/{instrument}` as sent. Every question must be answered yes or no, and a development form says so on screen.
- **The chat streams like the coach's** (`streamSSE`, one idempotency key per message, "Tap to retry"), plus `profile_draft` events that fill the summary card live. Without a model (`COACH_UNAVAILABLE`), or after 30 messages, it points to the form.
- **Deviation, to defend:** the plan reveal shows every week but **no trial offer** on later weeks. The paywall arrives with billing in M8, and `prd/08 §5` bans an upgrade surface without the store's price and terms.

- [ ] G1: who sees onboarding - a new account (not completed, no plan) lands on the onboarding chat with the AI disclosure and "Skip to the form"; an account with an active plan (the M5 form) or a completed onboarding lands on Today
  CHECK: npx jest tests/onboarding/flow.test.tsx -t "G1" && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: mobile

- [ ] G2: the chat - a reply streams with its status line; `profile_draft` events fill the summary card live; "Review my summary" appears once nothing is missing; `COACH_UNAVAILABLE` leaves "Tap to retry" (same key) and offers the form; the 30-message limit sends the person to the form
  CHECK: npx jest tests/onboarding/flow.test.tsx -t "G2" && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: mobile

- [ ] G3: the summary form - pre-filled from the draft (from the chat, or from `GET /onboarding` after "Skip to the form"); drafted injuries and foods can be removed; a missing weight or height is explained before anything is sent
  CHECK: npx jest tests/onboarding/flow.test.tsx -t "G3" && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: mobile

- [ ] G4: the screening forms - the PAR-Q+ and ED questions appear in the server's exact wording; Continue needs every question answered; `POST /me/screenings` sends `{instrument, instrument_version, answers}` with booleans; the result message (and resources, when positive) is shown; a development form is marked as such
  CHECK: npx jest tests/onboarding/flow.test.tsx -t "G4" && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: mobile

- [ ] G5: completion and the plan reveal - chat → summary → both forms → `POST /onboarding/complete` (the profile, the kept injuries and foods with client ids, the weight with its time zone; height and sex via `PATCH /me`) → the plan reveal → activate → Today; `409 CONFIRMATION_REQUIRED` goes back to the missing form; a Pro plan job is followed until the plan exists; `plan_problem` is explained and still opens the app
  CHECK: npx jest tests/onboarding/flow.test.tsx -t "G5" && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: mobile

- [ ] G6: accessibility - every touchable on the chat, the summary form, a screening form and the plan reveal is at least 44 pt, and no text there caps its scaling below 200 %
  CHECK: npx jest tests/onboarding/flow.test.tsx -t "G6" && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: mobile

- [ ] G7: the E2E-1 Maestro flow is written - `mobile/.maestro/e2e-1-onboarding.yaml` parses as YAML and walks sign-up → the age gate → consents → the onboarding chat's disclosure → "Skip to the form" → both screenings → the plan reveal → Today
  CHECK: python3 -c "import yaml; list(yaml.safe_load_all(open('.maestro/e2e-1-onboarding.yaml')))" && grep -q "Skip to the form" .maestro/e2e-1-onboarding.yaml && grep -q "Start my plan" .maestro/e2e-1-onboarding.yaml && echo GATE_G7_OK
  EXPECT: GATE_G7_OK
  CWD: mobile

- [ ] G8: nothing else broke - the whole mobile suite, the type check, lint and the API types' freshness
  CHECK: npx jest && npm run -s typecheck && npm run -s lint && npm run -s types:check && echo GATE_G8_OK
  EXPECT: GATE_G8_OK
  CWD: mobile

## Findings

- **F1: the M5 form never marks onboarding complete.** `PUT /me/profile` leaves `onboarding_completed_at` empty, so `/me` says `completed: false` for everyone set up through it. Gating on `completed` alone would have pushed those people back into onboarding. The gate also needs `has_active_plan: false` (G1 tests both).
- **F2: holding the app until `/me` loads broke the keychain sign-in.** The first version drew nothing until `/me` arrived, which failed `tests/auth/flows.test.tsx` ("a returning user is signed in from the keychain with no network call"): offline or on a slow network, a returning user would see a blank screen. The app now opens at once and switches to onboarding when `/me` says so.
- **F3: going back to the form already on screen did nothing.** After a `409 CONFIRMATION_REQUIRED` on the ED form, `navigate` to the same route left its result up. Screening steps are now pushed as a fresh screen (G5 tests it).
- **Seen in the browser** (web build, local backend): an account with no plan and onboarding not done lands on the chat, with the disclosure, the summary card, the greeting and "Skip to the form", and the form opens. The backend on port 8000 answers `404` for `GET /v1/onboarding`, so it runs code from before M6 S6. The rest of the flow there needs a restarted backend (and the 0011 migration).

## Handoffs (need the owner; never faked)

- [ ] G9 ABANDON: E2E-1 run on phones against staging (S11) - needs staging, a key and phones.
- [ ] G10 ABANDON: the PAR-Q+ official wording (the lawyer, `12 §5`) and the ED screen's wording (the clinician, `12 §8`) - the app shows whatever the server sends, so the reviewed files replace the drafts with no app change.
- [ ] G11 ABANDON: the trial offer on the plan reveal - M8 (RevenueCat).
