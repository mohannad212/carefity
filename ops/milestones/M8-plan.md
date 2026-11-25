# M8 plan: billing, ads, notifications

**Specs:** `prd/09` (G1-G11, §3-§13), `prd/10` (N1-N10, §2-§12), `prd/08 §5` (upgrade surfaces),
`prd/02 §5.2, §5.8, §5.13, §14`, `prd/01 §9, §10.3-§10.4b, §15.2, §15.4`. **Definition of done
(`prd/15` M8):** `09 §13`, `10 §12`, E2E-4 and E2E-5 (`prd/14`).

## Starting point

- **The schema is there** (M1, `alembic/baseline/80_billing.sql`, `90_ops.sql`):
  `billing.plan_limit`, `entitlement` (with the pro-iff-paid CHECK), `subscription`,
  `provider_event` (the webhook inbox), `usage_counter`, `ad_reward`; `ops.notification`,
  `notification_preference`, `prompt_impression`. Q6, Q7, Q26-Q29 and Q34 are in
  `app/db/queries/{billing,ops}.py` with their tests.
- **Quotas already work** where they're spent: `coach_message` and `onboarding_message`
  (`coach/service.py`, `coach/onboarding.py`), `inbody_extract` (`body/inbody/service.py`),
  `ai_food_scan` (recognition), with refunds on failure. The 24-hour quota time-zone rule
  (G10) is in `PATCH /v1/me` (`identity/account.py`), and `GET /v1/me` returns `usage[]`.
- **Pro is checked** in `deps.current_user` (30 s cache) and at each gate in `09 §10`
  (`403 PRO_REQUIRED`), but **nothing ever makes a user Pro**: no webhook, no refresh, no
  reconciliation. Only the coach evals set the row by hand.
- **Notifications are written but never sent.** The coach's check-in batch (M6 S7) and
  `schedule_checkin` insert `ops.notification` rows; no planner, sender or receipt checker
  exists, and `content/notifications/templates_v1.yaml` has only `coach_checkin`.
- **Emails are queued but never sent.** Sign-up and password reset queue `send_verify_email` /
  `send_password_reset` jobs (M2); no handler is registered, so they wait (`app/jobs.py`).
- **The phone** has `expo-notifications` (the rest timer) and `PUT /v1/me/devices/{id}` takes a
  `push_token`, but nothing asks for push permission or registers a token.

## The dependencies that shape the plan

- **Store accounts (O3 Apple, O4 Google) aren't open yet**, and the bundle IDs wait for the
  name and domain (O12). So no product exists in any store, RevenueCat can't be connected to
  one, and no sandbox purchase is possible. **Everything on the server is built and tested
  against recorded and hand-built RevenueCat payloads** behind a client interface with a stub
  (as M6 did for Anthropic and M7 for the body models). FR-P1 (real sandbox purchases) is a
  handoff.
- **`react-native-purchases` and `react-native-google-mobile-ads` are native modules**: they
  need a development build, which the owner's phone already runs (memory: "Phone runs a dev
  build"). Both get an import guard so Expo Go and Jest keep working.
- **AdMob needs its own account** (O6) for the app IDs and the rewarded unit. The server-side
  verifier is built and tested now with our own ECDSA key pair (`09 §12.4`); the recorded real
  callback is a handoff.
- **Push needs an EAS project** for Expo push tokens on a real device, and APNs/FCM keys for
  production; the Expo Push Service itself needs no account for development. The sender is
  tested against a stub Expo client.
- **Resend needs the domain** (O12) and its DNS records. The email handlers are built with a
  console sender for development and the Resend client behind the same interface.

## Steps (each a PR, reviewed by the owner before the next)

