# Gates: M7 S7 the Progress tab (FR-B1 app half, FR-B2 display, FR-B3, FR-B5 app half)

OWNS: mobile/src/features/progress/**, mobile/src/features/settings/PrivacyScreen.tsx, mobile/src/navigation/**, mobile/src/i18n/en.json, mobile/tests/progress/**, mobile/tests/privacy/**, mobile/.maestro/e2e-7-checkin.yaml, ops/milestones/M7-S7-GATES.md

Scope (owner, 2026-11-13: "complete what's still missing from S7"), from `M7-plan.md` S7 and
`prd/07` §2.4, §3, §4.7-§4.8 and `prd/08` §2. Already done in #62 (B5 as amended 2026-11-13):
the check-in consent screen, the per-view instructions, camera or library photos with the
server's verdict (every fix listed), and the latest check-in on Progress. This step adds:

- [x] G1: the weight chart - raw entries as dots and the EWMA trend as a line, both from
  `trend.ts` (the same vectors as the server, so the chart and the engine agree); the weekly
  rate as text ("−0.4 kg/week"; none with fewer than 3 weigh-in days or under a week, as `weeklyRate`); the "daily weight
  changes" note when the latest entry is more than 3% off the trend; no chart with no entries
  CHECK: npx jest tests/progress/weight && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: mobile

- [x] G2: adding a weight - `PUT /v1/weights/{id}` with an id from the phone, `source:
  manual`, the measuring guidance ("same time, ideally in the morning…") shown the first time
  and then behind an info button; out-of-range values refused before sending; the chart
  refreshes after saving
  CHECK: npx jest tests/progress/weight && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: mobile

- [x] G3: InBody upload, review and confirm (FR-B1 app half) - a photo of the sheet (camera or
  library, JPEG) goes to `POST /v1/inbody`, the job is polled until it ends, an
  `INBODY_UNREADABLE` failure says so plainly and offers another photo; the review lists every
  value, **highlights each field in `fields_needing_review`** next to the sheet photo
  (zoomable), lets the user correct a value (`PATCH` with `row_version`) and confirm
  (`reviewed_fields` = every flagged field, `keep_source`); `weight_mismatch` asks "Is this
  your report?" before confirming; **nothing can be confirmed while a flagged field is
  unreviewed**; the free allowance (1 a month) is shown and an exhausted one explains when it
  resets
  CHECK: npx jest tests/progress/inbody && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: mobile

- [x] G4: the InBody readout - each confirmed value with its unit and the server's explainer
  (`content/body/inbody_explainers_v1.yaml`), no judgement words; Pro: a trend chart per value
  across confirmed readings; free: the chart is replaced by a locked note; the latest reading
  is summarised on Progress
  CHECK: npx jest tests/progress/inbody && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: mobile

- [x] G5: comparing check-ins (FR-B5 app half) - side by side with the server's `alignment`
  crops applied (both photos the same height and aspect); free: first vs latest only, and
  choosing any other pair opens the Pro sheet without calling the server; Pro: any two, the
  overlay slider and the timeline grid; neutral labels only ("Week 0 → Week 8"), no body words
  (B9)
  CHECK: npx jest tests/progress/compare && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: mobile

- [x] G6: deleting and withdrawing (PR-7 app half) - a check-in can be deleted after a
  confirmation (`DELETE /v1/checkins/{id}`); Privacy gets the `body_photos_store` switch, and
  switching it off asks for confirmation that every check-in photo will be deleted
  (`CONFIRMATION_REQUIRED` → confirm → `confirm_delete: true`), then Progress shows no photos
  CHECK: npx jest tests/progress/manage && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: mobile

- [x] G7: accessibility - every new screen's controls are at least 44 pt and its text survives
  200% font scaling (the shared helpers)
  CHECK: npx jest tests/progress/a11y && echo GATE_G7_OK
  EXPECT: GATE_G7_OK
  CWD: mobile

- [x] G8: nothing else broke - the whole mobile suite, tsc, eslint, the API types are current
  CHECK: npx jest && npx tsc --noEmit -p . && npx eslint . && npm run -s types:check && echo GATE_G8_OK
  EXPECT: GATE_G8_OK
  CWD: mobile

- [x] G9: the E2E-7 Maestro flow is written (consent → three photos from the injected images
  → Progress shows the check-in → compare). Running it needs a development build on a device
  or simulator with images in the library.
  CHECK: test -s .maestro/e2e-7-checkin.yaml && grep -q "New check-in" .maestro/e2e-7-checkin.yaml && echo GATE_G9_OK
  EXPECT: GATE_G9_OK
  CWD: mobile

## Handoffs

- [ ] G10 ABANDON: InBody end to end on the phone needs the worker running with an Anthropic
  key (the extraction job); without them the upload stays queued. The app half is tested
  against a fake server.
- [ ] G11 OPEN (required, prd/07 §2.1): PDF InBody exports need a document picker
  (`expo-document-picker`), a native dependency and so a new development build. Owner,
  2026-11-13: this must be done, not dropped.

Design choices to defend:
- **The chart draws what `trend.ts` computes**, not the server's `trend` array, so it updates
  the moment a weight is saved and stays on the shared vectors.
- **Free vs Pro is decided on the phone first** (`entitlement.tier`) for the compare pair, so a
  free user never sees a 403; the server still enforces it (`403 PRO_REQUIRED`).
- **The sheet photo is the user's own local copy** in the review (the server's copy isn't
  served back), shown zoomable; the server has no per-field boxes, so "zoomed to the relevant
  area" is the user's pinch, with the flagged fields listed above it.

Verified 2026-11-13: G1-G9 each ran its CHECK and printed its GATE_Gn_OK; the whole mobile suite is 400/400.
