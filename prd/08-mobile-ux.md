# 08 — Mobile App: Structure, Screens, Flows, Offline, Upgrade Surfaces

**Product:** Carefity · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00` (§5, §6, D2), `02` (every endpoint used here), `07-mobile-app.md`
and `HANDOFF.md` (the GP2 app this builds on).

---

## WHY THIS FILE EXISTS

The app is where every promise in the other specs becomes visible:
- logging food in three taps;
- a coach that streams its replies;
- upgrade prompts that are honest and limited in frequency;
- logging that works offline;
- body photos taken consistently.

This file fixes the app's structure (navigation, screens, data layer, offline queue,
upgrade surfaces, performance budgets, release process) so the visual design pass at build
time works inside clear limits.

## WHAT PROBLEM IT SOLVES

The GP2 app had nine screens, axios calls, types copied by hand, a "log out on any 401"
rule and no offline support (`HANDOFF.md` §5). Carefity needs about 35 screens, streaming,
in-app purchases, ads, native depth and pose modules, and an offline queue, without
losing GP2's good rules: theme tokens only, no direct API calls from screens, shared
types, and reused components (`HANDOFF.md` §3).

---

## 1. DECISIONS (do not re-litigate)

| # | Decision | Reason |
|---|---|---|
| U1 | **Expo (currently SDK 58, React Native 0.88, React 19.3; SDK 54 until M4) with development builds through EAS.** Expo Go is no longer used (D2). Upgrade to each new Expo SDK within 8 weeks of its release. | Native modules (depth, pose, purchases, ads) need custom builds. Staying current avoids forced, painful upgrades later. |
| U2 | **React Navigation 7** (upgraded from 6 in milestone M4), with native-stack and bottom tabs. | It's current, and the new screen tree is the right moment to upgrade. |
| U3 | **One fetch-based API client** (`src/api/client.ts`) using `expo/fetch`, which supports streaming. **It replaces axios.** | Chat needs streaming, so one client instead of two. |
| U4 | **Types are generated from OpenAPI** (`src/types/api.gen.ts`, `02 §10`). Screens use hooks; hooks use `endpoints.ts`. | Fixes F23, and keeps `HANDOFF.md` rules 2 and 3. |
| U5 | **TanStack Query v5** for server state, persisted to storage for fast starts. **Zustand** for small pieces of UI state (only where React context would cause unnecessary re-renders). | Already used. Persistence makes cold starts feel instant. |
| U6 | **An offline outbox in `expo-sqlite`** for writes (§7). | Logging works without a connection (`00 §8`). |
| U7 | **The refresh token lives in `expo-secure-store`. The access token is kept in memory only.** | Least exposure. |
| U8 | **Every user-facing string goes through `i18next`** (English at launch). A lint rule forbids literal strings in JSX. | Ready for more languages (D1). |
| U9 | **Visual design happens at build time** in the project's design workflow: the design skills and the component library. **This spec fixes structure, states and tokens, not pixels.** The palette and accessibility rules from GP2 `07-mobile-app.md §8–§9` carry over. | Separates *what* a screen must do from *how it looks*. |
| U10 | **Every upgrade surface asks the server first** (`GET /me/upgrade-eligibility`), and follows the caps and honesty rules in `00 §6`. | Caps can't be bypassed or forgotten. |
| U11 | **The full-screen paywall uses RevenueCat Paywalls** (`react-native-purchases-ui`), configured remotely. Sheets and inline locks are our own components. | Price tests and copy changes without app releases. Consistent design where it matters. |
| U12 | **Notifications permission is asked in context** (after the first plan is built), never at first launch. | Higher acceptance, and it respects the user. |
| U13 | **Feature switches** come from `/meta/config` (`02 §5.1`), and are re-read when the app returns to the foreground. | Instant server-side control (depth tiers, the fallback, ads). |
| U14 | **Over-the-air updates through EAS Update** for JavaScript-only fixes. Native changes go through a store release. Compatibility uses the `runtimeVersion` policy `appVersion`. | Fast fixes without breaking native compatibility. |

---

## 2. Information architecture

```
Root
├─ Auth stack:   Welcome → Sign up / Log in (Apple · Google · email) → Age gate → Consents
├─ Onboarding:   Goal chat → Summary card → PAR-Q+ form → ED screen → Body basics → (InBody?) → Plan reveal
└─ App tabs (bottom): Today · Train · [ + Log ] · Coach · Progress
     header avatar → Settings stack (Account, Plan & billing, Notifications, Privacy & consents,
                     Units, What your coach remembers, Data export, Delete account, Legal, Support)
     modal stack: Camera/Recognition · Barcode · Food search · Meal editor · Workout session ·
                  Check-in capture · InBody upload/review · Paywall · Limit sheet · Plan proposal review