| # | Step | Tests (`09 §12`, `10 §11`, `14`) |
|---|---|---|
| **S1** | **Entitlements from RevenueCat (FR-P2, server).** `app/billing/{revenuecat,entitlements,webhooks,processor}.py`: the REST client (3 s timeout, 5 attempts with backoff) behind an interface with a stub; `POST /v1/webhooks/revenuecat` (constant-time secret, the inbox, `200` at once, sandbox/test events recorded as ignored in production); the processor in the worker loop every 5 s (resolve the user, fetch the subscriber with no transaction open, derive the `09 §4.2` state, write with the ordering guard, upsert `billing.subscription`, mark processed); `TRANSFER` recomputing both users; the trial-ending and billing-issue notifications scheduled; `POST /v1/billing/refresh` (10 an hour, `503 BILLING_PROVIDER_UNAVAILABLE`); the `expires_at` backstop in `current_user` | Every event type's fixture ends in the `09 §4.2` state; duplicate and out-of-order delivery; a transfer; a refund; an unknown user kept, then given up; a bad secret is `401`; the CHECK never fails (a property test over random subscriber states); refresh makes the user Pro in one call and clears the cache |
| S2 | **Reconciliation and promotions (G4, `09 §5-§6`).** `app/billing/reconcile.py` (the three cohorts, 10 per second, every difference fixed and written to `ops.audit_log`, the 0.5 % alert), the nightly cron; `scripts/grant_promo.py` (RevenueCat promotional entitlement, audit row); deleting the RevenueCat customer in `notify_third_parties` | Injected drift (a dropped webhook) is repaired with an audit entry; the alert threshold; the rate limit; promo grant through the stub ends `source = 'promo'` |
| S3 | **Upgrade surfaces on the server (`02 §5.8`, `00 §6`).** `GET /v1/me/usage`, `GET /v1/me/upgrade-eligibility` (every cap in `00 §6` over Q28), `POST` / `PATCH /v1/me/prompt-impressions` | Each eligibility reason; the daily cap and launch cool-down; Pro is never eligible |
| S4 | **Rewarded-ad verification (FR-P3, `09 §9.3`).** `app/billing/admob_ssv.py` (Google's key file cached 24 h, refetched on an unknown `key_id`, ECDSA/SHA-256 over the query string), `GET /v1/webhooks/admob-ssv` (unit, user, custom data, timestamp; the bonus through `grant_ad_bonus` with the `ad_reward` row; replays and the cap of 3) | With our own key pair: valid, tampered, wrong key, replayed, Pro user, cap reached, stale timestamp, unknown unit; a bad signature is `400` and counted |
| S5 | **The notification engine (FR-M2, `10 §4-§5`).** `app/notifications/{catalogue,rules,planner,sender,receipts}.py`; the templates for every key in `10 §2`; the planner every 15 minutes (consents, tier, safety pause, quiet hours, priority, caps, dedupe), the sender every minute (the per-user lock, suppression and caps re-checked, Expo batches of 100 behind a client interface), receipts every 15 minutes (`DeviceNotRegistered` clears the token); `GET` / `PUT /v1/me/notification-settings`, `POST /v1/me/notifications/{id}/opened`; the engagement back-off (`10 §5.2`) | The `10 §11` cap properties over 10,000 simulated days; daylight saving in New York and London; a meal at 19:59 cancels the 20:00 reminder; two senders, one send; receipts; every template with and without its variables; no body numbers (N5) |
| S6 | **Email (N2, `10 §7`).** `app/notifications/email.py` (Resend client and a console sender for development), templates for verify, reset, export ready, account deleted, new device; the `send_verify_email` and `send_password_reset` handlers that have waited since M2 | Each handler creates its one-time token only when sending; no health data in any body; the console sender in development, production refuses it |
| S7 | **Push on the phone (FR-M1, `10 §6`, §8).** Token registration through `PUT /v1/me/devices/{id}`, the permission pre-prompt after the plan reveal with per-category consent toggles, the notification settings screen (quiet hours, reminder times, categories, "show details"), opening a notification (deep link, `opened`), the Android channels | Jest: the pre-prompt records consents only for the toggles chosen; a denied permission's one reminder; deep links; settings round-trip |
| S8 | **Billing and ads on the phone (`09 §3`, §9.1-§9.2, `08 §5`).** `react-native-purchases` (log in with our user id, the paywall, trial eligibility, refresh after purchase, the 10-minute optimistic unlock, restore), the limit sheet with "watch an ad", `react-native-google-mobile-ads` with UMP consent and non-personalised requests; import guards for Expo Go | Jest with both SDKs mocked: a free user's limit sheet, ad offered only when all five conditions hold, the bonus only after the server says so, an ineligible user sees "Subscribe"; the paywall asks eligibility first |
| S9 | **Close-out.** `M8-GATES.md`, `M8-report.md`, the handoffs | The definition of done above, as far as the owner's accounts allow |

## Decisions

1. **Order (owner, 2026-11-25): the plan, then everything that doesn't need a store account.**
   S1-S7 need no store account; S8 can be written and tested with mocks but only proven with
   O3/O4 and AdMob.
2. **`/billing/refresh` writes the entitlement from the API** (`02 §5.13`). The baseline only let
   the worker change it, so S1 adds a migration granting `app_api` column-level `UPDATE` on
   `billing.entitlement`'s state columns. Row-level security already limits that to the
   caller's own row. The refresh doesn't write `billing.subscription`: a `TRANSFER` moves a
   store subscription between users, which the API can't see under row-level security, so the
   worker upserts it when the webhook arrives. The API still can't touch the webhook inbox
   beyond inserting.
3. **The processor fetches with no transaction open** (`01 §15.3`): it reads the pending events,
   calls RevenueCat, then locks the one event (`SKIP LOCKED`, still unprocessed) and writes. Two
   workers may both fetch; the fetched state is authoritative and the write is guarded, so the
   result is the same.
4. **An event that keeps failing stops being retried after 20 attempts** (`last_error` kept,
   `processed_at` set); the nightly reconciliation (S2) repairs the user. An unknown user is kept
   7 days, then given up the same way.

## Handoffs (need the owner; never faked)

- **O3, O4:** the store products, the RevenueCat project and its keys, sandbox testers; FR-P1.
- **O6:** AdMob (app IDs, the rewarded unit with SSV, the G9 blocking controls and their
  screenshot), an EAS project and the APNs/FCM keys for push, Resend.
- **O12:** the domain, for the webhook URLs, universal links and Resend's DNS records.
- **Staging:** FR-M3's ±5-minute delivery run, and one real AdMob test callback as a fixture.
