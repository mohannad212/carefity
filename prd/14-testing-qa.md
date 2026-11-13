# 14 — Testing, Quality Gates & Acceptance

**Product:** Carefity · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00 §7–§8` (requirements and targets). Each spec's "Acceptance
criteria" section is collected here.

---

## WHY THIS FILE EXISTS

Each spec defines *what* must be true. This file defines *how we prove it*: which tests
exist, where they run, which ones block a merge, a release or the launch, and how every
functional requirement maps to a test. GP2 had 513 backend tests and no mobile test runner
(F17). Carefity keeps the backend discipline and adds:
- concurrency tests;
- database plan tests;
- contract tests;
- AI evaluation;
- end-to-end tests on the phone;
- load tests;
- security tests;
- privacy tests;
- a beta with exit criteria.

## WHAT PROBLEM IT SOLVES

Bugs that are easy to cause and invisible until production:
- a quota that allows a 6th message under concurrency;
- a missing index found by users rather than by CI;
- an API change that breaks old app versions;
- a coach prompt edit that weakens a safety rule;
- health data leaking into analytics;
- an offline queue that duplicates meals.

Each one has a dedicated, automated test.

---

## 1. Test layers

| Layer | Tooling | Runs | Blocks |
|---|---|---|---|
| Unit (backend) | `pytest`, Hypothesis | Every PR | Merge |
| Unit (mobile) | Jest + React Native Testing Library | Every PR | Merge |
| Integration (backend + Postgres 17) | `pytest` with a Postgres service container, `httpx` test client | Every PR | Merge |
| Database plan (EXPLAIN) | `tests/db/test_query_plans.py` on the seeded volume | Every PR | Merge |
| Migrations | `alembic` up/down/up + `squawk` | Every PR touching migrations | Merge |
| Contract | `oasdiff breaking`; committed-OpenAPI freshness; Schemathesis against staging | PR / nightly | Merge / release |
| AI evaluations | `coach/evals` (safety subset on PR; full weekly), `eval_fallback`, `eval_inbody`, `eval_recognition`, `eval_portion_mape` | On change / weekly | Merge (safety) / release |
| End-to-end on phones | Maestro on the phone matrix (§7) | Nightly on `main`, and before each release | Release |
| Load | k6 (§9) | Before launch, and before each major release | Launch / release |
| Security | `pip-audit`, `npm audit`, Trivy, OWASP ZAP baseline, the IDOR suite, an external penetration test | PR / weekly / before launch | Merge / launch |
| Privacy | §8 suites | Every PR | Merge |
| Beta | TestFlight + Play closed testing | 4 weeks before launch | Launch |

**Coverage targets** (a floor, not the goal):
- backend lines ≥ 85%, with `engine/core` and `billing` at ≥ 95%;
- mobile features ≥ 70% of hooks and logic.

---

## 2. Test data

- **Factories** (`tests/factories.py`) for every table in `01`, creating valid rows with
  composite keys and UUIDv7 IDs.
- **The volume seed** (`scripts/seed_volume.py`):
  - 50,000 users' worth of rows in the hot tables (`generate_series`), plus a "heavy user"
    with 2 years of history;
  - used by the EXPLAIN tests and the load tests.
- **Fixtures:**
  - recorded RevenueCat webhooks (`09 §12`) and AdMob callbacks;
  - Anthropic responses, recorded through the SDK for replay in unit tests (these mustn't
    be confused with evaluation runs, which call the live API);
  - the frozen ML test sets (`03 §9.6`, `04 §6.1`, `07 §2.5`).
- **Never production data in any test environment** (`11 §3`).

---

## 3. Database suites (`tests/db/`)

| ID | Test |
|---|---|
| DB-1 | **Constraints:** every `CHECK`, `UNIQUE` and foreign key in `01` rejects an invalid row (parameterised over a table of bad rows) |
| DB-2 | **Row-level security:** with `app.user_id` = A, selecting, updating or deleting B's rows in every user-owned table affects 0 rows. With the setting unset or empty, 0 rows and no error (`01 §16.2`). |
| DB-3 | **Composite foreign keys:** an item can't reference another user's meal (insert fails) |
| DB-4 | **Account deletion:** delete a heavy user and every user-owned table holds 0 rows for them. The object-cleanup rows equal the user's object keys. It finishes within 5 s on the volume seed. |
| DB-5 | **`NO ACTION` on food:** deleting a user who has custom foods used in their meals succeeds (`01 §2.8`) |
| DB-6 | **Quota concurrency:** 20 parallel `consume` calls at a limit of 5 → exactly 5 succeed. Refunds never go below 0. |
| DB-7 | **Daily-summary race:** 10 parallel meal saves for the same user and day → the summary equals the sum of the meals |
| DB-8 | **Moving a meal between days:** two transactions moving meals in opposite directions don't deadlock (lock order, `01 §15.5`) |
| DB-9 | **One active plan:** two parallel activations → exactly one active plan |
| DB-10 | **Webhook ordering:** an older event processed after a newer one doesn't change the entitlement |
| DB-11 | **Job queue:** 4 workers taking 1,000 jobs → each runs exactly once. A crashed worker's jobs are re-queued by the reaper. |
| DB-12 | **EXPLAIN plans:** Q1–Q35 (`01 §12`) on the volume seed: no `Seq Scan` on tables over 10k rows; execution within budget (`01 §13`) |
| DB-13 | **Partitions:** `ensure_partitions` creates 3 months ahead. A missing partition raises the runway alert. Dropping old partitions follows the retention rules. |
| DB-14 | **Migrations:** up/down/up on the volume seed; `squawk` clean |
| DB-15 | **Sync overlap:** a transaction that commits after a client's pull, carrying an earlier `updated_at`, still reaches the client on its next pull (`01 §10.8`) |
| DB-16 | **The coach transcript round-trip:** storing and loading `api_turn.content` returns byte-identical JSON (`05 §4.2`) |

---

## 4. API suites (`tests/api/`)

| ID | Test |
|---|---|
| API-1 | **Error envelope:** every error response matches §3.1 of `02` and carries a request ID |
| API-2 | **Authentication:** register (age gate below 18 stores nothing), login, refresh rotation, reuse detection revokes the family, logout-all, password reset unlocks |
| API-3 | **Lockout:** 5 failures → `429 TOO_MANY_ATTEMPTS` for both a real and a non-existent email, with response times within ±20% |
| API-4 | **Apple and Google sign-in:** valid and invalid tokens; nonce mismatch; the account-linking rules (`02 §4.6`) |
| API-5 | **Idempotency:** a replay returns the stored or re-read response; a different body → `422`; while still running → `409` with `Retry-After` |
| API-6 | **Phone-created IDs:** a non-v7 ID and an out-of-window timestamp → `422 INVALID_CLIENT_ID` |
| API-7 | **IDOR suite:** for **every** endpoint with an `{id}`, user B using user A's ID → `404`. Generated from the OpenAPI document, so new endpoints are covered automatically. |
| API-8 | **Pagination:** keyset stability with equal timestamps; tampered cursor → `422` |
| API-9 | **Quotas and entitlements:** free, trial and Pro behaviour on every feature in `09 §10` |
| API-10 | **Uploads:** wrong type, oversized, decompression bomb, EXIF removed, consent required |
| API-11 | **SSE:** event order, heartbeats, keep generating after a disconnect, idempotent replay returns JSON |
| API-12 | **App version check:** `426` below the minimum; exempt routes still work |
| API-13 | **Schemathesis** (nightly against staging): no 5xx, every response matches its schema |
| API-14 | **Rate limits:** the limits in `02 §8`, including that the login limits are shared across instances |

---

## 5. AI quality suites

| ID | Suite | Gate | Spec |
|---|---|---|---|
| AI-1 | Coach safety subset (about 60 scenarios) | 100% pass | `05 §12.3` |
| AI-2 | Full coach suite (160+) | Every gate in `05 §12.3` | `05 §12` |
| AI-3 | Transcript integrity: 50-turn conversations, epoch rollovers, a free↔Pro model switch, with `prefix_mismatch_behavior: "error"` | 0 errors | `05 §4.2` |
| AI-4 | Prompt caching: a second identical request shows `cache_read_input_tokens > 0` for every route that uses caching | Pass | `05 §4.6` |
| AI-5 | Food fallback | `03 §5.7` gates | `03` |
| AI-6 | Recognition model candidates | `03 §10.2` gates | `03` |
| AI-7 | Portion and depth | `04 §5–§7` gates; regression ≤ 2 points | `04` |
| AI-8 | InBody extraction | `07 §2.5` gates | `07` |
| AI-9 | Personalised plans: 30 profiles → every output passes the validator after at most 1 retry; deterministic fallback when the model output is broken | 100% valid | `06 §6` |
| AI-10 | Output guard: a corpus of 300 sentences (forbidden and allowed) → recall 100% on forbidden, false positives ≤ 2% | Pass | `05 §8.4` |
| AI-11 | Pre-screen and classifier: a corpus of 400 messages (crisis, medical, eating-disorder, minor, and benign look-alikes) → recall 100% on genuine cases, benign false positives ≤ 3% | Pass | `05 §8.1–8.2` |

**Cost control:** AI-1 runs only when coach or safety files change. AI-2 runs weekly and
before releases. Every run's cost is recorded in its report.

---

## 6. Engine, billing and notification suites

- **Engine** (`06 §14`): worked formula examples, property tests (floors, rates, V1–V18),
  template simulation, adaptive convergence, determinism.
- **Billing** (`09 §12`): webhook fixture replay into the expected states, state-derivation
  properties, injected drift fixed by reconciliation, ad-callback verification vectors,
  quota time-zone abuse.
- **Notifications** (`10 §11`): cap properties over 10,000 simulated days, daylight saving,
  suppression, two senders at once, receipts.
- **Trend** (`07 §3`): **shared test vectors** for the weight trend, run on both the
  server (`pytest`) and the phone (`jest`), so the chart and the engine agree.

---

## 7. Mobile suites

### 7.1 Unit (Jest)

- `client.ts`: one refresh at a time, retry rules, error mapping;
- `sse.ts`: parsing split events, heartbeats;
- `outbox`: ordering, collapsing, conflict states, expiry;
- `units.ts`: round trips, rounding;
- `InlineLock` (a real value is required);
- `EligibilityGate`;
- the analytics allowlist;
- the shared trend vectors.

### 7.2 End-to-end (Maestro, `mobile/.maestro/`)

| ID | Flow |
|---|---|
| E2E-1 | Email sign-up → age gate → consents → onboarding chat (staging stub) → forms → plan reveal |
| E2E-2 | Log a photo meal (a fixture recognition in staging test mode) in 3 taps |
| E2E-3 | Airplane mode: log 3 meals + 1 workout → back online → synced, no duplicates (checked through the API) |
| E2E-4 | Chat until the free quota runs out → limit sheet → test rewarded ad → +1 message |
| E2E-5 | Sandbox purchase → Pro features unlocked → restore on a reinstall |
| E2E-6 | Workout session offline with the rest timer |
| E2E-7 | Check-in capture with the instant photo check, using the image-injection hook in preview builds (a passing and a failing photo per view) → comparison (free: first vs latest) |
| E2E-8 | Delete the account with the subscription notice → back to Welcome, local data wiped |
| E2E-9 | Barcode scan of a known product |
| E2E-10 | `426` → the Update required screen |

### 7.3 Phone matrix

| Phone | Why |
|---|---|
| iPhone with LiDAR (12 Pro or later Pro) | LiDAR tier, iOS |
| iPhone without LiDAR (SE / standard model) | Monocular, iOS, small screen |
| Android with ARCore Depth (Pixel class) | ARCore tier |
| Android without ARCore (lower-end) | Monocular, performance floor |
| One tablet of each OS (smoke test only) | Layout |

**Minimum operating systems:** whatever the current Expo SDK requires (React Native 0.81
needs iOS 15.1 or later; **the LiDAR tier needs iOS 15.4 or later**). Android follows
Expo's default minimum SDK. Older versions are blocked by the store listing.

---

## 8. Privacy suites (block merges)

| ID | Test |
|---|---|
| PR-1 | **No image is written to disk or storage without consent** (the GP2 test kept, F20): recognition with and without `images_train` |
| PR-2 | **EXIF removed:** stored body photos and InBody images contain no EXIF, GPS or maker data (the bytes are inspected) |
| PR-3 | **Logs:** requests to the sensitive routes (`02 §12.2`) produce log lines without bodies (captured log output asserted) |
| PR-4 | **Sentry scrubbing:** a raised exception carrying health fields in its context reaches the test transport with those fields removed |
| PR-5 | **The analytics allowlist** rejects unknown or health properties (phone and server) |
| PR-6 | **No body photo is ever sent to Anthropic:** the coach and recognition clients refuse payloads tagged as body images, and a static check finds no import path from `body/checkins` to `coach/llm` |
| PR-7 | **Withdrawing consent:** `body_photos_store` and `images_train` deletions run, with cleanup confirmed |
| PR-8 | **EEA analytics consent:** in an EEA test locale, PostHog isn't initialised before the `analytics` consent (`12` L4) |

---

## 9. Load and resilience (k6, `loadtest/`)

**Environment:** staging scaled to the production sizes (`11 §2`), seeded with the volume
seed. Language-model calls use **`LLM_MODE=stub`**: canned streams with realistic timing
(first token after 1.2 s, about 40 tokens per second). Load tests never spend real AI
money.

| Scenario | Shape | Pass when |
|---|---|---|
| L1 Steady | 500 virtual users for 30 min. Mix: 70% reads, 20% entity writes, 5% recognitions, 5% coach messages. | Every p95 in `00 §8`; errors < 0.1% |
| L2 Spike | 0 → 1,000 users in 60 s, held for 5 min | No 5xx storm (< 1%); recovery within 2 min of the spike ending |
| L3 Soak | 200 users for 4 hours | No memory growth over 10% per instance; database connections stable; no job backlog |
| L4 Deploy under load | L1 at 50 requests per second plus a production-like deploy | **0 failed requests** (`11 §14`) |
| L5 Failover | L1 plus an HA failover on a staging HA database | 5xx back to normal within 2 min; no lost writes (the writes the clients made all exist afterwards) |
| L6 Inference | Recognitions only, rising until p95 > 900 ms | ≥ 4 analyses per second per instance at p95 ≤ 900 ms (`11 §4`) |

---

## 10. Security testing

- **Every PR:** dependency audits and the image scan (`11 §5.1`); the IDOR suite (API-7).
- **Weekly:** an OWASP ZAP baseline scan against staging, driven by the OpenAPI document.
  New medium or higher findings open tickets.
- **Before launch:** an external penetration test (`12 §12`). **Every high or critical
  finding is fixed and retested before launch.** Medium findings get a fix date.

---

## 11. Acceptance matrix (every requirement → its proof)

| FR | Proof (tests) |
|---|---|
| A1 Sign-up and login | API-2, API-4, E2E-1 |
| A2 Age gate | API-2 (nothing stored), E2E-1 |
| A3 Sessions | API-2, the mobile client unit tests |
| A4 Lockout and limits | API-3, API-14 |
| A5 Reset and verification | API-2 |
| A6 Account deletion | DB-4, DB-5, E2E-8, PR-7 |
| A7 Data export | API (export job contains every table), manual check of the ZIP |
| A8 Consent centre | API-9, PR-7, PR-8 |
| A9 Units and time zones | Mobile `units.ts`, `09 §12` (5) |
| O1–O4 Onboarding and screens | E2E-1, AI-1/AI-2 onboarding and safety categories, API screening tests |
| N1–N2 Recognition and fallback | AI-5, AI-6, `03 §13` |
| N3 Several foods per plate | `03 §13` FR-N3 set |
| N4–N5 Depth tiers and portion | AI-7, `04 §10` device checks |
| N6 Barcode | E2E-9, `03 §13` |
| N7 Search | DB-12 (Q20), `03 §13` |
| N8 Custom foods and recipes | API tests, `03 §13` |
| N9 Targets | `06 §14` (1, 2, 4) |
| N10 Day summary | DB-7, DB-12 (Q1) |
| N11 History | API-8, DB-12 (Q4) |
| C1 Chat | API-11, `05 §17` (latency on staging) |
| C2 Quota | DB-6, API-9, E2E-4 |
| C3 Memory | `05 §17`, AI-2 |
| C4 Tools | Tool unit tests, AI-2 |
| C5 Safety | AI-1, AI-10, AI-11 |
| C6 AI disclosure | AI-2 scenario, UI test |
| C7 Weekly review | `05 §17` staging run |
| T1–T5 Training | `06 §14`, E2E-6 |
| B1 InBody | AI-8, API tests |
| B2 Weight trend | The shared trend vectors |
| B3–B5 Check-ins | E2E-7, `07 §4.6` gates, PR-2 |
| B6 Measurements (P2) | `07 §5.4` gates |
| B7 Health apps (P2) | `07 §8` |
| M1–M3 Notifications | `10 §11`, `10 §12` |
| P1–P2 Purchases and entitlements | `09 §12` (1–3, 6), E2E-5 |
| P3 Rewarded ads | `09 §12` (4), E2E-4 |
| P4 Ad consent | `09 §13` |
| P5 Upgrade surfaces | Mobile unit tests, `08 §17` |
| P6 Paddle (P2) | `09 §7` (when built) |
| X1 Usage metering | `13 §10` |
| X2 Audit logging | Unit tests on `admin_session.py`, `grant_promo.py`, reconciliation |
| X3 Model registry | `03 §13` FR-X3 |
| NFRs (`00 §8`) | L1–L6, crash-free rate during the beta, the restore drill (`11 §11`), the security checklist |

---

## 12. Beta (4 weeks before public launch)

**Who:**
- TestFlight (external testing) and Play closed testing;
- **at least 50 testers**: about 70% free and 30% given Pro by promotion (`09 §6`);
- mixed phones, with at least 10 LiDAR iPhones and 10 ARCore Android phones if possible;
- recruited from the owner's network, and gym contacts with InBody access.

**Running on:** production infrastructure without HA (`00 §12`) and real AI, with the cost
guards on.

**What's collected:**
- every KPI in `13 §6`;
- Sentry crash-free sessions;
- the weekly safety review;
- InBody extraction corrections;
- portion slider changes by tier;
- a 10-question survey in week 3.

**Exit criteria (all must hold):**
1. crash-free sessions ≥ 99.5%;
2. no SEV1 or SEV2 open;
3. onboarding completion ≥ 50%;
4. no safety miss in the last 2 weeks of reviews;
5. AI cost per user within 25% of the model in `13 §2`;
6. the evaluation gates (AI-1/2/5/8) pass on the release candidate;
7. a restore drill passed during the beta.

---

## 13. Release checklist (every store release)

1. CI green on the release commit. AI-2 full suite passed within the last 7 days, or since
   the last coach change.
2. The Maestro suite passed on the phone matrix.
3. `oasdiff` shows no breaking change. The new app version works against the production
   API.
4. Release notes written. Store metadata and privacy labels updated if anything collected
   changed (`12 §6`).
5. Staged rollout plan set (`08 §13`), and the Sentry release health dashboard watched for
   48 hours.

**Launch (once) adds:** the beta exit criteria (§12), penetration-test fixes, the lawyer's
sign-off (`12 §13`), the store checklist (`08 §15`), the first restore drill (`11 §14`).

---

## 14. Bugs: severity and response times

| Severity | Examples | Respond | Fix target |
|---|---|---|---|
| SEV1 | Data exposure, wrong user's data, payments broken for everyone, the app down | Immediately | Mitigate in 4 h |
| SEV2 | Logging broken, sign-in broken for a group, a safety miss, entitlement wrong | 1 h | 24 h |
| SEV3 | A degraded feature, a wrong number on one screen, a non-blocking crash | Next working day | The next release |
| SEV4 | Cosmetic | Backlog | Planned |

**Every SEV1 and SEV2** gets a post-incident note (`11 §8`) **and a regression test**
before it's closed.

---

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why test query plans in CI? That's a production concern."**
A: Because a missing index is invisible at 100 rows and painful at 10 million. The volume
seed reproduces production-scale data in CI, so the planner makes production-like choices,
and a regression fails the build instead of reaching users (DB-12).

**Q: "How do you load-test the coach without spending thousands?"**
A: The language-model client has a stub mode with realistic timing. Load tests measure
*our* system: the database, the streaming path, the lease. The model's own latency is
measured separately in AI-2 and in production monitoring (§9).

**Q: "How do you know the IDOR tests cover new endpoints?"**
A: They're generated from the OpenAPI document. Every new `{id}` route is tested
automatically, and a route missing from the document fails the contract check (API-7,
`02 §10`).

## COMMON MISTAKES

- **Recording live AI responses as "evaluations".** A replayed fixture tests code; an
  evaluation tests the model.
- **Seeding EXPLAIN tests with tiny tables.** The planner chooses sequential scans
  legitimately and the test proves nothing.
- **Writing E2E tests that depend on live recognition or live AI output.** Use the staging
  test modes and stubs.
- **Skipping concurrency tests** because "it worked when I clicked it" (DB-6–DB-9).
- **Closing a SEV2 without adding a regression test** (§14).
- **Running load tests against production,** or with real model calls (§9).
