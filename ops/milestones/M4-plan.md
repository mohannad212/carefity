# M4 plan: mobile foundation

**Specs:** `prd/08` (all except later milestones' screens); fixes **F17, F23**; prd/15 S1b (the
carried-over UI is **redesigned from `08`, not restyled**). **Definition of done (`prd/15` M4):**
E2E-2, E2E-3, E2E-9 and E2E-10 pass on the phones available; the core loop takes 3 taps; PR-5
and PR-8 pass.

## Starting point

`mobile/` is GP2's Expo SDK 54 app: axios, React Navigation 6, hand-written API types, no tests,
and screens built for GP2's `/api/v1` routes, which M3 retired. Almost all of it is replaced;
the M4 report lists which partner-touched files remain.

**Expo moves to SDK 58** (the current release). prd/08 U1 says to upgrade within 8 weeks of each
SDK, and SDK 54 is four releases behind; M4 rewrites the app, so this is the cheapest moment.

## Steps (each a PR, reviewed by the owner before the next)

| # | Step | Tests |
|---|---|---|
| S1 | **Toolchain.** Expo SDK 58, React Navigation 7, strict TypeScript, ESLint (no literal JSX strings, no hex colours outside the theme), Jest + React Native Testing Library, `i18next`, semantic light/dark theme tokens (§9), `format/units.ts`, and the mobile CI job: `tsc --noEmit`, `eslint`, `jest`, generated-types freshness (prd/11 §5.1) | units round-trips; the lint rules catch a literal string and a hex colour |
| S2 | **Data layer.** `api/client.ts` on `expo/fetch` (headers, one idempotency key per logical operation, the error envelope, **one refresh at a time**, retries with `Retry-After`, 426 → Update required), `api/sse.ts`, types generated from `backend/openapi/v1.json` (F23), endpoint hooks, TanStack Query persisted, `/meta/config` re-read on foreground | two refreshes at once never sign out; a 401 signs out only on the listed codes; the SSE parser on split chunks; the error mapping |
| S3 | **Offline outbox** (`expo-sqlite`, §7): per-entity order, collapsing, flush triggers, conflicts (keep mine / use theirs), expiry, `GET /sync/changes` merge, the clock offset for UUIDv7 ids | 100 queued operations sync with no duplicates or losses; collapsing; conflict paths |
| S4 | **The redesign (S1b).** A design direction with the design skills (design-taste-frontend, ui-ux-pro-max, 21st), shown to the owner first; then the component library: `CalorieRing`, `MacroBar`, `RangeSlider`, `FoodClassPicker`, `CookingMethodPicker`, the six screen states, sheets | component tests; dark mode; 44 pt targets; text at 200% |
| S5 | **Auth and consents:** Welcome, email sign up / log in, the age gate, consents, session restore (Apple and Google once their credentials exist) | auth flows in Jest; E2E-2's sign-up part |
| S6 | **The core loop:** Today (ring, macros, meals), the `+ Log` sheet, Camera → `/v1/recognitions` → items, portion range, cooking method → Save (3 taps), Barcode, Food search, Meal editor, Day history | the 3-tap count; optimistic save; offline photo queue |
| S7 | **Settings and reporting:** account, privacy and consents (the AI-fallback setting, `images_train`), delete account, Sentry with `beforeSend` scrubbing, PostHog with the property allowlist and EEA consent | the allowlist rejects health values; scrubbing |
| S8 | **End to end and close-out:** Maestro flows (E2E-2, E2E-3, E2E-9, E2E-10), performance and accessibility checks on the phones available, `M4-GATES.md`, `M4-report.md` (incl. the partner-file list) | the flows themselves |

## Handoffs (need the owner; never faked)

- **An Expo account (EAS)** for development builds and EAS Update; until then the app runs in the
  iOS Simulator / Android emulator with local builds.
- **Physical phones** for the 4-phone matrix (`04 §10`), and LiDAR/ARCore depth (later milestone).
- **Apple and Google sign-in credentials** (also an M2 handoff).
- **Sentry and PostHog projects** (O6).
