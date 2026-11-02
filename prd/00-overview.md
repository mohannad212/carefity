# 00 — Product Overview, Scope & Locked Decisions

**Product:** Carefity (name chosen by the owner on 2026-11-02; trademark search and domain are still open, O12).
**Status:** this is a specification; nothing in it is built yet.
**Written:** 2026-11-02, against commit `146cf80` on `develop` (the NutriLens GP2 codebase).
**Spec set:** `prd/00` – `prd/15` (index in §16). Start here. Every other file assumes you
have read this one.

---

## WHY THIS FILE EXISTS

NutriLens was built as a graduation project. Its job was to prove that one photo can be
turned into a nutrition log. Carefity is the commercial product built on top of it: an AI
personal trainer that takes a user from a goal ("lose 6 kg", "build muscle") to a plan, and
coaches them through it every day.

This file fixes the decisions that every other spec depends on: who the product is for,
what the free and paid plans contain, what we deliberately do not build, and which defects
in the current code must be fixed first. The remaining files describe *how* to build it.
This one describes *what* to build and *why*. It is written so a reader who wasn't part
of the conversation can still follow it.

## WHAT PROBLEM IT SOLVES

People who want to change their body run into three problems:

1. **They don't know what to do.** Their gym hands them an InBody printout that nobody
   explains, and free plans online aren't tailored to them.
2. **They can't keep track.** Logging food takes too much effort, so they stop within two
   weeks.
3. **Nobody adjusts the plan.** A plan that doesn't react to their real progress becomes
   useless within a month.

A human personal trainer fixes all three, but costs $150–400 a month. Carefity aims to do
most of what a trainer does for $12.99 a month. Its free plan is good enough that people
download it, stay, and see why Pro is worth paying for.

---

## 1. Vision

> Your personal trainer in your pocket: it knows your body, plans your training and food,
> watches your progress, and adjusts — every day, for the price of one coffee a week.

## 2. Who it's for

