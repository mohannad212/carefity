# M4 report: mobile foundation

**Dates:** 2026-11-03. **Plan:** `M4-plan.md`. **Gate ledger:** `M4-GATES.md`.
**Pull requests:** #24 S1 · #25 S2 · #26 S3 · #27 S4 · #28 S5 · S6–S8 on `claude/vibrant-cannon-dag62r`.

## Result

M4 is **built and tested in Jest**; what needs the owner's accounts, staging or phones is handed
off below. On 2026-11-03 every gate CHECK that can run here passed: **241 Jest tests in 22
suites**, tsc and eslint clean, the generated API types current, and the iOS Metro export at
**5.2 MB** of Hermes bytecode (budget 8 MB). The app runs in Expo Go (SDK 58) against a local
backend; nothing has been run on a physical phone from this environment.

The milestone's "done when" (prd/15 M4) is **not yet met**: E2E-2, E2E-3, E2E-9 and E2E-10 must
pass on the phones available, and they can't run until staging, an EAS account and phones exist.
Their logic is proven in Jest (below), and the Maestro flows are written.

## The plan, step by step

| Step | Built | Proven by |
|---|---|---|
| S1 Toolchain | SDK 58, Navigation 7, strict TS, ESLint rules, Jest, i18next, tokens, units, mobile CI | G3 |
| S2 Data layer | `expo/fetch` client, one refresh at a time, idempotency keys, SSE, generated types (F23), TanStack Query | G1 |
| S3 Outbox | SQLite outbox, per-entity order, collapsing, conflicts, expiry, pull merge, clock check | G2 |
| S4 Redesign (S1b) | Direction A "Ledger": tokens and the component library | G5 |
| S5 Auth | Welcome, sign up (age gate, consents), log in, forgot password, restore, sign-out | G6 |
| S6 Core loop | Tabs; Today; the Log sheet; photo → recognition → review → Save in 3 taps; the offline photo queue; food search; barcode; the meal editor (edit, delete); day history | G7 |
| S7 Settings and reporting | Settings; Privacy & consents (AI fallback, `images_train`, analytics); delete account; Sentry with scrubbing; PostHog with the allowlist and EEA consent; Update required; the outage banner | G8 |
| S8 End to end and close-out | Maestro flows for E2E-2/3/9/10, EAS build profiles, accessibility checks in Jest, this report | G7, G8 (Jest); G9 handed off |

## prd/15 M4 work list

| Item | Status |
|---|---|
| EAS development builds | `eas.json` profiles (development, preview, `e2e-old-version`, production) and `expo-dev-client`; **no build made** (needs the Expo account) |
| Navigation 7, API client, SSE, generated types | Done (S1, S2) |
| Auth with one refresh at a time | Done (S2, S5) |
| Today, Log (photo, barcode, search), History, Meal editor | Done (S6) |
| Log → **Quick add** | **Not built.** `MealItemIn` needs a `food_id`, so a calories-only entry has no food to point at. It needs a backend decision: a food-less item, or a per-user "quick add" food. Weight and Start workout belong to later milestones |
| Offline outbox and sync | Done (S3), plus the photo queue and pending previews (S6) |
| i18n, units, tokens, dark mode | Done (S1, S4). Units: conversion is in `format/units.ts`, but every screen still shows metric; the Units setting arrives with Settings → Units |
| Sentry and PostHog, allowlist, EEA consent | Done (S7); both are off until their keys exist (O6) |
| Jest and Maestro (F17) | Jest: 241 tests. Maestro: 4 flows written, not run |
| Mobile CI job | Done (S1); the new suites run in it |
| UI/UX redesign (S1b) | Done: every screen is new; partner files below |

## Measured or checked here

- **The core loop is 3 taps** after `+ Log`: Photo, shutter, Save (`tests/log/flow.test.tsx`
  counts them).
- **Offline:** a photo taken offline is recognised when the network returns and waits for
  confirmation; a meal saved, edited or deleted offline shows on Today at once and reaches the
  server once (`tests/log`, `tests/offline/photos.test.ts`).
- **Privacy:** PR-4 (through the real Sentry SDK with a test transport), PR-5 and PR-8
  (`tests/privacy`).
