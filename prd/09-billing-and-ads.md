# 09 — Billing, Entitlements, Quotas & Rewarded Ads

**Product:** Carefity · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00` (D4–D7, §5, §6, §12, §13), `01 §9`, `02 §5.8, §5.13`.

---

## WHY THIS FILE EXISTS

Money has to arrive, access has to match what was paid for, and none of it can be faked.
A user who paid must be Pro within seconds, on both phones, after a refund, and after a
webhook goes missing. A free user must get exactly their allowance, including the bonus
from ads, even if they change their phone's time zone or replay an ad callback. This file
specifies the products, the purchase flow, how webhooks become entitlements, the
reconciliation that repairs what webhooks miss, and the rewarded-ad system.

## WHAT PROBLEM IT SOLVES

- **Jordan-based sales worldwide without Stripe** (D4): App Store and Google Play billing
  through RevenueCat, and Paddle for the web later (P2).
- **One server-side truth for "is this user Pro?"** across both stores, refunds, grace
  periods and transfers.
- **Exact free-plan quotas**, and the anti-abuse rules around them.
- **Rewarded ads that pay for the AI they unlock** and can't be forged.

---

## 1. DECISIONS (do not re-litigate)

| # | Decision | Reason |
|---|---|---|
| G1 | **RevenueCat is the subscription layer for both stores.** Its user ID is **our user UUID** (`Purchases.logIn(user.id)` after signing in). No anonymous purchases. | One identity everywhere. No orphan purchases. |
| G2 | **Entitlement name `pro`.** Products: `pro_monthly` ($12.99) and `pro_yearly` ($79.99), each with a **7-day free trial** as an introductory offer (D5). | The plan as decided. |
| G3 | **On every webhook, fetch the customer from RevenueCat's REST API and recompute the entitlement from that state.** The event only *triggers* the update. | Robust against events arriving out of order or going missing. The fetched state is authoritative. |
| G4 | **Nightly reconciliation** of every Pro user, every recent event, and every expiry falling within ±24 hours (§5). | Webhooks are never trusted alone (`01 §9.2`). |
| G5 | **Grace periods:** Apple Billing Grace Period **16 days**. Google Play grace period **7 days**, then account hold (no access) up to 30 days. Access continues during grace and stops during retry or account hold. | Matches the store policies and `01 §9.2`. |
| G6 | **Family Sharing is off** for the subscriptions. | Personal coaching, priced per person. |
| G7 | **Apple Small Business Program:** enrol as soon as the developer account and agreements are active. That gives a 15% commission while proceeds stay under $1M a year. Google charges 15% on subscriptions anyway. | The margin assumptions in `00 §12`. |
| G8 | **Rewarded ads only, verified on the server** (`00 §13`, D7). **Non-personalised ads only in P1.** No tracking prompt (ATT). | Privacy, and fewer consent complications. |
| G9 | **Sensitive ad categories are blocked:** weight loss, dating, gambling, alcohol, cosmetic procedures (where AdMob offers them), with a maximum ad content rating of **PG**. | A health app with eating-disorder safeguards must never show diet-pill ads (`12 §10`). |
| G10 | **The quota day's time zone follows the 24-hour rule** (`01 §2.4`, §8). | Users can't farm extra days. |
| G11 | **Paddle web checkout is P2.** First evaluate whether RevenueCat's own web-billing or Paddle integration can keep a single entitlement source; integrate Paddle directly only if not. | One source of entitlements, if possible. |

---

## 2. Store set-up (a checklist; owner actions in `15` M8)

### 2.1 Apple (App Store Connect)

1. **Developer account and agreements:**
   - enrol as an **organisation** (this needs a D-U-N-S number for the Jordan company);
   - accept the Paid Apps agreement and complete tax and banking.
   - **Confirm that Apple pays out to the company's bank in Jordan** (supported currency
     and any intermediary bank details), and record the confirmation in `15`.
2. **Small Business Program** enrolment (G7).
3. **Subscription group `Carefity Pro`:**
   - `pro_monthly` (1 month, $12.99 US tier) and `pro_yearly` (1 year, $79.99 US tier);
   - an introductory offer on each: **1 week free**;
   - Billing Grace Period: **16 days**;
   - Family Sharing: **off**.
4. **Localised display names and descriptions,** and the review screenshot of the paywall.
5. **App Store Server Notifications v2** go to RevenueCat's URL, as RevenueCat's
   set-up instructs. We never receive Apple's notifications directly.
6. **In-app purchase key** (the App Store Connect API key) uploaded to RevenueCat, for
   validating receipts and transactions.

### 2.2 Google Play (Play Console)

1. **Merchant account** for the Jordan company (merchant registration is supported in
   Jordan, with payouts in USD).
2. **Subscription `pro`:**
   - base plans `monthly` (auto-renewing, 1 month) and `yearly` (1 year);
   - an offer `trial-7d` on each (7-day free trial, eligibility "new customer
     acquisition");
   - grace period **7 days**, account hold **30 days** (G5).
3. **Real-time developer notifications** (Pub/Sub) to RevenueCat, plus the service-account
   JSON key uploaded to RevenueCat.
4. **Licence testers** for sandbox purchases.

### 2.3 RevenueCat

- **One project, two apps** (iOS, Android).
- **Entitlement `pro`**, attached to every product.
- **Offering `default`** with packages `$rc_monthly` and `$rc_annual`.
- **The paywall** is configured in RevenueCat Paywalls (`08` U11).
- **Webhook URL** `https://api.<domain>/v1/webhooks/revenuecat`, with an **Authorization
  header value** that we generate (32 random bytes) and store as
  `REVENUECAT_WEBHOOK_SECRET`.
