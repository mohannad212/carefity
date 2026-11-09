# 13 — Costs, Unit Economics, Analytics & KPIs

**Product:** Carefity · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00 §12`, `05 §13`, `09`, `11 §9`.

---

## WHY THIS FILE EXISTS

The owner asked three money questions: what it costs with no subscribers, when it breaks
even, and whether ads can cover part of the cost. `00 §12` answers them briefly. This file
holds the model behind those answers:
- every price input with its source and date;
- the formulas;
- how sensitive the result is to each assumption;
- the guards that stop costs running away;
- the analytics events and KPIs that replace estimates with measured numbers after launch.

## WHAT PROBLEM IT SOLVES

AI products can lose money quietly: one prompt change that stops caching, one runaway tool
loop, one generous free feature. This file makes cost visible per user, per feature and
per day, sets limits before launch, and defines what success looks like, so decisions are
based on data.

---

## 1. Price inputs (re-check every quarter: `ops/price-check.md`)

| Input | Value | Source / date |
|---|---|---|
| Claude Haiku 5.5 | $0.10 / $0.50 per MTok (prompts ≤ 100K); cache reads 0.1×; 5-minute cache writes 1.25× | `claude-api` skill table, cached 2026-10-06 |
| Claude Sonnet 5.5 | $2 / $10; cache reads $0.20 | Same |
| Claude Opus 5.5 | $4 / $20; cache reads $0.20 | Same |
| Batch API | 50% off | Same |
| Render | Web, worker or private service 1 CPU/2 GB $25; 2 CPU/4 GB $85. Postgres 2 CPU/4 GB $75. Pro workspace $25. | render.com/pricing, 2026-11-02 |
| App Store / Google Play commission | 15% (Apple Small Business Program; Google subscriptions) | `00` research |
| RevenueCat | Free up to $2,500 monthly tracked revenue, then 1% | 2026 pricing |
| Paddle (P2) | 5% + $0.50 per transaction | 2026 |
| AdMob rewarded eCPM (2026 benchmarks) | ~$15 US and UAE (iOS + Android average); Middle East Android ~$2.30, iOS ~$8.40; banners $0.05–0.55 | Mistplay mobile eCPM report, 2026 |
| Photo moderation (own inference service, `07` B6) | CPU time only, no per-image fee | — |
| Cloudflare R2 | $0.015 per GB-month beyond 10 GB free; no egress charge | 2026 |
| PostHog / Resend / Sentry free tiers | 1M events / 3,000 emails / 5,000 errors per month | 2026 |

---

## 2. Unit-cost model (`ops/model/unit_economics.xlsx`, with the formulas below)

### 2.1 Cost of an active free user per month (`c_free`)

| Part | Formula | Base value |
|---|---|---|
| Coach chat | messages/day × 30 × $/message (`05 §13.2`) | 2 × 30 × $0.0012 ≈ $0.072 |
| Food fallback | fallbacks/day × 30 × $0.0005 | 1 × 30 × $0.0005 = $0.015 |
| InBody | readings × $0.02 | $0.02 |
| Onboarding (one-time, spread over 6 months) | $0.15 ÷ 6 | $0.025 |
| Inference CPU share | (inference cost ÷ total recognitions) × recognitions per user | ~$0.01 |
| Storage, push, database share | — | ~$0.01 |
| **Total** | | **≈ $0.15** |

### 2.2 Cost of a Pro user per month (`c_pro`)

| Part | Base value |
|---|---|
| Chat (5 a day over 2–3 sessions) | ≈ $2.7 |
| Plans (personalisation, block reviews) | ≈ $0.4 |
| Weekly reviews and check-in texts (batch) | ≈ $0.1 |
| InBody (2 readings a month) | $0.04 |
| Infrastructure share | ≈ $0.1 |
| **Total** | **≈ $3.3** (typical); heavy users $8–10, capped by fair use |

### 2.3 What each subscriber brings in

- **VAT first:** `net_price = list_price × (1 − v)`, where `v` is the VAT/GST share of a
  price that includes tax.
  - US and Canada store prices **exclude** tax: `v = 0`.
  - The UK is `1/6` (20% VAT included). Germany is `0.19/1.19`.
- **Then the store:** `proceeds = net_price × 0.85`.
- **Monthly plan:** `contribution_m = proceeds − c_pro − 1% RevenueCat`.
  - US: $12.99 × 0.85 − $3.3 − $0.13 ≈ **$7.6**
  - UK (20% VAT included): $12.99 × (5/6) × 0.85 − $3.43 ≈ **$5.8**
- **Yearly plan:** `contribution_y = ($79.99 × (1 − v) × 0.85) ÷ 12 − c_pro − 1%`
  - US ≈ $5.67 − $3.36 ≈ **$2.3 a month**

### 2.4 What ads bring in per free user per month

`r_ad = share who watch × views per watcher per month × eCPM / 1000`.

- **Base case** (an English-speaking global mix, blended rewarded eCPM about $8): 20% of
  free users watch about 30 ads a month → 0.2 × 30 × 8 / 1000 ≈ **$0.048**.
- That covers **about 30% of `c_free`**. Ads don't pay salaries, but they do pay for
  themselves.
- **They also move the break-even noticeably** (§2.6), so `00 §12`'s "10–30%" is the
  right range to plan with.

### 2.5 Break-even

`Pro subscribers needed = (F + N_free × (c_free − r_ad)) / contribution`

- `F` = $330 a month at launch (`11 §9.1`).
- With ads (`c_free − r_ad ≈ $0.10`), and contribution mixed 50/50 monthly/yearly (US
  ≈ $4.95):

| Active free users | Running cost after ad revenue | Subscribers needed | Share of free users |
|---|---|---|---|
| 1,000 | $430 | 87 | 8.7% |
| 5,000 | $830 | 168 | 3.4% |
| 10,000 | $1,330 | 269 | 2.7% |
| 50,000 | $5,330 + bigger servers (~$700) = $6,030 | 1,218 | 2.4% |

`00 §12` shows the version without ads, rounded conservatively.

### 2.6 Sensitivity

**What changes the break-even share at 10,000 free users:**

| Change | Break-even share |
|---|---|
| Base case (above) | 2.7% |
| Pro AI cost $2.0 instead of $3.3 | 2.1% |
| Pro AI cost $4.5 | 3.5% |
| Yearly share 20% (instead of 50%) | 2.0% |
| Yearly share 80% | 4.0% |
| 30% of revenue from VAT-inclusive countries | 2.9% |
| No ads (`c_free` net $0.15 instead of $0.10) | 3.7% |
| Free usage doubled (`c_free` $0.30, ads unchanged) | 5.8% |

**What matters most, in order:**
1. how much free users use (keep the free limits honest, §3);
2. how many choose yearly (the yearly plan's margin is thin);
3. whether ads run;
4. Pro AI cost;
5. where the revenue comes from (VAT).

**Ads matter more than they first appear:** at 10,000 free users, switching them off
raises the break-even share from 2.7% to 3.7%.

---

## 3. Levers (options with triggers; none of these are decisions yet)

| Lever | When to consider it | Effect |
|---|---|---|
| Raise the yearly price to $89.99, or test $99.99 | After 60 days, if more than 60% of buyers choose yearly and yearly renewal is below 30% | +$0.7 to +$1.4 per yearly subscriber per month |
| A regional price drop in low-conversion markets | After 60 days, per-country data | More conversions where the price is the barrier |
| Pro context window (the rollover threshold in `05 §4.5`) | If chat is more than 80% of Pro AI cost | Each −2,000 tokens ≈ −8% chat cost |
| Routing Pro small talk to Haiku | **Only if** the evaluation gate (`05 §12`) passes for a "simple turns" route | Up to −40% chat cost |
| Free fair use (5 messages a day; the fallback at 5 scans a day) | If `c_free` goes above $0.20 | A direct effect |
| Rewarded ad cap (3 a day) | If ad revenue is above the AI cost of the bonus messages by more than 3× and retention is unaffected | More ad revenue, and more free value |

---

## 4. Cost guards (FR-X1)

- **Per user each day** (`05 §13.3`): free $0.03, Pro $1.00, computed from
  `ops.ai_usage_event` (`01 §10.6`).
- **Per feature each day:** a forecast is stored in `ops/model/forecast.json` (cost per
  active user × the active users expected). **An alert fires at 80%** (`11 §7`).
- **Global:**
  - the Anthropic organisation's monthly spend limit is set at **2× the forecast**, which
    stops a disaster without blocking normal growth;
  - at **120%** of the daily forecast, the food fallback switches off automatically
    (`features.recognition_fallback`). **Coach chat for Pro is never switched off.**
- **Infrastructure:** Render's billing alerts at $400 and $600 a month. The AWS budget is
  $25 a month, with an alert.
- **Cache health:** the Pro chat cache-hit alert below 60% (`05 §4.6`). This is the most
  common cause of a silent increase in cost.

---

## 5. Analytics events (PostHog; enforced through the allowlist, `08 §11`)

**Naming:**
- events are `object_action` in snake_case;
- every property name and value type is in `mobile/src/analytics/allowlist.ts` (and
  `backend/app/analytics/allowlist.py` for server-side events).

**Properties sent with every event:**
- `platform`, `app_version`, `tier` (free/trial/pro), `has_lidar`, `has_arcore_depth`;
- `unit_system`, `signup_week` (an ISO week), `store_country` (from the store, when
  known).

**Events and their properties:**

| Area | Event: properties |
|---|---|
| **Account** | `signup_started`: `method` · `signup_completed`: `method` · `login_completed`: `method` |
| **Onboarding** | `onboarding_step_completed`: `step` · `onboarding_completed`: `used_chat`, `used_form`, `minutes_bucket` · `plan_generated`: `kind` |
| **Logging** | `meal_logged`: `source`, `item_count`, `used_fallback`, `depth_source`, `portion_adjusted`, `taps` · `meal_log_failed`: `reason_code` · `barcode_scanned`: `found` · `food_search_performed`: `results_bucket` · `weight_logged`: `source` |
| **Coach** | `coach_message_sent`: `tier` · `coach_reply_completed`: `latency_bucket`, `tool_rounds` · `coach_quota_hit`: (none) · `coach_feedback_given`: `kind` |
| **Upgrade and billing** | `upgrade_prompt_shown`: `surface`, `trigger` · `upgrade_prompt_dismissed`: `surface`, `trigger` · `paywall_viewed`: `trigger`, `offering` · `trial_started`: `product` · `purchase_completed`: `product`, `period` · `restore_completed`: (none) · `subscription_changed` (from the server): `tier`, `status`, `source` |
| **Ads** | `rewarded_ad_offered`: `feature` · `rewarded_ad_started`: `feature` · `rewarded_ad_rewarded` (from the server): `feature` |
| **Training** | `workout_started`: `planned` · `workout_completed`: `sets_bucket`, `duration_bucket` · `pr_achieved`: (none) |
| **Body** | `inbody_uploaded`: `file_type` · `inbody_confirmed`: `fields_corrected` · `checkin_started` · `checkin_completed` · `checkin_photo_rejected`: `reason` |
| **Notifications** | `notification_permission_answered`: `granted` · `notification_opened`: `template_key` |
| **Data** | `export_requested` · `account_deleted` (from the server) |

**Never sent:**
- weights, body fat, calories, macros, food names, InBody values;
- chat text;
- safety categories (counted only in our own database, `coach.safety_event`);
- injuries or exclusions;
- any free text.

**The allowlist wrapper rejects unknown properties, and a test asserts it.**

---

## 6. KPIs and launch targets (assumptions to calibrate after 8 weeks of real data)

| Area | KPI | Initial target |
|---|---|---|
| Activation | Onboarding completed / sign-ups | ≥ 60% |
| Activation | First meal logged within 24 h | ≥ 50% |
| Activation | Plan generated / sign-ups | ≥ 55% |
| Engagement | DAU / MAU | ≥ 25% |
| Engagement | Logging days per active week | ≥ 4 |
| Retention | D1 / D7 / D30 (share of sign-ups still active) | ≥ 35% / 18% / 8% |
| Monetization | Trial starts within 14 days of activation | ≥ 8% |
| Monetization | Trial → paid | ≥ 30% |
| Monetization | Ever-paid share of activated users by month 3 | ≥ 3% |
| Monetization | Monthly-plan churn | ≤ 12% a month |
| Monetization | First yearly renewal | ≥ 30% |
| Monetization | Refund rate | ≤ 3% of purchases |
| Unit economics | AI cost per free MAU / per Pro user | ≤ $0.20 / ≤ $3.50 |
| Unit economics | Gross margin (revenue after stores − AI − infrastructure) | ≥ 55% by month 6 |
| Quality | Recognition correction rate (top 20 labels) | ≤ 20% |
| Quality | Share of photos needing the fallback | ≤ 25% |
| Quality | Portion slider moved more than 25% | ≤ 30% of meals |
| Quality | Coach evaluation score / safety gate | ≥ 4.2 / 100% |
| Quality | "Report this reply" per 1,000 coach messages | ≤ 2 |
| Reliability | Availability / crash-free sessions | ≥ 99.9% / ≥ 99.5% (`00 §8`) |

**These targets are hypotheses for a new product.** At week 8 they're replaced by the
measured baseline plus improvement goals, and the change is recorded here with the date.

---

## 7. Dashboards

| Dashboard | Main tiles | Source |
|---|---|---|
| **Business** (weekly) | Monthly recurring revenue, subscribers by plan, active trials, trial conversion by cohort, churn, refunds, revenue by store country | `scripts/business_report.py` (read-only SQL on `billing.*`) → `ops/reports/business-<week>.md`. P2: Metabase on a read replica (`11 §12`). |
| **Cost** (daily) | AI cost by feature, model, tier and day; the distribution per user; cache-hit ratio; infrastructure spend | `ops.ai_usage_event` → the `ai_cost_daily` job → report + alerts |
| **Product** | Activation funnel, retention cohorts, upgrade funnel per trigger (prompt shown → trial → paid), notification performance | PostHog |
| **Quality** | Recognition weekly report (`03 §11`), portion monitoring (`04 §8`), InBody corrections, coach evaluation history, safety review counts | Reports in `training/reports/*` and `ops/reports/*` |
| **Reliability** | Uptime, latency, errors, jobs, database health | Better Stack, Sentry, Render |

---

## 8. Experiments

- **Price and paywall tests:** RevenueCat Experiments, one at a time, with at least 2 weeks
  and 200 paywall viewers per variant before any conclusion. **The guardrails:** refund
  rate, D30 retention.
- **App experience tests:** PostHog feature flags for upgrade triggers, onboarding
  variations and notification copy. **The guardrails:** opt-out rates, D7 retention,
  safety events.
- **Never experimented on:** safety content, consent wording, or anything that changes what
  data is collected without new consent.

---

## 9. When things are reviewed

| When | What | Who |
|---|---|---|
| Weekly (30 min, Monday) | KPIs, cost dashboard, safety review (`12 §8`), the top issues | Owner |
| Monthly | The unit-economics model with actual numbers, the restore drill (`11 §11`), dependency updates | Owner |
| Quarterly | Price check (§1), pricing review (§3), roadmap review (`15`), legal and compliance update | Owner (+ lawyer as needed) |

---

## 10. Code layout and acceptance criteria

```
backend/app/analytics/allowlist.py · posthog_server.py
backend/scripts/business_report.py · ai_cost_report.py
mobile/src/analytics/allowlist.ts · posthog.ts
ops/model/unit_economics.xlsx · forecast.json · ops/price-check.md · ops/reports/
```

| Item | Accepted when |
|---|---|
| Allowlist | An event with a property that isn't allowlisted is dropped and logged (unit test, phone and server) |
| Cost tracking | Every model call writes `ops.ai_usage_event`. The daily report matches the Anthropic console within ±3% over a 7-day staging run. |
| Guards | The synthetic 120% scenario disables the fallback automatically, and alerts fire at 80% |
| Business report | Generated weekly from read-only SQL, with monthly recurring revenue reconciled against the RevenueCat dashboard within ±2% |