- **Accessibility, automated:** 44 pt targets and text that scales to 200% on Today, the
  review, Barcode, the editor, History, Settings, Privacy and Delete account. The manual
  VoiceOver and TalkBack passes need phones.
- **Not measured** (needs phones and release builds): cold and warm start, shutter-to-result,
  scrolling frame rate, memory (prd/08 §10).

## Handoffs (need the owner; never faked)

| Item | Needs | Unblocks |
|---|---|---|
| Staging deployed | O6 (Render, R2) | Every Maestro flow; `EXPO_PUBLIC_API_URL` in the EAS environments |
| An Expo account (EAS) | Owner | Development, preview and `e2e-old-version` builds; EAS Update |
| Test phones | O10 | E2E runs, VoiceOver/TalkBack, the performance budgets, the camera on hardware |
| Sentry and PostHog projects | O6 | `EXPO_PUBLIC_SENTRY_DSN`, `EXPO_PUBLIC_POSTHOG_KEY`; Sentry's Expo plugin for source maps |
| A staging fixture mode for recognition | Backend work once staging exists | E2E-2 as prd/14 describes it (a fixed result for test accounts). A fixture must name a real classifier version from the registry, so it belongs in the inference service on staging, not the API. Until then the flow runs on a real plate |
| Quick add | A backend decision (above) | The last Log sheet option of M4 |
| Apple and Google sign-in | M2 handoff | The two buttons on Welcome |

## Backend change made in M4

- **An edit keeps the user's food correction.** Saving a meal again (the meal editor) without a
  `chosen_label` reset `ml.recognition_event.chosen_label` to the model's prediction, which would
  have counted corrected photos as correct. It now keeps the label confirmed before
  (`app/nutrition/meals.py`, a test in `tests/api/test_meals.py`). The API suites need Postgres
  17, which wasn't available here; CI runs them on the pull request.

## Partner-touched files still in the tree (prd/15 S1b)

The 40-file list from `git log --author=Shatha` was made in GP2's repository, which this one
doesn't contain (it was seeded without history, `46208b1`), so it can't be re-run here. What
this repository can show is every file of the seed that is still present:

| File | State |
|---|---|
| `mobile/src/App.tsx`, `api/client.ts`, `api/endpoints.ts`, `components/CalorieRing.tsx`, `CookingMethodPicker.tsx`, `FoodClassPicker.tsx`, `MacroBar.tsx`, `Screen.tsx`, `TextField.tsx`, `states.tsx`, `navigation/RootNavigator.tsx`, `navigation/types.ts` | Rewritten. Of their substantive seed lines, 0–11 per file remain: imports, standard wrappers (`<SafeAreaProvider>`) and, in `CalorieRing.tsx`, the usual SVG ring attributes (`strokeDasharray`, `cx={size / 2}`, `strokeLinecap="round"`) |
| `mobile/package.json`, `package-lock.json`, `tsconfig.json` | Rewritten for SDK 58 |
| `mobile/babel.config.js`, `mobile/index.ts` | Unchanged: Expo's 3-line template files |
| `mobile/.prettierrc` | Unchanged: formatter settings |
| `training/food101_train_resnet50.py` | Unchanged; outside M4's scope. For the lawyer's review (M9) |

Removed in M4: GP2's tab icons (`mobile/assets/icons/*.png`, unused since the redesign) and the
stale `mobile/.env.example`, which is rewritten. The lawyer should compare the 40-file list from
GP2 against this table.

## Decisions made during S6–S8 (recorded in prd/08 Resolved questions)

- "3 interactions" counts from the Log sheet; picking another candidate takes the best search
  match for its name; recognitions aren't retried under the same idempotency key; offline photos
  have their own table; the optimistic insert is a `meal_preview` row; in development the API is
  the Metro host on port 8000.
- Today shows edits and deletes saved on the phone before they sync, the same way as new meals.
- Analytics: string values must be codes, so a food name can't pass under an allowed property;
  an unknown region is treated as needing consent.
- E2E-10 uses a build that reports an old version (`CAREFITY_REPORTED_VERSION`), so staging's
  real version check answers `426`; nothing in the app is stubbed.