| User | What they need | Priority |
|---|---|---|
| **Gym-goer with a goal** (18–45, trains 2–5×/week) | A plan built for them, food logging that takes seconds, someone to ask | Primary |
| **Beginner** (doesn't train yet) | A safe starting program, encouragement, simple food guidance | Primary |
| **InBody owner** (their gym has one) | Someone to explain the printout and turn it into a plan | Primary — this is our clearest pitch |
| **Data-driven user** (wearable, smart scale) | Plans that adapt to their real numbers | Secondary (phase 2) |

**Who it is not for:** anyone under 18 (D3); people managing a medical condition with diet
(diabetes, kidney disease, eating disorders); and pregnancy. In all of these cases the
coach refers the person to a professional (`05 §Safety`).

## 3. Positioning: why choose us over free coaches from big companies

Google, WHOOP, Apple and MyFitnessPal all ship AI coaches. Some are free, and most require
their own hardware. We don't win by having more features than them. We win on four
specific things:

1. **Free photo logging that works.** Competitors charge for photo calorie counting. Ours
   is free and unlimited because our own model runs it, not a paid API (D17).
2. **InBody-first.** Upload a photo of the printout and get a plan built on your actual
   lean mass, not on population averages.
3. **Depth-aware portions.** On phones with LiDAR or depth support, portion estimates use
   real 3D measurements (§11). We only advertise this once the accuracy gain is measured.
4. **Honest numbers.** Every estimate comes with a range, and the coach says when it isn't
   sure. This is the same rule NutriLens already follows ("never a single fabricated
   number", `00-product-overview.md` glossary), and in health products it builds trust.

---

## 4. DECISIONS ALREADY MADE (do not re-litigate)

These decisions were taken by the product owner on 2026-11-02. Change one only if the owner
reopens it explicitly.

| # | Decision | Reason |
|---|---|---|
| D1 | **Launch market: global, English only.** All user-facing strings live in translation files from the first day, so adding languages later is just translation work. | Widest reach. Other languages can follow without code changes. |
| D2 | **iOS and Android together**, from one Expo / React Native codebase. **Expo development builds** replace Expo Go. | The depth modules (§11), in-app purchases and ads all need native code, which Expo Go can't load. |
| D3 | **18+ only, for the whole app.** Signup asks for a birth date, and anyone under 18 is refused (no parental-consent path). | Removes child-privacy law obligations, removes the risk of minors uploading body photos, and avoids calorie restriction for teenagers. |
| D4 | **The company is registered in Jordan.** Mobile payments go through Apple In-App Purchase and Google Play Billing, managed by **RevenueCat**. Web payments go through **Paddle** as merchant of record. **No Stripe.** | Stripe doesn't serve Jordanian businesses. Google Play supports merchant registration in Jordan (payouts in USD). Paddle accepts sellers anywhere except sanctioned countries. |
| D5 | **Pro costs $12.99/month or $79.99/year.** Lower prices in poorer countries use each store's per-country price tiers. **7-day free trial**, once per store account. | The middle of the AI-coach price range. The yearly plan is about 49% cheaper per month, to keep users longer. The stores enforce one trial per account. |
| D6 | **Free plan: 5 coach messages per local calendar day, forever.** Rewarded ads add +1 each, capped at **+3 per day**. During the trial, chat is unlimited. | The coach is our best argument for upgrading, so free users must get a taste of it every day. The cap keeps the cost of a free user under control. |
| D7 | **Ads: rewarded ads only, and only on the free plan.** The user starts each one themselves. Ads are non-personalised by default. **No ads on sensitive screens** (body photos, InBody, the health questionnaire, safety messages). | Rewarded ads pay for the extra AI they unlock. Banner ads earn almost nothing (`13`) and make a health app feel cheap. |
| D8 | **Notifications. Free:** pre-written templates, **at most 3 per week**, quiet hours 21:00–08:00 local time. **Pro:** personalised AI check-ins at most 1 per day, at most 2 notifications per day in total. Every category is opt-in. | Free notifications cost $0 in AI and don't annoy people. Personalised check-ins are a visible Pro benefit. |
| D9 | **Body photos, version 1:** guided capture, a private photo vault, and side-by-side comparison, with **no numbers**. Measurements and body-fat ranges come in **phase 2** (`07`). | Users get the main value (seeing their own change) with no accuracy risk at launch. |
| D10 | **Depth tiers for portion size:** LiDAR (iPhone Pro) → ARCore Depth (supported Android phones) → our monocular (single-camera) pipeline after its fixes. The phone checks which one it supports **for each photo**. | Uses the best sensor each phone has, and every photo is still covered (§11, `04`). |
| D11 | **No human-coach tier and no plans for gyms or businesses.** The database doesn't model coaches or organisations. | A pure consumer app, which keeps the scope realistic for one builder. |
| D12 | **Built by one person working with Claude.** Prefer managed services. **Postgres doubles as the job queue.** No Kubernetes and no microservices. | Every extra service is something one person has to run and fix at 3 a.m. |
| D13 | **Hosting starts on Render** (API, workers, model server, and managed Postgres with a standby copy and 7-day point-in-time recovery), behind Cloudflare, with file storage on Cloudflare R2. Move to AWS when one of the triggers in `11` is hit. | The quickest way to launch that still keeps "no lost data" and "almost no downtime" (§8). Render's managed Postgres provides automatic standby failover, point-in-time recovery and a built-in PgBouncer pooler (`11`). |
| D14 | **The language model is Claude. Starting roles:** Haiku 5.5 for free-plan chat and the food-photo fallback; Sonnet 5.5 for Pro chat and reading InBody sheets; Opus 5.5 for personalising plans and the 4-week reviews. The final model for each job is decided by evaluation (`05`). | The roles match each job's value to its cost. The evaluation is what makes the final choice. |
| D15 | **The language model never calculates numbers by itself.** A rules engine computes and checks every calorie, macro, set and rep target (`06`). | A language model will occasionally suggest a 900-kcal diet. A rules engine blocks it every time. |
| D16 | **Body photos are never sent to the language model.** | Privacy, plus model vision is unreliable at judging bodies (`07`). |
| D17 | **EfficientNet-B4 stays the main food recogniser.** Claude is only a fallback (this extends `12-llm-fallback-recognition.md` D1). | Free unlimited photo logging is only affordable because our own model handles most photos. |
| D18 | **Nutrition values are copied onto each meal item when it is logged.** | Fixing a food's entry later must never silently change last month's totals (`01 §5`). |
| D19 | **Images are stored only with explicit consent.** Meal photos are not stored by default. Body photos are stored, because that *is* the feature, but only after a separate consent. Using any photo for training needs its own opt-in. | This replaces the GP2 rule that "images are never stored" (`02-database-schema.md` header) with a rule based on consent. |
| D20 | **The spec set lives in `prd/` and is written one file at a time**, each reviewed before the next. | The project owner's working style. |

---

## 5. Plans and limits

The **trial is the same as Pro.** Every limit below is enforced **on the server** from the
`billing.plan_limit` table (`01 §9`), never hard-coded in the app. That way, changing "5 a
day" to "4 a day" is an update to one table row, not a new app release.

| Feature | Free | Pro / trial |
|---|---|---|
| Photo food logging with our own model | Unlimited | Unlimited |
| AI food scan (Claude fallback for unknown foods, plates with several foods) | **5 per day**, +1 per rewarded ad | Unlimited (anti-abuse cap: 60/day) |
| Depth-assisted portions (LiDAR / ARCore) | Yes. It runs on the phone, so costs us nothing. | Yes |
| Barcode, food search, manual entry, quick-add | Unlimited | Unlimited |
| Calorie and macro targets | Fixed formula (Katch-McArdle if InBody gives lean mass, otherwise Mifflin-St Jeor) | **Adaptive**: recalculated weekly from the real weight trend |
| Coach chat | **5 messages per day** (Haiku), +1 per rewarded ad (max +3) | Unlimited with fair use (Sonnet). After 100 messages a day the reply is "let's continue tomorrow". |
| Onboarding interview | Yes. It doesn't count toward the 5. | Yes |
| Training plan | **Starter plan** built from coach-written templates by the rules engine. No AI cost, no automatic adjustment. | **Personalised plan** (rules engine + Opus), adjusted every week, exercises swapped on request |
| Workout logger, rest timer, history | Yes | Yes |
| InBody upload | **1 reading per month**, basic explanation | Unlimited, trend explanations, plan recalculated after each reading |
| Weight tracking with trend line | Yes | Yes, plus insights from the trend |
| Body check-ins (photos) | Take photos, private vault, compare the **latest with the first** | Full timeline, compare **any two**, overlay slider, 4-week check-in report (numbers in phase 2) |
| Weekly review | Summary from a template (no AI) | Written by the AI, with plan changes |
| Notifications | Templates, ≤3 per week | Personalised, ≤1 AI check-in per day |
| Ads | Optional rewarded ads | None |
| Data export and account deletion | Yes | Yes |

**Cost reasoning behind the table:** everything free is either computed on the phone,
computed by our own models, deterministic code, or capped. The two things that cost real
AI money, unlimited chat and AI-personalised plans, are what Pro pays for.

## 6. The upgrade system: keeping Pro in view, honestly

The owner asked for an app "that would let the user always think about going to the paid
plans". The rule: **show users real value they could have, at the moment they would want
it. Never trick them.** Apple rejects misleading subscription screens (App Store
guideline 3.1.2), and dark patterns hurt long-term revenue.

**Where the upgrade appears:**

1. **Usage meters.** The chat header shows "3 of 5 messages left today". At zero, a sheet
   offers three choices: *Watch an ad (+1)* · *Go Pro: unlimited* · *Resets at midnight
   your time*.
2. **Real locked previews.** Pro features are drawn with the user's own data, with the
   number blurred. Example: "Your adaptive target based on your 3-week trend: ▒▒▒▒ kcal".
   The hidden number is **really computed**, and it's cheap because it's deterministic.
   Fake previews are banned.
3. **Moments of value.** The trial is offered right after: the first plan is built (the
   free user sees week 1 and the personalised weeks are locked); the first InBody upload;
   a 7-day logging streak; the second body check-in.
4. **Trust during the trial.** On trial day 5, a notification and an in-app banner say:
   "Your trial ends in 2 days. Here's how to cancel." Users who aren't surprised by a
   charge are less likely to ask for refunds.
5. **Limits on how often.** A full-screen paywall appears **at most once a day**, at app
   launch **at most once every 3 days**, **never in the middle of logging food**, and
   **never on top of safety content**. Smaller prompts: at most 3 a week. Every time a
   prompt is shown it is recorded in `ops.prompt_impression` (`01 §10`).
6. **Honest copy.** Price and renewal terms are clearly visible. No fake countdowns. The
   yearly plan is never pre-selected without showing the monthly price. "Restore purchases"
   is always there. The cancel instructions are one tap away.
7. **Measurement.** For each trigger we measure paywall views → trial starts → paid
   conversions (`13`). Triggers that annoy users without converting get removed.

---

## 7. Functional requirements

Phases: **P0** = foundations and fixes · **P1** = launch MVP · **P2** = after launch ·
**P3** = later. Full acceptance criteria are in `14`.

### Accounts (A)
| FR | Requirement | Phase | Spec |
|---|---|---|---|
| FR-A1 | Sign up and log in with email + password, Sign in with Apple, Sign in with Google | P0 | 02 |
| FR-A2 | Age gate: birth date at signup, refused if under 18 | P0 | 02, 12 |
| FR-A3 | Sessions: short access token (15 min) + rotating refresh token, with detection of reused tokens | P0 | 01 §3, 02 |
| FR-A4 | Lockout after repeated failed logins that **expires** (escalating delays), plus rate limits per IP and per account. Resetting the password unlocks the account. | P0 | 02 |
| FR-A5 | Password reset and email verification | P0 | 02 |
| FR-A6 | Account deletion inside the app: irreversible, removes database rows **and** stored files, and tells third parties | P0 | 01 §11, 12 |
| FR-A7 | Data export (JSON + photos zip), delivered within 72 h | P1 | 12 |
| FR-A8 | Consent centre: view and change each consent; every change is logged with a version | P0 | 01 §3, 12 |
| FR-A9 | Units and time zone: metric/imperial, automatic from the phone's locale, editable. The time zone follows the device. | P0 | 01 §2 |

### Onboarding and profile (O)
| FR | Requirement | Phase | Spec |
|---|---|---|---|
| FR-O1 | Onboarding interview: a conversational flow that fills a **structured** profile (goal, target, deadline, experience, days per week, minutes per session, equipment, food preferences) | P1 | 05, 06 |
| FR-O2 | Health readiness screen (PAR-Q+). Any "yes" limits the plan and shows a "see a doctor first" message | P1 | 05, 12 |
| FR-O3 | Injuries and limitations stored as structured rows; the plan engine excludes exercises that conflict with them | P1 | 06 |
| FR-O4 | Short eating-disorder risk screen. A positive result turns off weight-loss targets and calorie counting nudges, and shows support resources | P1 | 05, 12 |

### Nutrition (N): today's NutriLens, fixed and extended
| FR | Requirement | Phase | Spec |
|---|---|---|---|
| FR-N1 | Photo food logging with our own model (Food-101 now, plus the second dataset when trained) | P0 | 03 |
| FR-N2 | Claude fallback when our model is unsure or the food is outside its classes (spec 12, updated) | P0 | 03 |
| FR-N3 | **Several foods per plate**: segment the plate, then recognise each part | P1 | 03 |
| FR-N4 | **Depth tier detection and capture**: LiDAR / ARCore Depth / monocular (§11) | P2 (after the test phones arrive, §17 Q5; `15` M10) | 04 |
| FR-N5 | Portion range plus a confirmation slider (as today), with the depth source recorded on every estimate | P0 | 04 |
| FR-N6 | Barcode scanning (Open Food Facts plus other sources) | P1 | 03 |
| FR-N7 | Food search with autocomplete that tolerates typos | P1 | 01 §5, 03 |
| FR-N8 | Custom foods, recipes and quick-add (calories/macros only) | P1 | 03 |
| FR-N9 | Calorie and macro targets: Katch-McArdle when lean mass is known, otherwise Mifflin-St Jeor. Pro: adaptive. | P1 | 06 |
| FR-N10 | Daily dashboard served from a pre-computed daily summary (one row read) | P0 | 01 §5 |
| FR-N11 | Meal history with keyset pagination (no OFFSET), edit and delete | P0 | 01, 02 |

### Coach (C)
| FR | Requirement | Phase | Spec |
|---|---|---|---|
| FR-C1 | 24/7 chat that streams replies; the model depends on the plan (D14) | P1 | 05 |
| FR-C2 | Daily quota enforced exactly on the server (5 free + up to 3 rewarded) | P1 | 01 §9 |
| FR-C3 | Long-term memory: structured facts (injuries, preferences, schedule) plus a rolling summary | P1 | 05, 01 §8 |
| FR-C4 | Coach tools: read profile, logs and plan; propose a plan change (checked by the rules engine); log a workout; schedule a check-in | P1 | 05 |
| FR-C5 | Safety layer: red-flag detection (chest pain, fainting, self-harm, disordered eating, pregnancy, suspected minor) → stop coaching, show resources, log the event | P1 | 05, 12 |
| FR-C6 | "This is an AI" shown at onboarding and in the chat header | P1 | 12 |
| FR-C7 | Weekly review (Pro: written by AI; free: from a template) | P1 | 05, 10 |

### Training (T)
| FR | Requirement | Phase | Spec |
|---|---|---|---|
| FR-T1 | Exercise library (names, muscles, equipment, instructions, media, contraindications) | P1 | 06 |
| FR-T2 | Plan engine: coach-written templates → a plan for the user; Pro adds personalisation by Opus, checked by the rules engine | P1 | 06 |
| FR-T3 | Workout logger: sets, reps, load, RIR (reps left in reserve), rest timer, history, "last time you did this" | P1 | 06 |
| FR-T4 | Progression rules (double progression and RIR-based), deload weeks | P1 | 06 |
| FR-T5 | Weekly adjustment (Pro) based on adherence, performance and weight trend | P1 | 06 |

### Body (B)
| FR | Requirement | Phase | Spec |
|---|---|---|---|
| FR-B1 | InBody: photo or PDF → structured extraction by Claude → validation (lean + fat = weight, within tolerance) → user confirms | P1 | 07 |
| FR-B2 | Weight log with a smoothed trend line | P1 | 07 |
| FR-B3 | Guided body photos: front, side, back; checks for tilt, framing and pose; timer | P1 | 07 |
| FR-B4 | Body photos are checked for nudity before storage; faces are cropped or blurred | P1 | 07, 12 |
| FR-B5 | Private vault and side-by-side comparison (tiers per §5) | P1 | 07 |
| FR-B6 | Measurements and body-fat **ranges** from photos, calibrated per user against their InBody results | P2 | 07 |
| FR-B7 | Import from HealthKit / Health Connect (weight, steps, workouts, sleep) | P2 | 07 |

### Notifications (M)
| FR | Requirement | Phase | Spec |
|---|---|---|---|
| FR-M1 | Push notifications with category opt-ins and quiet hours | P1 | 10 |
| FR-M2 | Frequency caps per plan (D8), enforced on the server | P1 | 10, 01 §10 |
| FR-M3 | Personalised AI check-ins (Pro) | P1 | 10, 05 |

### Payments and ads (P)
| FR | Requirement | Phase | Spec |
|---|---|---|---|
| FR-P1 | In-app subscriptions through RevenueCat (monthly, yearly, 7-day trial), restore purchases | P1 | 09 |
| FR-P2 | Entitlements decided on the server from RevenueCat webhooks, each event processed exactly once | P1 | 01 §9, 09 |
| FR-P3 | Rewarded ads (AdMob), **verified on the server** before any bonus is granted | P1 | 09 |
| FR-P4 | Consent to ads (Google's consent tool for GDPR, Apple's tracking prompt only if personalised ads are used) | P1 | 09, 12 |
| FR-P5 | Paywall and upgrade surfaces with frequency caps (§6) | P1 | 08 |
| FR-P6 | Web checkout through Paddle | P2 | 09 |

### Operations (X)
| FR | Requirement | Phase | Spec |
|---|---|---|---|
| FR-X1 | AI usage metering per call (tokens and cost), visible per user and per feature | P1 | 01 §10, 13 |
| FR-X2 | Admin access to user data is logged in an audit table; no admin UI in P1 | P1 | 01 §10, 12 |
| FR-X3 | Model registry: every served model version recorded and can be rolled back | P0 | 01 §6, 03 |

---

## 8. Non-functional requirements

| Area | Target | How it's tested |
|---|---|---|
| **Availability** | API ≥ **99.9%** a month (≤ 43 min downtime) | Uptime monitor, measured externally |
| **Data loss (RPO)** | At most **5 minutes** of writes lost for any failure inside the hosting region (point-in-time recovery). At most **6 hours** if the whole region or provider account is lost (an off-site dump every 6 hours, `11 §6`). | The restore drill (`11 §11`) |
| **Recovery time (RTO)** | Database failover in **< 2 minutes** (automatic). A restore inside the region within **1 hour**. A rebuild in another region within **4 hours** at launch scale (`11 §8`). | A failover test every quarter, and a restore drill every month |
| **Read speed** | Dashboard, history, plan: p95 **< 300 ms** on the server | Load test (`14`) |
| **Database time** | Hot queries p95 **< 20 ms**; no query over 100 ms on the request path | `pg_stat_statements` + an EXPLAIN test in CI (`01 §13`) |
| **Recognition** | Our model: p95 **< 3 s** end to end. With Claude fallback: p95 **< 7 s** | Load test |
| **Chat** | First streamed text **< 2 s** at p95 | Synthetic probe |
| **Concurrency** | 500 concurrent users without missing the targets above (launch scale) | Load test |
| **App stability** | Crash-free sessions **≥ 99.5%** | Sentry |
| **Offline** | Food and workout logging work offline and sync later with no duplicates (IDs created on the phone, `01 §2`) | E2E test in airplane mode |
| **Security** | TLS 1.2+, passwords hashed with Argon2id, users' data isolated by row-level security, secrets only on the server | `12` checklist and a penetration test before launch |
| **Privacy** | No health data in analytics or ad SDKs; every stored image has a consent record | Automated audit of analytics events |
| **Cost guard** | AI cost **≤ $0.20 per active free user** and **≤ $3.50 per typical Pro user** a month. Per-user daily caps: $0.03 free, $1.00 Pro (`05 §13.3`). | Daily cost report (`13`), alert at 80% of forecast |
| **Accessibility** | WCAG 2.2 AA; touch targets ≥ 44 pt; colour is never the only signal (as in `07 §9` today) | Manual audit + automated linting |

---

## 9. Fixes carried over from NutriLens

Each item below is a real defect found in the code at `146cf80`, with evidence. These
fixes are **phase P0**: they land before any new feature is built on top.

| # | Defect | Evidence | Fix (spec) |
|---|---|---|---|
| F1 | **Lockout is permanent, so anyone can lock any account.** Five failed logins set `account_locked=True` and there is no code that ever unlocks it. Knowing someone's email is enough to lock them out for good. | `backend/app/services/auth_service.py:148`; `grep` finds no unlock path in `app/` | Lockout that expires with escalating delays (`locked_until`), plus rate limits per IP and per account; a password reset unlocks (`01 §3`, `02`) |
| F2 | **No refresh tokens.** The access token lasts 60 minutes and any 401 logs the user out, so users are signed out every hour. | `backend/app/config.py:97`; `HANDOFF.md` §5 | 15-minute access token + rotating refresh tokens with reuse detection (`01 §3`) |
| F3 | **No account deletion.** Only meals can be deleted. Apple requires account deletion inside the app (App Store guideline 5.1.1(v)), so this blocks launch. | `backend/app/api/meals.py:184` is the only delete route | `DELETE /me` + a job that deletes stored files (`01 §11`) |
| F4 | **Timestamps have no time zone, and users have no time zone.** "Today" is calculated in the server's time zone. For a global audience, daily totals and the "5 per day" limit would reset at the wrong time. | `alembic/versions/0001_initial_schema.py:130,168,224` use `TIMESTAMP()` | `timestamptz` everywhere + `user.timezone` + a stored `local_date` (`01 §2`) |
| F5 | **Sequential integer IDs appear in URLs** (`/meals/{log_id}`): they can be enumerated, they are 32-bit, and they can't be created on the phone for offline sync. | `models.py:163,207,234,255,282` | UUIDv7 keys (`01 §2`) |
| F6 | **Email uniqueness is case-sensitive**, so `A@x.com` and `a@x.com` become two accounts. | `models.py:165` | `citext` unique (`01 §3`) |
| F7 | **Redundant indexes**: `idx_user_email` duplicates the unique constraint's own index, and `idx_meal_log_user` is a prefix of `idx_meal_log_user_time`. Both slow down writes without helping any query. | `models.py:161`, `models.py:203–204` | Index catalogue (`01 §12`) |
| F8 | **`food_item.usda_fdc_id` is unique but the cache key is (class, cooking method).** These conflict, and the current workaround loses provenance (where the data came from). | `models.py:231,235`; M5 notes | Separate the food catalogue from the label→food mapping (`01 §5`) |
| F9 | **Postgres `ENUM` types** can only grow (values can't be removed), and every change is a schema migration. | `models.py:168,184,186,213` | `text` + `CHECK` constraints (`01 §2`) |
| F10 | **Recognition only knows 101 classes.** Scrambled eggs come back as `carrot_cake` at 0.777 confidence, which is above the threshold, so the app commits silently. | `12-llm-fallback-recognition.md` §WHY | Ship spec 12 + train the second dataset (§10, `03`) |
| F11 | **One dish per photo** (single-label classifier). | `04-ml-model.md` §multi-label note | Several foods per plate (`03`) |
| F12 | **USDA's FNDDS composite-dish database is left out of search**, even though the ranking code already ranks it. | `backend/app/integrations/usda_client.py:175` vs `:170` | One-line fix, flagged "do this first" in spec 12 (`03`) |
| F13 | **The portion accuracy figure rests on only 6 weighed photos** (average error 18.2%, coverage 66.7%), and all remaining portion work is blocked on photos. | `13-portion-accuracy-backlog.md` §BASELINE, §2026-09-03 | A weighed set of 300+ photos, with and without depth, which also judges the depth tiers (`04`) |
| F14 | **Salads are probably over-estimated**: `caesar_salad` and `greek_salad` use `IRREGULAR_PILE k=0.5`, which hits the 5 cm height ceiling above 100 cm² of plate area. This is the same defect that made fries read 3–4× heavy. | `13-portion-accuracy-backlog.md`; the fries finding of 2026-08-30 | Weigh one salad first, then refit (`04`) |
| F15 | **Calorie needs use a fixed population formula** (Mifflin-St Jeor). | `06-recommendation-engine.md` §2 | Katch-McArdle when InBody gives lean mass, then adaptive (`06`) |
| F16 | **Nutrition comes only from USDA**, which is US-centric, with no barcode support. | `00-product-overview.md` §5 non-goals | Open Food Facts + other sources (`03`) |
| F17 | **No mobile test runner and no end-to-end tests.** | `HANDOFF.md` §5 ("`npm test` isn't configured") | Jest + Maestro end-to-end tests (`14`) |
| F18 | **PyTorch models run inside the web process**, so slow inference blocks request threads and every web worker carries all the models in memory. | `01-architecture.md` §1 diagram | A separate inference worker (`11`) |
| F19 | **The insight engine** (needs 7+ meals, fixed insights) is replaced by the coach. | `06-recommendation-engine.md` | Keep its macro-gap logic as a tool the coach calls (`05`) |
| F20 | **The "no image is written to disk" test** assumes images are never stored, which D19 changes. | `02-database-schema.md` header; M3's done criteria | Keep the test for the path without consent, and add a test that consent gates storage (`14`) |
| F21 | **Password hashing relies on `passlib`, which is unmaintained.** The repo already pins `bcrypt==4.0.1` to work around it breaking on newer bcrypt. | `backend/pyproject.toml` (the `bcrypt==4.0.1` comment) | `argon2-cffi` (Argon2id) (`02 §4`) |
| F22 | **JWTs use `python-jose`.** FastAPI's own documentation has moved to `PyJWT`, and tokens have no `kid`, so the signing key can't be rotated. | `backend/pyproject.toml`; `backend/app/security.py` | `PyJWT` with a `kid` header and two active keys (`02 §4`) |
| F23 | **Types are copied by hand from the API spec into the app** (`src/types/api.ts`). Nothing catches drift between the two (`HANDOFF.md` rule 3). | `HANDOFF.md` §3 | Generate them from OpenAPI, with a breaking-change check in CI (`02 §10`) |

---

## 10. The second food dataset (details in `03`)

**Licence problem first.** Food-101's licence says the images belong to Foodspotting users,
and *"any use beyond scientific fair use must be negotiated with the respective picture
owners"*. That was fine for a graduation project. For a commercial product, a model
trained only on Food-101 is a legal risk. Most academic food datasets (UECFOOD-256, ISIA
Food-500, Food2K and others) have similar research-only terms. `03` must record the
licence of every training source.

**Plan:**
1. **Now (P0):** keep the current EfficientNet-B4 in service, and ship the Claude fallback
   (spec 12) so foods outside Food-101 are covered from day one.
2. **Collect our own data (starts in P0, keeps going):**
   - our own photographed and weighed meals (these also become the portion test set
     from F13);
   - photos from users who opt in to "help improve recognition" (D19), labelled with
     Claude's help and confirmed by the user through the existing correction picker
     (`FoodClassPicker.tsx`);
   - any datasets whose licences allow commercial use.
3. **Taxonomy `world_v1`:** about 300–500 classes for common dishes worldwide that
   Food-101 lacks (breakfasts, bowls, salads, sandwiches, wraps, everyday home cooking).
   Every class maps to a nutrition source through `nutrition.label_food_map` (`01 §5`).
4. **Model (P2):** one classifier over the combined taxonomy (Food-101 ∪ `world_v1`),
   trained with the existing pipeline (`training/`). It ships only if it beats the
   current model on the combined test set **and** doesn't get worse on the Food-101 test
   split.
5. **Removing the licence risk (P3):** once our own data covers the Food-101 classes,
   retrain without the research-only images.

## 11. Depth tiers: LiDAR, ARCore Depth, single camera (details in `04`)

**Detection happens on the phone for each capture**, through a native Expo module:

| Tier | How it's detected | What it gives |
|---|---|---|
| **LiDAR** | iOS: `AVCaptureDevice.default(.builtInLiDARDepthCamera, for: .video, position: .back)` returns a device (AVFoundation, iOS 15.4+). That means iPhone 12 Pro and later Pro models, and iPad Pro 5th generation and later. | A depth map in metres attached to the photo, **up to 768×576 for photo capture**: dense, fused from the LiDAR points and the wide camera. We request it **unfiltered**, so low-confidence points are left out rather than filled in. It comes with the camera calibration (intrinsics). AVFoundation gives more than twice ARKit's 256×192 depth resolution, so ARKit isn't used. |
| **ARCore Depth** | Android: `Session.isDepthModeSupported(Config.DepthMode.AUTOMATIC)`. Works on many phones without a depth sensor (it uses "depth from motion"), and uses a time-of-flight sensor where the phone has one. | A metric depth map. The user moves the phone slowly for about 2 seconds. |
| **Monocular** | Neither of the above, or the user denies the camera permission AR needs | Our 3-stage pipeline (`05-portion-estimation.md`) after fixes F13 and F14 |

**How depth is used:** the phone sends the photo, the depth map and the confidence map
(about 100 KB) to the server. On the server: fit the plate plane (RANSAC) → build a
height map of the food inside its segmented area → add up the volume → convert to grams
with the food's density. If the depth confidence is low, the depth estimate is blended
with the monocular one. Every estimate records its `depth_source` (`01 §5`).

**The honesty rule:** the LiDAR scanner itself measures only sparse points, at room
scale. The 768×576 map is produced by an Apple machine-learning model that fills in the
gaps using the photo, so it is most reliable for the plate surface and the food's
height. The app may only say "LiDAR-enhanced accuracy" after the depth tier beats the
monocular pipeline on the weighed set by a margin agreed in advance (`04` sets it:
**≥ 30% lower error**).

---

## 12. Cost model and break-even (details in `13`)

**Fixed costs at public launch: about $330 a month.** These are Render's list prices,
checked on 2026-11-02 (the full breakdown is in `11 §9`):

| Item | Cost/month |
|---|---|
| Render Professional workspace (needed for 7-day point-in-time recovery) | $25 |
| 2 API instances (1 CPU / 2 GB each) | $50 |
| Job worker (1 CPU / 2 GB) | $25 |
| Model server for our own models (2 CPU / 4 GB, F18) | $85 |
| Postgres 2 CPU / 4 GB with a standby copy for high availability | ~$150 |
| Storage, cron jobs, off-site backups | ~$10 |
| Apple developer fee ($99/year) | ~$8 |
| Domain | ~$2 |

Sentry, PostHog, RevenueCat, Resend and Cloudflare stay on their free tiers at this size.

**During the closed beta, about $180 a month:** run Postgres without the standby copy
and a single API instance, then switch high availability on at public launch.
**During development, about $50–60 a month** (staging on small instances).

One-off costs: a lawyer, registering the company in Jordan, an EU/UK GDPR representative
(`12`), a test iPhone with LiDAR (a used 12 Pro is enough), and a test Android phone with
ARCore Depth.

**Each active free user costs about $0.10–0.25 a month** (average assumed $0.15):

| Item | Assumed use | Cost |
|---|---|---|
| Coach chat (Haiku 5.5, about $0.00125 per message) | about 2 a day on average, 5 maximum | 7.5¢ (19¢ at the maximum) |
| AI food scans (Haiku, about $0.0005 each) | about 1 a day | 1.5¢ |
| InBody reading (Sonnet, about $0.02) | 1 a month | 2¢ |
| Server time for our models, storage | — | 1–3¢ |
| Templated notifications | ≤3 a week | about 0 |

Users who stop opening the app cost close to nothing (just database rows).

**What each subscriber leaves after the store's 15% and their AI use:**
- **AI use is about $3 a month for a typical Pro user**, modelled in `05 §13.2` with
  prompt caching: chat about $2.7, plans and reviews about $0.5.
- **Monthly plan ≈ $7.90** ($12.99 × 0.85 − $3 − about 1% RevenueCat).
- **Yearly plan ≈ $2.60 a month** ($79.99 ÷ 12 × 0.85 − $3).
- **The yearly plan's margin is thin.** `13 §3` shows how sensitive it is and the levers
  for improving it. The price stays $79.99 (D5) until real conversion data says
  otherwise.

In countries where prices include VAT (most of Europe, the UK, Australia), the store
removes the VAT before taking its 15%. That can cut what you receive from those countries
by up to about 20%. `13` models this per country.

**Pro subscribers needed to cover running costs** = (fixed $330 + active free users ×
$0.15) ÷ amount each subscriber leaves:

| Active free users | Running cost/month | Break-even, all monthly ($7.90) | Break-even, half yearly ($5.25 average) |
|---|---|---|---|
| 1,000 | $480 | 61 (6.1%) | 91 (9.1%) |
| 5,000 | $1,080 | 137 (2.7%) | 206 (4.1%) |
| 10,000 | $1,830 | 232 (2.3%) | 349 (3.5%) |
| 50,000 | $7,830 | 991 (2.0%) | 1,491 (3.0%) |

**Conclusion:**
- At **5,000 or more active free users**, running costs are covered when about **2.5–4%
  of them pay**, depending on how many choose the yearly plan.
- Below that size, the fixed costs dominate, which is why the closed beta runs without
  the standby database (about $180/month).
- The table doesn't include a salary, marketing, or bigger servers at 50k users (`11 §9`).
  Every $1,000 a month of those needs about 127–190 more subscribers.

**How much rewarded ads offset:** a rewarded view earns roughly $2–15 per 1,000 views
depending on country and platform (2026 benchmarks: about $15 in the US and UAE, about
$2.30 on Android elsewhere in the Middle East). Each view unlocks one AI action that costs
about $0.001, so **every ad pays for itself several times over**. Overall, ads are
expected to cover **10–30% of the cost of free users**. They don't cover salaries.

## 13. Ad policy (details in `09`)

- **Network:** AdMob rewarded ads, with **server-side verification** callbacks. A bonus is
  granted only after Google's signed callback arrives (`billing.ad_reward`, `01 §9`), so
  a modified app can't claim free rewards.
- **Consent first:** the ad SDK isn't even started until the consent decision is made
  (Google's consent tool for GDPR). Ads are non-personalised by default. Apple's tracking
  prompt is shown only if personalised ads are ever turned on.
- **No health data reaches ad SDKs**, ever (Apple 5.1.3). No ads for Pro or trial users.
  No ads on sensitive screens (D7).
- **Placement:** only on the "limit reached" sheet, and only when the user taps it.

## 14. Legal and safety summary (details in `12`)

- **Laws that apply:** Jordan's Personal Data Protection Law (2023) as home country; GDPR
  and UK GDPR for European users (body photos and body composition are **health data**:
  explicit consent and a data protection impact assessment); US state health-data laws
  such as Washington's My Health My Data Act; the FTC Health Breach Notification Rule.
- **Wellness, not medical device:** the FDA's January 2026 general-wellness guidance
  doesn't treat low-risk, non-invasive wellness products as devices if they make no
  diagnosis or treatment claims. The app's wording must never diagnose.
- **App stores:** Apple 1.4.1 (health accuracy, "check with a doctor"), 3.1.2
  (subscriptions), 5.1.1(v) (account deletion), 5.1.3 (health data, no ads). Google
  Play's health apps declaration.
- **AI transparency:** users are told they are talking to an AI (EU AI Act Art. 50). The
  coach never claims to be a certified trainer.
- **Safety:** calorie floors, a maximum weekly loss rate, injury exclusions, an
  eating-disorder screen, red-flag escalation (FR-C5, FR-O4).
- **Before launch:** a lawyer reviews the terms, privacy policy and every consent screen.

## 15. Out of scope

Human coaching and business/gym plans (D11) · video form checking · social feed, friends,
leaderboards · meal delivery or a marketplace · supplement sales · languages other than
English at launch (D1; the app is ready for them) · disease-specific programmes (diabetes,
kidney disease, eating-disorder recovery) · pregnancy programmes · users under 18 (D3) ·
a web app (P2 at the earliest, Q8).

## 16. Spec index (written in this order, each reviewed before the next)

| File | Contents | Status |
|---|---|---|
| `00-overview.md` | This file | ✅ written |
| `01-database.md` | Full schema, keys, indexes, partitioning, reliability, migrations | ✅ written |
| `02-api.md` | REST contract, auth, errors, idempotency, pagination, versioning | ✅ written |
| `03-recognition-and-datasets.md` | Food-101 + `world_v1`, Claude fallback, several foods per plate, licences, nutrition sources | ✅ written |
| `04-portion-and-depth.md` | Depth tiers, native module, volume from depth, weighed test set, fixes F13–F14 | ✅ written |
| `05-coach.md` | Model roles, prompts, tools, memory, evaluations, safety layer, outage behaviour | ✅ written |
| `06-plan-engine.md` | Templates, rules engine, energy formulas, progression, weekly adjustment | ✅ written |
| `07-body.md` | InBody extraction, weight trend, guided photos, vault, phase-2 numbers | ✅ written |
| `08-mobile-ux.md` | Screens, navigation, design system, upgrade surfaces, offline sync | ✅ written |
| `09-billing-and-ads.md` | RevenueCat, entitlements, Paddle, AdMob rewarded + server verification, consent | ✅ written |
| `10-notifications.md` | Templates, caps, quiet hours, AI check-ins | ✅ written |
| `11-infrastructure.md` | Hosting, failover, backups, restore drills, inference worker, AWS triggers | ✅ written |
| `12-security-privacy-legal.md` | Threat model, row-level security, consents, data protection assessment, retention, store policies | ✅ written |
| `13-costs-and-metrics.md` | Unit economics, AI cost guards, KPIs, analytics events | ✅ written |
| `14-testing-qa.md` | Unit, integration, EXPLAIN, end-to-end, load, AI evaluations, acceptance criteria | ✅ written |
| `15-build-phases.md` | P0–P3 milestones and their done criteria | ✅ written |

## 17. Resolved questions

The owner accepted the proposed default for every question on 2026-11-02. Each one is now
a decision, with the same weight as §4.

| # | Question | Decision |
|---|---|---|
| Q1 | The product name | **Carefity** (owner's choice, 2026-11-02). Before bundle IDs, the domain and store listings are created (M8), the trademark search and domain purchase (`15` O12) must clear, because bundle IDs can't be changed after release. The GitHub repo keeps the slug `appname` until the owner renames it. |
| Q2 | Is GP2 still being assessed? | **Treat it as still assessed.** Carefity lives in a **new private repository** (`15` S1). The GP2 repo (made private on 2026-11-02, with the partner's access removed) stays untouched as the graded record. All GP2 code is carried over, including the partner's files. M4 redesigns the mobile UI/UX, and the lawyer reviews the partner's code before launch (`15` S1b). `01` starts a **fresh** migration history. |
| Q3 | Rewarded bonus | **+3 per day at most**, and an ad can unlock **either** one coach message **or** one AI food scan (the user picks on the limit-reached sheet). |
| Q4 | Free AI food scans | **5 per day.** |
| Q5 | Test devices | **The depth work (`04`) is scheduled after the owner has a LiDAR iPhone (a used 12 Pro is enough) and an ARCore-Depth Android.** Until then the monocular tier ships alone. |
| Q6 | Who writes the training templates | **A certified coach is paid once to write or review them.** Templates without `reviewed_by` can't be published (`06`). |
| Q7 | Default units | **Follow the phone's region:** US → lb/ft/in, everywhere else → kg/cm. The user can change it in settings. |
| Q8 | Web | **Mobile only at launch.** Paddle web checkout comes in P2 (FR-P6). |

---

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why not let Claude work out calories and sets? It knows nutrition."**
A: It usually gets them right, and a health product can't accept "usually". Formulas and
limits are deterministic code that can be tested (D15). Claude decides *which* option fits
the person and *explains* it. The rules engine sets and checks the numbers.

**Q: "If Claude can recognise any food, why keep EfficientNet?"**
A: Cost and latency. A free user taking unlimited photos through an API would make the free
plan impossible to afford. Our model handles most photos at almost no cost, and Claude
only handles the rest (D17).

**Q: "Why is the trial unlimited when free users get 5 messages a day?"**
A: The trial has to show what Pro feels like, and the free limit has to be felt. Users who
experience unlimited coaching and then hit "2 of 5 left" understand what they'd be paying
for. The trial is once per store account, so its cost is limited.

**Q: "Why only rewarded ads?"**
A: Banner ads earn less than a cent per user per day and make a health app feel cheap. A
rewarded ad is the user's own choice, it pays for the AI it unlocks several times over,
and it reminds the user that Pro removes the limit (§12, §13).

**Q: "How do you know LiDAR makes portions more accurate?"**
A: We don't yet. That's why the claim is only allowed after a measured, agreed-in-advance
improvement on the weighed set (§11). The phone reports `depth_source` on every
estimate, so the comparison uses real production data too.

**Q: "What happens when Anthropic's API is down?"**
A: Logging, plans, workouts and the dashboard keep working; none of them need the
language model on the request path. Chat shows "Your coach is temporarily unavailable"
and the message is kept to answer later. Food recognition falls back to our model alone
(spec 12, "it degrades to today's behaviour").

## COMMON MISTAKES

- **Hard-coding limits in the app** ("5 messages") instead of reading them from
  `billing.plan_limit`. A limit the app enforces can be bypassed, and changing it would
  need an app release.
- **Counting days in UTC.** For a user in Los Angeles, "5 a day" would reset at 4 p.m. Use
  the user's local date (`01 §2`).
- **Letting the app decide whether the user is Pro.** Entitlements come only from the
  server, which learns them from store webhooks.
- **Fake locked previews.** A blurred number must be the real number, or the upgrade is
  a lie.
- **A paywall on every screen.** This hurts retention more than it helps conversion.
  Follow the caps in §6.
- **Sending body photos to the language model** "just to get a description" (D16).
- **Claiming LiDAR accuracy before measuring it** (§11).
- **Starting the ad SDK before the consent decision**, or passing it any health data.
- **Treating the trial as a separate plan in the database.** A trial is an entitlement
  whose status is `trialing` (`01 §9`).
- **Building P1 features before the P0 fixes.** A coach that gets logged out every hour
  (F2) or counts days in the wrong time zone (F4) is broken on day one.