```

- **The `+ Log` button in the middle** opens the Log sheet: Photo · Barcode · Search ·
  Quick add · Weight · Start workout.
- **Deep links** with `carefity://` (the domain-based universal and app links come once the
  name is chosen):

  | Link | Opens |
  |---|---|
  | `carefity://today` | Today |
  | `carefity://coach` | Coach chat |
  | `carefity://train/session/{id}` | A planned session |
  | `carefity://progress/checkin/new` | A new check-in |
  | `carefity://review/{week_start}` | A weekly review |
  | `carefity://paywall?trigger=` | The paywall |
  | `carefity://settings/subscription` | Subscription settings |

  Notifications use these links (`10 §6`).

---

## 3. Screen inventory

**Every screen has all six states:** loading (a skeleton), empty, error (with the request
ID), offline, locked (where the plan applies), and content. These are the existing
`states.tsx` components, extended.

| Screen | Purpose | Data (`02`) | Free vs Pro / upgrade surface |
|---|---|---|---|
| Welcome | Value proposition, sign in | — | — |
| Sign up / Log in | Apple, Google or email | `/auth/*` | — |
| Age gate | Birth date, refusal if under 18 | part of register | — |
| Consents | Terms, privacy, health data (required) | `/me/consents` | — |
| Goal chat | Onboarding interview | `/onboarding/messages` (SSE) | — |
| Summary card | Edit and confirm the profile | `PUT /me/profile` | — |
| PAR-Q+ / ED screen | Exact forms | `/me/screenings` | — |
| Body basics | Height, weight, sex (optional), activity | `PATCH /me`, `PUT /weights` | — |
| Plan reveal | Shows the plan | `/plans/active` | **Free: week 1 open, later weeks shown locked with real titles → trial offer (moment of value)** |
| **Today** | Calorie ring, macros, today's meals, today's session, coach card | `/days/{today}`, `/plans/active`, `/me/usage` | Free: inline lock on "Adaptive target" (a real blurred number, `00 §6`) |
| Camera / Recognition | Capture (depth tier chosen automatically) → items → portion → save | `/recognitions`, `/nutrition/preview`, `PUT /meals` | Fallback quota chip ("2 AI scans left") |
| Barcode | Scan → product → portion | `/foods/barcode/{gtin}` | — |
| Food search | Search, recent, custom | `/foods/search`, `/foods/recent` | — |
| Meal editor | Edit items and portions, delete | `PUT/DELETE /meals/{id}` | — |
| Day history | Meals by day, infinite scroll | `GET /meals` (cursor) | — |
| **Train** | This week's plan, next session, PRs | `/plans/active`, `/exercise-progress` | Free: "Personalise my plan" → limit sheet (Pro) |
| Session detail | Exercises, sets, suggested loads | `/plans/active` | — |
| Workout session | Log sets, rest timer, notes, finish | `PUT /workouts/{id}` | — |
| Exercise detail | Instructions, media, history | `/exercises/{id}`, `/history` | — |
| Plan proposal review | Diff of a coach-proposed draft → accept | `/plans/{id}`, `/activate` | Pro |
| **Coach** | Chat stream, action chips, quota meter | `/coach/messages` | **Free: "3 of 5 left" meter; at 0 → limit sheet (watch an ad / Pro / reset time)** |
| Coach memory | View and delete facts | `/coach/memory` | — |
| Weekly review | Metrics + message (+ changes and undo) | `/coach/weekly-reviews/{w}` | Free: template review + inline lock "Get AI adjustments" |
| **Progress** | Weight trend, InBody summary, check-ins | `/weights`, `/inbody`, `/checkins` | — |
| Weight log | Entries and trend chart | `/weights` | — |
| InBody upload / review | Upload (a photo, a screenshot **or a PDF**: `07 §2.1`; the PDF picker is still to build) → job → field review → confirm | `/inbody` | Free: 1 a month (the counter is shown) |
| InBody detail | Values + explanations (+ trends for Pro) | `/inbody/{id}` | Free: trend chart locked |
| Check-in capture | Guided front, side, back | `/checkins` | — |
| Check-in compare | Side by side, overlay slider, timeline | `/checkins/compare` | **Free: first ↔ latest only. Choosing another pair → sheet (Pro)** |
| Settings → Plan & billing | Plan status, manage, restore | `/me`, RevenueCat | Trial countdown, "Manage subscription" (store link) |
| Settings → Notifications | Categories, quiet hours, times | `/me/notification-settings` | Pro: AI check-ins toggle |
| Settings → Privacy & consents | Each consent + effect + withdraw | `/me/consents` | — |
| Settings → Data export | Request | `POST /me/export` (reauth) | — |
| Settings → Delete account | Explanation, subscription notice, confirm twice | `DELETE /me` (reauth) | — |
| Paywall (full screen) | RevenueCat Paywall | RevenueCat SDK, `/billing/refresh` | — |
| Limit sheet | Quota reached: options | `/me/usage` | Ad option only when `bonus_remaining_today > 0` and ads are enabled |
| Update required | Blocking | `426` from any call | — |
| Safety screen | Resources (crisis, medical, eating disorders) | from the API's error or SSE | **Never an upgrade surface** |