- **A secret REST API key** for the server (`REVENUECAT_API_KEY`). It's never in the app.
- **Public SDK keys** per platform go in the app configuration (they're designed to be
  public).

### 2.4 Prices in other countries

- **Launch:** the stores' automatic equalisation from the US price.
- **After 60 days of data:** set lower prices by hand in a few large, lower-income markets
  where conversion is poor (`13 §3`). It's done in the store consoles, so no code
  changes.
- **The app always shows the store's localised price string** (`08 §5`).

---

## 3. Buying (the phone)

1. Configure: `Purchases.configure({ apiKey: <platform public key> })` at launch, then
   `Purchases.logIn(user.id)` after authenticating, and `Purchases.logOut()` when signing
   out.
2. **Paywall:**
   - RevenueCat `<Paywall>` (or `presentPaywallIfNeeded`) with the `default` offering;
   - **trial eligibility** shown correctly: iOS through
     `checkTrialOrIntroductoryPriceEligibility`, Android through the offer being present
     on the package;
   - an ineligible user sees "Subscribe", never "Start free trial".
3. **After purchase or restore:**
   - `POST /billing/refresh` (`02 §5.13`) → the server fetches the customer (G3) and
     updates `billing.entitlement`;
   - the app refetches `GET /me` → Pro;
   - the "Welcome to Pro" sheet (`08 §4.5`).
4. **If `/billing/refresh` fails** (`BILLING_PROVIDER_UNAVAILABLE`): show "Activating your
   subscription…". **The SDK's own entitlement can unlock the UI optimistically for up to
   10 minutes** while the server catches up through the webhook. **Server-enforced
   features** (chat quota, Pro tools) still follow the server. In practice the webhook
   arrives within seconds.
5. **Upgrading or downgrading** between monthly and yearly goes through the paywall's
   package choice. The store applies its own proration (Apple: an upgrade takes effect at
   once, a downgrade at the next renewal). It shows up as a `PRODUCT_CHANGE` event.

---

## 4. From webhooks to entitlements (`app/billing/webhooks.py`, `entitlements.py`)

### 4.1 Receiving

- **`POST /webhooks/revenuecat`:**
  - compare the `Authorization` header with the secret in constant time;
  - `INSERT INTO billing.provider_event (provider='revenuecat', event_id=event.id, event_type, event_at=event_timestamp_ms, app_user_id, payload) ON CONFLICT DO NOTHING`;
  - **answer `200` within 100 ms** (the inbox pattern, `01 §9.4`).
- **Ignored events:** `event.environment = 'SANDBOX'` in production, and `TEST` events.
  They're recorded with `processed_at` set and `last_error = 'ignored: sandbox/test'`.

### 4.2 Processing (a worker job running every 5 s over `ix_provider_event__pending`)

For each pending event, oldest first:
1. **Resolve the user:** `app_user_id`, or else `original_app_user_id` and the aliases,
   must be a known UUID. Otherwise mark the event `last_error = 'unknown_user'` and keep
   it 7 days; it may arrive before the user exists, which is very rare.