---

## 4. Key flows

### 4.1 Photo logging, the core loop (target: **3 interactions** on the happy path, GP2 NFR)

1. Tap `+ Log` → **Photo** (1).
2. The camera opens with the best available tier (`04 §3`). The user frames the food;
   LiDAR captures immediately, ARCore after its short "move slowly" step. Tap the
   shutter (2).
3. The result: items with their candidates, the portion and its range. On a confident
   single item everything is pre-filled. Tap **Save** (3), with an optimistic insert, and
   the Today ring updates straight away from the `day_summary` the API returns.

**Side paths:**
- correct a label through the picker (`FoodClassPicker.tsx`, kept);
- adjust the portion slider;
- pick a cooking method (only when it changes something, `03 §4`);
- "AI scan" (the fallback) when the quota allows.

**Offline:** the photo is saved locally with status "waiting for connection". Recognition
runs once the phone is back online, and a local notification says "Your lunch is ready to
confirm". It's never saved without the user confirming it.

### 4.2 Chat

- **Send:** the message appears immediately with status "sending". Then
  `message.accepted` arrives, the quota meter updates, and `delta` events stream the
  reply token by token. `status` events show as a small grey line ("Checking your
  plan…"). `action` events become **chips**:
  - **"Proposed: back squat → leg press · Review"** → the Plan proposal review screen;
  - **"Saved: left knee (mild) · Undo"**.
- **Errors:** `COACH_UNAVAILABLE` or a stream cut-off leaves the bubble with "Tap to
  retry" (`05 §15`). `QUOTA_EXHAUSTED` opens the limit sheet. `COACHING_PAUSED` opens the
  safety screen.
- **Reconnecting:** when the app returns to the foreground during a reply, it calls
  `GET /coach/messages?after=` (`02 §5.9`).

### 4.3 Workout session

- **Start** from Today or Train. The session screen lists the exercises with suggested
  loads (`06 §9`).
- **Each set:** log reps, load and (optionally) RIR with a stepper. The rest timer starts
  on its own and plays a sound and haptic at the end, including in the background
  (`expo-notifications` local notification). All of it works **offline**.
- **Finish:** `PUT /workouts/{id}` with `ended_at`. New personal records are celebrated
  from `progress_updates`.

### 4.4 Check-in

The flow from `07 §4.1`: for each view an instruction screen (`CheckinGuide`), then **Take
photo** or **Choose from library** (`expo-image-picker`). Each photo uploads as soon as it's
added, while the user moves on to the next view. A rejected photo lists every adjustment to
make, with **Retake** or **Choose another** (`07 §4.2`).

### 4.5 Starting the trial and buying

1. A trigger (`00 §6`) → `useUpgradeEligibility('paywall_full', trigger)`. If allowed,
   show the **RevenueCat Paywall** with the current offering, and record the impression.
2. Purchase → `POST /billing/refresh` → `GET /me` → tier `pro` → a "Welcome to Pro" sheet
   listing what's now unlocked.
3. Restore is available on the paywall and in Settings. Cancelling is a link to the
   store's subscription page:
   - iOS: `https://apps.apple.com/account/subscriptions`
   - Android: `https://play.google.com/store/account/subscriptions`

### 4.6 Deleting the account

1. Settings → Delete account. The screen explains what is deleted, the 30-day backup
   window and that it can't be undone.
2. **If a subscription is active,** a highlighted card says: *"Deleting your account
   doesn't cancel your subscription. Cancel it first in the App Store / Google Play."*
   with a link (`02 §5.2`).
3. Re-authenticate (`/auth/reauth`) → "Type DELETE to confirm" → `DELETE /me` → `202` →
   sign out locally, clear the cache, the outbox and secure storage → the Welcome screen.

---

## 5. Upgrade surfaces (`src/features/upgrade/`)

| Surface | Component | When it appears | Cap (from `00 §6`, checked by the server) |
|---|---|---|---|
| Full-screen paywall | RevenueCat `<Paywall>` | Moments of value (after the plan is built, after the first InBody, a 7-day streak, the 2nd check-in), or the user taps "Go Pro" | ≤ 1 a day. At app launch ≤ 1 every 3 days. Never while logging. Never over safety content. |
| Limit sheet | `LimitSheet` | A quota is used up | Always shown when a quota is used up, because it's user-initiated. Its trial *button* follows the paywall cap. |
| Inline lock | `InlineLock` | Locked Pro content with **the real value blurred** | Always visible (it's content, not a prompt). Tapping it counts as a sheet prompt. |
| Soft banner | `UpgradeBanner` | Weekly review (free), trial day 5 reminder | ≤ 3 a week |
| Trial reminder | Banner + push (`10`) | Trial day 5 | Once |

**Rules enforced in code:**
- **`useUpgradeEligibility(surface, trigger)`** returns `{allowed, reason}` from the
  server. A surface **must not render** while `allowed` is false. A lint rule requires
  every upgrade component to be wrapped in `<EligibilityGate>`.
- **`InlineLock` receives the real computed value** and blurs it with `expo-blur`.
  **A component test fails** if a placeholder value is passed in.
- **Price text comes only from RevenueCat** (`package.product.priceString`), so it's
  always the store's localised price.
- **Required wording on every upgrade surface:**
  - the trial terms ("7 days free, then $X/month, cancel anytime");
  - auto-renewal;
  - restore;
  - links to the terms and the privacy policy (Apple 3.1.2).

  The yearly plan is never pre-selected without the monthly price shown.
- **No surface during the onboarding forms, the safety screens or the payment step.**

---

## 6. Data layer

### 6.1 API client (`src/api/client.ts`)

**For every request it:**
- adds `Authorization`, `X-App-Version`, `X-Platform`, `X-Device-Id`, `X-Request-Id`, and
  `Idempotency-Key` for every mutating request. **The key is created once per logical
  operation and reused for every retry** (`02 §7.3`);
- parses the error envelope into `ApiError {status, code, message, details, requestId}`.

**Refreshing the session:**
- on `TOKEN_EXPIRED` there's **one refresh at a time**: a shared promise that every
  failed request waits on, after which each retries once (`02 §4.8`);
- the app signs out only on `REFRESH_TOKEN_INVALID`, `REFRESH_TOKEN_REUSED` or
  `ACCOUNT_DELETION_PENDING`.

**Retrying:**
- network errors, 5xx, 429 and `IDEMPOTENCY_IN_PROGRESS`, with exponential backoff and
  jitter, following `Retry-After`;
- writes go through the outbox (§7). Reads retry for up to 3 attempts.

**Other cases:**
- `426` → navigate to Update required;
- `503 SERVICE_UNAVAILABLE` → a quiet banner if it lasts more than 10 seconds.

**Streaming:** `streamSSE(path, body, handlers)` parses `text/event-stream` from
`expo/fetch`'s response body, with heartbeat-aware timeouts (30 seconds without bytes,
`02 §13`).

### 6.2 Query keys and freshness

| Query | Key | `staleTime` | Notes |
|---|---|---|---|
| `GET /me` | `['me']` | 60 s | Refetched on foreground and after purchases |
| `GET /days/{d}` | `['day', d]` | 30 s | Written from `PUT /meals` responses (no refetch) |
| `GET /meals` | `['meals', cursor]` | 60 s | Infinite query |
| `GET /plans/active` | `['plan', 'active']` | 5 min + ETag | |
| `GET /exercises` | `['exercises']` | 24 h + ETag | Persisted |
| `GET /coach/messages` | `['coach', 'messages']` | ∞ (updated by the stream) | Infinite query, newest first |
| `GET /me/usage` | `['usage']` | 0 | Polled after an ad and after each chat message |
| `GET /meta/config` | `['config']` | 5 min | Persisted, refreshed on foreground |
| `GET /weights`, `/inbody`, `/checkins` | per resource | 5 min | |

**Persisting the cache:** TanStack Query's persister to `expo-sqlite`/AsyncStorage, for
`me`, `config`, `exercises`, `plan`, today's `day` and the latest messages. **Health data
in this cache is protected by the operating system's app sandbox** and removed on sign-out
and on account deletion (§4.6).

---

## 7. Offline-first logging (`src/offline/`)

**What works offline:**
- **Fully:** logging meals by search, recent foods, quick-add or custom foods; workouts;
  weight entries; editing and deleting those.
- **Queued:** photo recognition and InBody uploads.
- **Needs a connection:** chat, plan generation, check-in uploads, purchases.

**The outbox** (an SQLite table `outbox`):

```sql
CREATE TABLE outbox (
  op_id TEXT PRIMARY KEY,            -- UUIDv7, also the Idempotency-Key
  entity TEXT NOT NULL,              -- 'meal' | 'workout' | 'weight' | 'recognition' | 'inbody'
  entity_id TEXT NOT NULL,           -- the client-generated UUIDv7 of the entity
  method TEXT NOT NULL,              -- 'PUT' | 'DELETE' | 'POST'
  path TEXT NOT NULL,
  body TEXT,                         -- JSON (or a file reference for uploads)
  created_at TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'pending',   -- pending | in_flight | failed | conflict
  last_error TEXT
);
CREATE INDEX outbox_ready ON outbox(state, next_attempt_at);
```

**Order:** operations for the **same entity** run strictly in order (by `created_at`).
Different entities can run in parallel, up to 3 at a time.

**Collapsing:** a newer `PUT` for an entity still waiting in the queue replaces the older
one, keeping the older one's `op_id` only if it was never sent. **A `DELETE` removes any
waiting `PUT` for the same entity.**

**When the queue is flushed:**
- when the app returns to the foreground;
- when the network comes back (`@react-native-community/netinfo`);
- right after a local write;
- every 15 minutes while the app is open.

**Conflicts** (`409 VERSION_CONFLICT`):
- the item is marked `conflict`;
- a non-blocking banner says *"This meal was changed on another device: Keep mine /
  Use theirs"*;
- **Keep mine** re-sends with the server's `row_version`. **Use theirs** takes the server's
  copy from `details.current`.

**Expiry:**
- operations older than **25 days** show a warning: *"Some entries haven't synced. Connect
  to the internet to keep them."*
- after **30 days** they're marked `failed`, the user is told, and the entries stay visible
  locally as "not synced" (`02 §7.2`).

**Pulling changes:** `GET /sync/changes` (`02 §5.14`) runs after each flush and when the
app returns to the foreground. It merges by `id` and `row_version`.

**Clock check:**
- if `server_time` from `GET /me` differs from the phone clock by more than 5 minutes, new
  IDs are generated **with the server-adjusted time** (offset applied to the UUIDv7
  timestamp), so they pass the server's ID check (`01 §2.2`);
- `occurred_at` stays the phone's local time with its offset.

---

## 8. Accessibility, units and localisation

- **Accessibility:** WCAG 2.2 AA (`00 §8`).
  - Every touchable element is at least 44 × 44 pt (the GP2 rule).
  - Text scales with Dynamic Type and Android font scale up to 200% without clipping
    (tested on the main screens).
  - Every icon-only control has a screen-reader label. Charts have a text summary.
  - **Colour is never the only signal**, as in GP2's macro bars.
  - Reduced-motion settings are respected.
- **Units:**
  - `src/format/units.ts` is the **only** place that converts: kg ↔ lb, cm ↔ ft/in,
    g ↔ oz, ml ↔ fl oz;
  - values are rounded for display (weight to 0.1, food to 1 g or 0.1 oz);
  - imperial input fields store metric through the same module.
- **Localisation:** `i18next` with English only at launch. Numbers, dates and times go
  through `Intl` with the device locale. **Plural rules use i18next's plural support.**
  Strings are never joined together.

---

## 9. Visual system (structure only, U9)

- **Tokens** come from the existing `mobile/src/theme/index.ts` (GP2 `07 §8`), extended
  with:
  - spacing: 4, 8, 12, 16, 24, 32;
  - radii: 8, 12, 20;
  - an elevation scale;
  - a type scale (display, title, headline, body, label, caption);
  - motion durations: 120, 200, 320 ms.
- **The macro colours keep their GP2 meaning:** protein blue, carbs amber, fat pink.
- **Dark mode from day one:** semantic tokens (`surface`, `onSurface`, `accent`,
  `warning`, `danger`), never raw colours. **No hex colour outside the theme** (HANDOFF
  rule 1, enforced by lint).
- **Components carried over:** `CalorieRing`, `MacroBar`, `ConfidenceChip`,
  `CookingMethodPicker`, `FoodClassPicker`, `PredictionCard`, `PrimaryButton`, `Screen`,
  `TextField`, `states`.
- **New components:** `ChatBubble`, `ActionChip`, `QuotaMeter`, `LimitSheet`,
  `InlineLock`, `UpgradeBanner`, `EligibilityGate`, `RangeSlider` (for portions),
  `TrendChart` (react-native-svg + d3-shape), `SetLogger`, `RestTimer`, `CheckinGuide`,
  `CompareSlider`, `SafetyCard`.
- **Banned:**
  - fake countdowns;
  - confirm-shaming text ("No thanks, I don't want results");
  - hidden close buttons;
  - pre-checked purchases;
  - body-related praise or judgement (`07` B9).

---

## 10. Performance budgets

| Metric | Budget | How it's measured |
|---|---|---|
| Cold start to an interactive Today screen (mid-range Android, e.g. a Pixel 6a) | **≤ 2.5 s** | `react-native-performance` marks in release builds |
| Warm start | ≤ 1.0 s | Same |
| Shutter → recognition result shown (online, no fallback) | ≤ 3.5 s p95 | In-app timing → analytics |
| List scrolling (history, chat) | 60 fps, < 1% dropped frames | Flashlight / Android profiler |
| JS bundle (Hermes bytecode) | ≤ 8 MB | Checked in EAS Build |
| Memory on Today | ≤ 250 MB | Profiler |

**How the budgets are met:**
- `@shopify/flash-list` for every long list;
- `expo-image` with caching;
- lazy-loading the heavier screens (charts, the check-in compare screen);
- running the TanStack Query cache restore in the background;
- memoising chat bubbles;
- **in the camera,** the native module runs pose and depth on native threads and sends
  only small status objects to JavaScript.

---

## 11. Analytics and error reporting

- **Product analytics:** `posthog-react-native`.
  - The event taxonomy is in `13 §5`.
  - **The property allowlist is enforced in code**, by a wrapper that rejects any
    property that isn't allowlisted. **No health values are ever sent** (`02` A7).
  - Screen views are tracked, and session replay is **off**.
- **Errors:** `@sentry/react-native`.
  - Source maps are uploaded by EAS.
  - Request IDs are attached to errors.
  - Breadcrumbs contain no request bodies.
  - **`beforeSend` removes any field named in the sensitive list** (`12 §9`).

---

## 12. Collection mode for staff (`03 §9.2`)

- **Who:** only for accounts in `identity.staff_role` with role `data_collector`
  (`01 §3`).
- **What it adds:** a hidden menu (long-press the version number in Settings) →
  "Collection mode". It adds two things to the camera screen:
  - a class picker from `world_v1.yaml`;
  - a "weighed grams" field with an empty and a full plate weight.
- **Uploads** go to `POST /internal/collection/samples`. It's a **staff-only** endpoint,
  not part of the public contract, and it's listed in `02`'s OpenAPI under `internal`.
  The upload includes the depth data when the tier provides it.

---

## 13. Releases

- **EAS Build profiles:**

  | Profile | What it's for | Server | Purchases | Ads |
  |---|---|---|---|---|
  | `development` | Dev client | Staging API | Sandbox | Test ads |
  | `preview` | Internal distribution, TestFlight and closed testing | Staging | Sandbox | Test ads |
  | `production` | Stores | Production | Real | Real |

- **EAS Submit** sends builds to the App Store and Play.
- **EAS Update** has channels per profile (U14). An update must never change a native
  module's interface or a permission, and CI checks the fingerprint of the native
  modules.
- **Versions:**
  - semantic versioning, `major.minor.patch`;
  - the build number increments automatically;
  - `/meta/config.min_supported_version` is raised only for security or a removed API
    version (`02 §9.2`).
- **Staged rollout:** Play at 10% → 50% → 100% over 3 days. App Store phased release
  over 7 days. Sentry's crash-free rate must stay ≥ 99.5% to continue (`00 §8`).

---

## 14. Tests (details in `14 §7`)

- **Jest + React Native Testing Library:**
  - hooks (quota, eligibility, outbox);
  - the components with rules (`InlineLock` needs a real value, `EligibilityGate`);
  - `units.ts`, the SSE parser, the error mapping, single-flight refresh.
- **Maestro end-to-end flows on the 4-phone matrix** (`04 §10`):
  1. sign up with email → onboarding → plan reveal;
  2. log a meal by photo with a stubbed recognition (the staging test mode returns
     fixtures);
  3. log offline → reconnect → synced, with no duplicates;
  4. chat through the quota → limit sheet → watch a test ad → +1;
  5. sandbox purchase → Pro unlocked;
  6. workout session offline;
  7. check-in capture (uses a test image injection hook in preview builds);
  8. delete the account.

---

## 15. Store readiness checklist (filled in during `15` M9)

**Both stores:**
- the subscription is described in the app: title, length, price, auto-renewal, links to
  the terms and privacy policy (Apple 3.1.2);
- restore purchases.

**Apple:**
- account deletion inside the app (5.1.1(v)) **and** Sign in with Apple token revocation
  (`02 §4.6`);
- "Sign in with Apple" offered alongside Google;
- the privacy manifest (`PrivacyInfo.xcprivacy`) for our code and each SDK (the reasons
  for required-reason APIs), and accurate App Privacy labels (`12 §6`);
- `NSCameraUsageDescription` and `NSPhotoLibraryUsageDescription` (if a gallery import
  is offered) with specific text, plus the HealthKit usage strings (P2);
- **App Review notes:** a demo account (on staging data mirrored in production review
  mode) and an explanation of the AI coach, the photo features and the 18+ gate.

**Google Play:**
- the Data safety form;
- the Health apps declaration;
- **the account deletion web link** (a public page that lets users request deletion
  outside the app);
- photo and video permissions justified, or replaced by the Android photo picker;
- the ad ID declaration (AdMob);
- target API level current.

---

## 16. Code layout

```
mobile/
  app.config.ts                  # replaces app.json: plugins (depth-capture, body-capture, purchases, ads, notifications)
  eas.json
  modules/depth-capture/ · modules/body-capture/
  src/
    App.tsx · navigation/ (RootNavigator, AuthStack, OnboardingStack, AppTabs, SettingsStack, Modals, linking.ts)
    api/client.ts · api/sse.ts · api/endpoints.ts · types/api.gen.ts
    offline/outbox.ts · offline/sync.ts · offline/db.ts
    features/<area>/{screens,components,hooks}/   # today, log, coach, train, progress, onboarding, settings, upgrade, safety
    components/                  # shared (GP2 components + new)
    format/units.ts · format/dates.ts
    i18n/en.json · i18n/index.ts
    analytics/posthog.ts · analytics/allowlist.ts · errors/sentry.ts
    theme/index.ts
  tests/                         # jest
  .maestro/                      # E2E flows
```

---

## 17. Acceptance criteria

| Area | Accepted when |
|---|---|
| Core loop | 3 interactions on the happy path (a scripted Maestro flow counts the taps) |
| Offline | Maestro flow 3 passes on all 4 phones. 100 queued operations sync with no duplicates or losses. |
| Upgrade surfaces | Every surface is wrapped in `EligibilityGate` (a lint rule). The `InlineLock` test passes. The caps hold over a 14-day simulated session in tests. |
| Auth | Two refreshes fired at once don't trigger a reuse sign-out (a test). A 401 only signs out on the listed codes. |
| Streaming | Chat streams on iOS and Android release builds. Backgrounding during a reply recovers the full message. |
| Performance | Every budget in §10 is met on the reference phones |
| Accessibility | An automated check passes on the main screens. Manual VoiceOver and TalkBack passes on the 5 tabs, chat, the camera and the paywall. |
| Store | The §15 checklist is complete, with evidence links in `15` M9 |

---

## Resolved questions

- **Expo SDK 58 in M4 (2026-11-03).** The spec said SDK 54, which was four releases behind when
  M4 started; U1's 8-week rule and M4's rewrite made this the cheapest moment to catch up.
  SDK 58 also brings TypeScript 6 (whose `types` must now be listed for tests) and ESLint's flat
  config; `openapi-typescript`'s peer range is overridden until it lists TypeScript 6.
- **The literal-string lint rule** (U8) is `eslint-plugin-i18next`'s `no-literal-string` in
  `jsx-text-only` mode. It exempts constants with all-capital names, so a component must not be
  named in capitals (the rule's tests use real component names).

- **The core loop as built (M4 S6, 2026-11-03).**
  - "3 interactions" counts from the Log sheet: **Photo**, the shutter, **Save** (§4.1's
    numbering). The `+ Log` button opens the sheet.
  - Picking a candidate other than the suggestion needs a food id, which `RecognitionItem` has
    only for the suggestion: the app takes the best `GET /foods/search` match for the
    candidate's name, and opens search when there is none.
  - A recognition is not retried under the same `Idempotency-Key`: a multipart body's boundary
    differs on every attempt, so the server would see a reused key with another body. Each
    attempt is its own request.
  - Offline photos live in their own SQLite table (`photo_queue`), not the outbox, because the
    result has to wait for the user's confirmation. "Your lunch is ready to confirm" is a card on
    Today until `expo-notifications` arrives (with workouts' rest timer, §4.3).
  - The optimistic insert is a `meal_preview` row (names and the `/nutrition/preview` totals) that
    Today adds to the server's day until the meal's `PUT` succeeds. It survives restarts.
  - In development on a phone (Expo Go or a dev build), the API is the computer running Metro,
    port 8000; `EXPO_PUBLIC_API_URL` overrides it.
- **The rest of M4 as built (S6 part 2, S7, S8; 2026-11-03).**
  - Today shows edits and deletes saved on the phone before they sync, like new meals: an edit
    replaces the server's copy of the meal, a delete hides it (`features/today/merge.ts`).
  - Before an edit or delete, the editor stores the meal's server copy, so the queued write
    carries the `row_version` it was edited from even for a meal the sync hasn't pulled yet.
  - Barcode has a typed-number field as well as the scanner (screen readers, worn labels, no
    camera access, simulators).
  - **Quick add isn't built:** a meal item needs a `food_id`. It needs a backend decision (a
    food-less item, or a per-user "quick add" food).
  - Settings is reached from Today's header; Plan & billing, Notifications, Units, coach memory
    and data export arrive with their milestones.
  - Analytics: string property values must be codes (letters, digits, `_ - . :`), so a food name
    can't pass under an allowed property; a device whose region is unknown needs consent.
- **Training as built (M5 S7, 2026-11-04).**
  - The profile form (Settings → Training profile, and Train's "Set up my plan") stands in for
    the M6 onboarding chat. Height and sex go to `PATCH /me`, a weigh-in to `PUT /weights/{id}`,
    the rest to `PUT /me/profile`. It needs the network: the plan is built from it at once.
    With no plan yet, saving also builds and activates one; a later change the server says
    affects the plan (`plan_update_suggested`) puts "Rebuild my plan" on Train.
  - The session in progress lives in SQLite (`kv`, `workout.active`), so it survives the app
    being killed. Every change (a set logged, removed, the finish) queues the whole workout as
    one `PUT /workouts/{id}`; nothing is sent for a session discarded before its first set.
    Offline, the first PUT has been tried, so it can't change under its key; every later edit
    collapses into the one PUT behind it, which carries `ended_at`. A whole offline session is
    two requests.
  - The rest timer is an end time plus one local notification (`expo-notifications`, default
    sound) scheduled for it, so the OS rings it in the background or with the app killed; in
    front the notification shows as a banner with its sound and the app adds a haptic
    (`expo-haptics`). +15 s and Skip reschedule or cancel it. No audio file is bundled.
  - Suggested loads are the plan's `load_kg_suggested`, else the last top set from
    `/exercise-progress`. The active plan, the profile and exercise progress are persisted with
    the query cache, and Today and Train read progress early, so a session can start with no
    signal.
  - Records come from the finishing PUT's `progress_updates`, whenever the outbox gets the
    answer; the celebration sheet shows over any screen. A finished workout refetches the plan
    and progress (the next loads).
  - Free workouts (no plan session) aren't offered yet: they need an exercise picker.
  - Sentry and PostHog stay off until their keys are set (`EXPO_PUBLIC_SENTRY_DSN`,
    `EXPO_PUBLIC_POSTHOG_KEY`); PostHog's module isn't even loaded before analytics is allowed.
  - E2E-10 runs on a build that reports an old version (`CAREFITY_REPORTED_VERSION`, the EAS
    profile `e2e-old-version`), so staging's real version check answers `426`.

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why replace axios?"**
A: The coach needs a streamed response body, which axios doesn't provide on React Native.
Two HTTP clients would mean two sets of auth, retry and error-handling code. One
`expo/fetch` client does both (U3).

**Q: "Why use RevenueCat's paywall instead of our own design?"**
A: The full-screen paywall is where price and copy experiments pay off. Changing them
without an app release is worth more than pixel control. Sheets and inline locks, which
appear inside our own screens, stay our own components (U11).

**Q: "How do you stop the upgrade prompts from becoming annoying?"**
A: The server decides eligibility from recorded impressions, the caps are written into the
spec, and a lint rule makes it impossible to render an upgrade surface without asking the
server first (U10, §5).

**Q: "What happens to a meal logged on a plane?"**
A: It's saved locally with an ID created on the phone and queued in the outbox. When the
connection comes back, it's sent with the same idempotency key, so a retry never
duplicates it. If another device changed it in the meantime, the user chooses which
version to keep (§7).

## COMMON MISTAKES

- **Calling the API from a screen** (HANDOFF rule 2).
- **Making a new idempotency key on each retry** (§6.1).
- **Rendering an upgrade surface without `EligibilityGate`,** or with a fake blurred value
  (§5).
- **Converting units in a component** instead of `format/units.ts` (§8).
- **Writing literal strings in JSX** (U8).
- **Asking for notification permission at first launch** (U12).
- **Sending health values to PostHog or Sentry** (§11).
- **Shipping a native change through EAS Update** (U14).
- **Leaving the offline cache and outbox on the phone after account deletion** (§4.6).