2. **Fetch the current state:** `GET https://api.revenuecat.com/v1/subscribers/{app_user_id}`
   with the secret key (G3), with a 3-second timeout and up to 5 attempts with backoff.
3. **Work out the entitlement** from `subscriber.entitlements.pro` and the
   `subscriber.subscriptions[product_id]` it points to:

| Condition | `tier` | `status` |
|---|---|---|
| No `pro` entitlement ever | free | `none` |
| `expires_date > now` and the current period is `trial` | pro | `trialing` |
| `expires_date > now` | pro | `active` |
| `expires_date ≤ now` and `grace_period_expires_date > now` | pro | `grace` |
| Expired, with an open billing issue and no grace (Apple retry / Google account hold) | free | `billing_retry` |
| Expired after a refund (the subscription's `refunded_at` is set, or the event is `CANCELLATION` with `cancel_reason = CUSTOMER_SUPPORT`) | free | `refunded` |
| Otherwise expired | free | `expired` |

   Other fields: `will_renew` = (`unsubscribe_detected_at` is null and
   `billing_issues_detected_at` is null); `expires_at` = the expiry, or the grace expiry
   during grace; `source` comes from `store`.
4. **Write, in one transaction:**
   - `UPDATE billing.entitlement ... WHERE user_id = $u AND (last_event_at IS NULL OR last_event_at <= $event_at)`,
     the ordering guard from `01 §15.4`. The fetched state is current anyway, so the
     guard only stops an *old* event from overwriting a newer one.
   - Upsert `billing.subscription` from the subscription object, using
     `provider_subscription_id` = the original transaction ID or purchase token.
   - Set `provider_event.processed_at`.
   - **Clear the in-process entitlement cache** for that user (`02 §14`), and write a
     PostHog event (`subscription_changed`, with tier and status only).
5. **Event-specific side effects** (after the transaction commits):

| Event | Side effect |
|---|---|
| `INITIAL_PURCHASE` with period `TRIAL` | Schedule the trial-ending reminder for day 5 (`10 §2`) |
| `INITIAL_PURCHASE` paid, or the first `RENEWAL` after a trial | Analytics `trial_converted` / `purchased` |
| `CANCELLATION` (user unsubscribed) | Nothing for the user. Access continues until expiry. Optional: a "we're sorry to see you go" survey link in-app (P2) |
| `BILLING_ISSUE` | An in-app banner: "There's a problem with your payment. Update it in the App Store / Google Play." |
| `EXPIRATION` | Pro features turn off. **The user's data is kept.** A personalised plan becomes read-only, and a starter plan is offered. Personalised check-ins stop. |
| `TRANSFER` | Recompute the entitlement for **both** `transferred_from` and `transferred_to` |
| `PRODUCT_CHANGE` | Update the subscription row |

### 4.3 When a Pro user goes back to free (what happens to their data)

- **The plan:** the active personalised plan stays active but read-only. It can still be
  followed, but there are no weekly adjustments or swaps. The user can switch to a starter
  plan.
- **Targets:** the last target stays in force. Adaptive updates stop.
- **Chat:** history stays. New messages follow the free quota and the free model.
- **Check-ins:** all photos stay, and comparison goes back to first vs latest. **Nothing is
  ever deleted because a subscription ended.**

---

## 5. Nightly reconciliation (`app/billing/reconcile.py`, 03:30 UTC)

**Who's checked:**
- every user with `tier = 'pro'`;
- every user with a RevenueCat event in the last 48 hours;
- every user whose `expires_at` falls within ±24 hours of now.

**What it does:**
- fetch each customer (rate-limited to 10 per second) and recompute as in §4.2 step 3;
- **any difference** is fixed and logged to `ops.audit_log`
  (`actor = 'system:reconcile'`) with the before and after values;
- **an alert fires** if differences exceed 0.5% of the users checked. That's a sign
  webhooks are failing.

---

## 6. Promotions and comps

- **Store offer codes** (Apple offer codes, Google promo codes) for campaigns. They're
  handled entirely by the stores and RevenueCat.
- **Manual Pro access** (influencers, support goodwill, testers): `scripts/grant_promo.py
  --user <uuid> --days N --reason "..."` calls RevenueCat's API to grant a **promotional
  entitlement**, so RevenueCat remains the single source, and writes `ops.audit_log`. The
  resulting webhook updates our entitlement with `source = 'promo'`.

---

## 7. Paddle web checkout (P2, FR-P6)

- **When:** once a web sign-up flow exists (`00 §17` Q8).
- **Step one (G11):** evaluate RevenueCat's web-purchase options and its Paddle
  integration, so that web purchases arrive through the **same** RevenueCat entitlement.
- **Only if that doesn't fit:**
  - Paddle Billing checkout with `custom_data.user_id`;
  - webhooks to `/webhooks/paddle`, verified with the `Paddle-Signature` header (an HMAC
    over the timestamp and body);
  - stored in the same inbox;
  - the entitlement becomes Pro if **any** source is active.
- **Paddle is the merchant of record:** it handles worldwide tax at 5% + $0.50 per sale
  (`00 §4` D4).

---

## 8. Quotas (`app/billing/quotas.py`)

### 8.1 The time zone used for quota days

```python
def apply_device_timezone(user: AppUser, tz_new: str, now: datetime) -> None:
    validate_iana(tz_new)
    user.timezone = tz_new                                    # display follows the device at once
    if user.quota_timezone != tz_new and (
        user.quota_tz_changed_at is None or now - user.quota_tz_changed_at >= timedelta(hours=24)
    ):
        user.quota_timezone = tz_new
        user.quota_tz_changed_at = now
```

- **At registration:** `quota_timezone = timezone` and `quota_tz_changed_at = now()`.
- **`period_start`** = the local date in `quota_timezone` for daily features, and the first
  day of that local month for monthly ones.
- **`resets_at`** (shown to users, `02 §3.1`) = the next local midnight in
  `quota_timezone`, converted to UTC.

### 8.2 Using a quota unit

```python
def consume(db, user, feature) -> Usage:      # raises QuotaExhausted (→ 429 QUOTA_EXHAUSTED)
    tier = request_entitlement(user).tier
    limit = plan_limits.get(tier, feature)    # billing.plan_limit, cached 60 s
    if limit is None: return Usage.unlimited() # features without a row are unlimited
    period = period_start(user, feature)
    row = db.execute(CONSUME_SQL, {...}).one_or_none()       # 01 §15.2
    if row is None: raise QuotaExhausted(feature, used=limit, limit=limit, bonus=..., resets_at=...)
    return Usage(row.used, limit, row.bonus, ...)
```

**Refunds** happen on every failure path (`03 §5.5`, `05 §15`). **Pro's fair-use limits**
return the same error with `details.reason = 'fair_use'`, and the app words it
differently (`02 §3`).

---

## 9. Rewarded ads (AdMob)

### 9.1 Set-up

- **Library:** `react-native-google-mobile-ads` (with its Expo config plugin). The AdMob
  app IDs per platform go in the app configuration.
- **One rewarded ad unit per platform:** `rewarded_bonus`.
  - **Server-side verification is turned on** in the AdMob console, with the callback URL
    `https://api.<domain>/v1/webhooks/admob-ssv`.
  - Reward item `bonus`, amount 1.
- **Ad controls in AdMob** (G9):
  - block the sensitive categories (weight loss, dating, gambling, alcohol, cosmetic
    procedures where available);
  - maximum ad content rating **PG**;
  - block competing fitness and diet apps if the list grows.
- **Consent:** Google's User Messaging Platform (`AdsConsent.gatherConsent()`) runs at
  first launch. It only shows a form where the law requires one (the EEA, the UK,
  Switzerland). **Ads are requested only when `canRequestAds` is true.**
- **Every request is non-personalised** (`requestNonPersonalizedAdsOnly: true`) in P1
  (G8).
- **Platform declarations:**
  - **iOS:** no ATT prompt; the SKAdNetwork identifiers from Google's list are added by
    the config plugin; the privacy manifest and App Privacy labels include AdMob's
    disclosed data types (`12 §6`).
  - **Android:** the `AD_ID` permission is declared, and the Play "Contains ads" and
    ad-ID declarations are completed.

### 9.2 Flow

1. **The limit sheet** (`08 §5`) shows "Watch a short ad for +1 message" (or "+1 AI
   scan") only when **all** of these hold:
   - `tier = free`;
   - `features.rewarded_ads` is on;
   - `bonus_remaining_today > 0` (from `GET /me/usage`);
   - consent allows ads;
   - an ad has finished loading. The sheet preloads one ad.
2. **Loading the ad:**
   `RewardedAd.createForAdRequest(unitId, { requestNonPersonalizedAdsOnly: true,
   serverSideVerificationOptions: { userId: user.id, customData: 'coach_message' | 'ai_food_scan' } })`.
3. **When the reward is earned,** the sheet shows "Adding your bonus…" and polls
   `GET /me/usage` every second for up to 10 seconds. **The bonus is granted only by the
   server-side callback** (§9.3). The client's "reward earned" event is never trusted.
4. **If no bonus arrives** within 10 seconds: "It's taking longer than usual. Your bonus
   will appear shortly." The callback often arrives later. **Exactly one bonus per
   verified callback.**

### 9.3 Server-side verification (`GET /webhooks/admob-ssv`, `app/billing/admob_ssv.py`)

1. **The message that's signed** is the query string up to (not including)
   `&signature=`. `signature` and `key_id` are the last two query parameters.
2. **The key:** fetch Google's verifier keys from
   `https://www.gstatic.com/admob/reward/verifier-keys.json` (cached for 24 hours,
   refetched on an unknown `key_id`). Verify the **ECDSA/SHA-256** signature (DER,
   base64url) with the public key for that `key_id`.
3. **Checks:**
   - `ad_unit` matches the configured unit;
   - `user_id` is a known UUID whose user is **free**. For a Pro user, nothing happens,
     and the callback is still answered `200`;
   - `custom_data` is `coach_message` or `ai_food_scan`;
   - `timestamp` within 1 hour.
4. **Grant the bonus** (one transaction, `01 §15.2`):
   - insert `billing.ad_reward` (`ON CONFLICT (network, ssv_transaction_id) DO NOTHING`;
     a replayed callback stops here);
   - consume one `rewarded_bonus` unit (limit 3, shared);
   - **if the cap is reached, roll back** (no bonus);
   - otherwise add `bonus + 1` to the chosen feature's counter.
5. **Always answer `200`** once the signature is valid. A bad signature → `400` and an
   alert counter (repeated failures can mean someone is probing the endpoint).

### 9.4 Revenue reporting

- **P1:** the AdMob console and its monthly figures, entered into `13`'s model by hand.
- **P2:** a daily import from the AdMob Reporting API into the metrics store (`13 §7`),
  for eCPM, rewarded views and revenue by country.

---

## 10. Where Pro is checked (a complete list, so none is forgotten)

| Feature | Check | Where |
|---|---|---|
| Unlimited chat (fair use) | `consume('coach_message')` with the Pro limit | `coach/service.py` |
| Sonnet for chat | tier → model routing | `coach/llm.py` |
| Pro coach tools (`propose_*`, `schedule_checkin`) | the tool handler returns `pro_required` | `coach/tools/handlers` |
| Personalised plans, swaps, weekly adjustments | `require_pro` (`403 PRO_REQUIRED`) | `/plans/*`, `engine/service.py` |
| Adaptive targets | the engine branch | `engine/core/adaptive.py` caller |
| More InBody readings and trends | `consume('inbody_extract')` with the Pro limit; trend endpoints | `body/inbody` |
| Comparing any two check-ins, overlay, timeline | `require_pro` unless the pair is (first, latest) | `/checkins/compare` |
| AI weekly review and check-ins | tier at batch-building time | `coach/reviews.py`, `10` |
| No ads | the client hides ad options; **the server also ignores callbacks for Pro users** | `08 §5`, §9.3 |

---

## 11. Code layout and configuration

```
backend/app/billing/
  revenuecat.py     # REST client (subscriber fetch, promotional grant, delete customer)
  webhooks.py       # inbox endpoints (revenuecat, admob-ssv, paddle P2)
  entitlements.py   # §4.2 state derivation + write + cache invalidation
  processor.py      # worker loop over pending provider_event rows
  reconcile.py      # §5
  quotas.py         # §8
  admob_ssv.py      # §9.3 verifier (key cache, ECDSA)
mobile/src/features/billing/ purchases.ts · usePaywall.ts · PaywallScreen.tsx
mobile/src/features/ads/ consent.ts · rewarded.ts · LimitSheet.tsx
backend/scripts/grant_promo.py
```

**Configuration:**
- secrets (only in the server environment): `REVENUECAT_API_KEY`,
  `REVENUECAT_WEBHOOK_SECRET`;
- `ADMOB_REWARDED_UNIT_IOS` and `ADMOB_REWARDED_UNIT_ANDROID`;
- `ENTITLEMENT_CACHE_S = 30`;
- `RECONCILE_RATE_PER_S = 10`.

---

## 12. Tests

1. **Webhook fixtures:** recorded RevenueCat payloads for every event type, replayed
   through the inbox and processor against a stubbed REST client. Each one must end in
   the expected state from §4.2. **Including** out-of-order and duplicate delivery, a
   transfer between two users, and a refund.
2. **State-derivation property tests:** for random subscriber states, the CHECK in
   `01 §9.2` always holds, and `grace` never coincides with `tier = free`.
3. **Reconciliation:** inject a drift (drop a webhook) → the nightly run fixes it and
   writes an audit entry.
4. **Server-side ad verification:**
   - unit tests with **our own test ECDSA key pair** (the verifier takes its key source as
     a parameter): valid, tampered, wrong key, replayed, Pro user, cap reached;
   - one real recorded callback from staging AdMob test ads, kept as a fixture.
5. **Quotas:** the concurrency test (20 parallel requests on a limit of 5, giving exactly
   5); the time-zone abuse test (switching zones back and forth for 48 hours gains at most
   one extra day); refunds on every failure path.
6. **Sandbox purchases:** Xcode StoreKit Testing (a `.storekit` configuration) for local
   flows, plus App Store sandbox testers and Play licence testers on preview builds:
   - buy and restore;
   - start a trial and let it expire (accelerated sandbox renewals);
   - a billing issue (StoreKit test billing failures).

---

## 13. Acceptance criteria

| FR | Accepted when |
|---|---|
| FR-P1 | Sandbox monthly, yearly and trial purchases and restores work on both platforms, and the user is Pro within 5 s on 95% of attempts |
| FR-P2 | Every fixture in §12.1 ends in the right state. Reconciliation repairs injected drift. The CHECK constraint never fails. |
| FR-P3 | Bonuses are granted only after a verified callback. Replays are rejected. The shared cap of 3 holds. Pro users never see ads. |
| FR-P4 | The UMP form appears for an EEA test location and not for the US. Every ad request is non-personalised (checked through the SDK's debug log). |
| FR-P5 | See `08 §17` |
| G9 | AdMob blocking controls configured, with a screenshot kept as evidence in `15` M8 |

---

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why fetch from RevenueCat on every webhook instead of just using the event?"**
A: Events can arrive late, twice or out of order. Each one tells us *something changed*, and
fetching the current state tells us *what is true now*. Deriving the entitlement from the
fetched state can't be corrupted by event ordering (G3).

**Q: "Why can't the app simply trust the SDK's `pro` flag?"**
A: Anything decided on the phone can be tampered with. The SDK's flag may unlock the UI
optimistically for a few minutes after a purchase, but every server-enforced feature
(quotas, the model used, Pro tools) checks the server's entitlement (`02` A3).

**Q: "Why non-personalised ads only?"**
A: They need no tracking prompt, simplify consent, and keep health context far away from
ad targeting. The revenue lost is small compared with the trust and compliance it buys.
P2 can test personalised ads behind proper consent if the numbers justify it (G8).

**Q: "Can someone fake a rewarded ad to get free messages?"**
A: No. The bonus is granted only by Google's signed server-to-server callback, verified
with Google's public keys. Each transaction ID counts once, and the daily cap of 3 is
enforced in the same transaction (§9.3).

## COMMON MISTAKES

- **Granting the ad bonus when the phone reports "reward earned"** (§9.2 step 3).
- **Deriving the entitlement from the last event alone** (G3).
- **Treating `billing_retry` or account hold as Pro** (G5).
- **Using our database IDs anywhere but RevenueCat's user ID,** or allowing anonymous
  purchases (G1).
- **Deleting a user's data when their subscription ends** (§4.3).
- **Hard-coding prices** (`08 §5`).
- **Counting quota days in the display time zone** instead of `quota_timezone` (§8.1).
- **Requesting personalised ads, or initialising ads, before UMP consent** (§9.1).
- **Forgetting `TRANSFER`:** two users' entitlements change (§4.2).
