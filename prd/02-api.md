# 02 — API Contract

**Product:** Carefity · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00-overview.md` (decisions D#, defects F#, requirements FR-#)
and `01-database.md` (tables, queries Q#, patterns in §15).

This file is the **contract** between the mobile app and the backend. Every endpoint, header,
status code and error code listed here is a requirement. The FastAPI implementation produces
an OpenAPI document that must match this file (§10), and the app's TypeScript types are
generated from that document. Nobody copies them by hand any more (F23).

---

## WHY THIS FILE EXISTS

The app and the server are built and released separately. The app sits on users' phones
for months, so the server has to keep serving every app version still in use. A contract
written down before coding makes the hard questions explicit and answered once:

- What happens when a request is retried?
- What does the app do on each error?
- What does a free user see when they hit a limit?
- How does an offline meal get to the server without becoming two meals?

## WHAT PROBLEM IT SOLVES

The GP2 API (`03-api-specification.md`) was designed for a demo: integer IDs, a 60-minute
token with no refresh, no idempotency, no pagination cursor, no quotas, no entitlements,
no streaming, and no versioning. Its error handling taught the app that **any 401 means
"log out"**, which is why users were thrown out every hour (F2). This contract keeps what
GP2 got right: the error envelope, snake_case JSON, and the server computing every derived
value. It replaces the rest.

---

## 1. Principles (decided — do not re-litigate)

| # | Principle | Consequence |
|---|---|---|
| A1 | **The client is thin** (kept from GP2 `01-architecture.md` §1). | The server computes every calorie, total, target, quota and entitlement. The app sends what the user did and displays what the server returns. |
| A2 | **Every write can be retried safely.** | Entities get their IDs from the phone (UUIDv7, `01 §2.2`), and every mutating request carries an `Idempotency-Key` (§7). |
| A3 | **Limits and entitlements are decided only on the server.** | The app reads them from `GET /me` and from error details, and never decides on its own whether something is allowed. |
| A4 | **Long work never blocks a request.** | AI plan generation, InBody extraction and exports return `202 Accepted` with a job to poll (§5.14). Only chat streams. |
| A5 | **Errors are machine-readable.** | One envelope with a stable `code`. The app switches on `code`, never on the message text or the HTTP status alone (§3). |
| A6 | **No breaking changes inside `/v1`.** | Changes are additive only. The OpenAPI diff check in CI blocks anything else (§9, §10). |
| A7 | **No health data in URLs, logs or analytics.** | Health data goes only in request and response bodies, and logs never record those bodies for sensitive routes (§12). |

---

## 2. Conventions

### 2.1 Basics

- **Base URL:** `https://api.<domain>/v1` (the domain comes once the name is chosen,
  `00 §17` Q1). HTTPS only; plain HTTP isn't answered.
- **JSON:** UTF-8, **snake_case** field names (kept from GP2, so existing screens read
  naturally), `Content-Type: application/json`. Uploads use `multipart/form-data`.
  Streams use `text/event-stream`.
- **IDs:** UUIDv7 in lowercase hex with dashes. IDs the phone creates are checked
  as described in `01 §2.2`, and a bad one returns `422 INVALID_CLIENT_ID`.
- **Instants:** RFC 3339 **with an offset**, e.g. `2026-11-02T12:31:00-06:00`. The server
  always *returns* UTC (`Z`).
- **Calendar days:** `YYYY-MM-DD` (`local_date`), always the user's local day.
- **Time zones:** IANA names (`America/Chicago`). Every request that creates something
  dated sends the zone it happened in (`01 §2.4`).
- **Units:** **metric only on the wire** (grams, kilograms, centimetres, kcal, millilitres,
  seconds). The app converts for display based on `user.unit_system`.
- **Numbers:** JSON numbers. Nutrition values are rounded by the server to 1 decimal place,
  and kcal to whole numbers in summaries (as in GP2 §1). The app never rounds again.
- **Enumerations:** lowercase strings. **The app must accept enum values it doesn't
  recognise** and show a neutral fallback. That's what lets the server add values
  without breaking older apps (§9).
- **Absent vs null:** a field is always present in a response. `null` means "no value".
  In `PATCH` requests, an omitted field means "don't change it" and `null` means "clear it".

### 2.2 Request headers

| Header | Required | Purpose |
|---|---|---|
| `Authorization: Bearer <access_token>` | All endpoints except the public ones (§12.1) | Authentication (§4) |
| `Idempotency-Key: <uuid>` | **Every** `POST`, `PUT`, `PATCH`, `DELETE`, except `/auth/*` and `/webhooks/*` | Safe retries (§7) |
| `X-App-Version: 1.4.2` | All requests from the app | The minimum-version check (§9.2) and analytics |
| `X-Platform: ios` \| `android` | All requests from the app | |
| `X-Device-Id: <uuid>` | All authenticated requests | Matches `identity.device.id` |
| `X-Request-Id: <uuid>` | Optional | The server uses it if it's valid, otherwise creates one. Echoed back and written to every log line. |
| `Accept-Language: en-US` | Optional | Language for user-facing `message` text (English only at launch, D1) |
| `X-Reauth-Token: <token>` | Sensitive actions only (§4.7) | Proof that the user authenticated recently |

### 2.3 Response headers

| Header | When |
|---|---|
| `X-Request-Id` | Always |
| `Retry-After: <seconds>` | On `429`, `503`, and `409 IDEMPOTENCY_IN_PROGRESS` |
| `RateLimit-Limit`, `RateLimit-Remaining`, `RateLimit-Reset` | On endpoints with a rate limit (§8) |
| `ETag` | On cacheable catalogue responses (§14) |
| `Cache-Control: no-store` | On every response containing user data |
| `Deprecation`, `Sunset` | On endpoints scheduled for removal (§9) |
| `Strict-Transport-Security: max-age=31536000; includeSubDomains` | Always |

---

## 3. Errors

### 3.1 Envelope (kept from GP2 §9, plus `request_id`)

```json
{
  "error": {
    "code": "QUOTA_EXHAUSTED",
    "message": "You've used your 5 coach messages for today.",
    "details": { "feature": "coach_message", "used": 5, "limit": 5, "bonus": 0,
                 "bonus_remaining_today": 3, "resets_at": "2026-11-03T06:00:00Z",
                 "options": ["rewarded_ad", "upgrade"] },
    "request_id": "0193f2a1-6c1e-7a51-9d3e-8b2c4f1a0e77"
  }
}
```

- **`code`** is stable forever, so the app can switch on it.
- **`message`** is written for a human and may change. It's safe to show to the user.
- **`details`** holds data the app can act on. Its shape is fixed for each code (below).
- **`request_id`** is shown on the generic error screen ("quote this to support").

### 3.2 Code catalogue

| Code | HTTP | Meaning / `details` | What the app does |
|---|---|---|---|
| `VALIDATION_ERROR` | 422 | `details.fields: [{field, issue}]` | Highlight the fields |
| `MALFORMED_REQUEST` | 400 | Body isn't valid JSON or multipart | Bug: report to Sentry |
| `UNAUTHORIZED` | 401 | Missing or invalid token | Refresh once (§4.8), otherwise go to Login |
| `TOKEN_EXPIRED` | 401 | The access token expired | **Refresh and retry, don't log out** (fixes F2) |
| `FORBIDDEN` | 403 | Not allowed for this user | Generic error |
| `NOT_FOUND` | 404 | Doesn't exist **or belongs to someone else** (never 403, so nothing leaks) | Remove it locally |
| `VERSION_CONFLICT` | 409 | `details.current`: the server's copy | Merge, or show "updated on another device" (`08`) |
| `PAYLOAD_TOO_LARGE` | 413 | `details.max_bytes` | Re-compress, then retry |
| `UNSUPPORTED_MEDIA_TYPE` | 415 | | Bug: report |
| `UPGRADE_REQUIRED` | 426 | `details.store_url`, `details.min_version` | Blocking "Update the app" screen |
| `RATE_LIMITED` | 429 | Abuse limit (§8). `Retry-After` is set. | Back off silently |
| `INTERNAL_ERROR` | 500 | | Generic error with `request_id` |
| `SERVICE_UNAVAILABLE` | 503 | Maintenance or a dependency is down. `Retry-After` is set. | Retry later; show it only if it lasts |
| **Auth** | | | |
| `INVALID_CREDENTIALS` | 401 | Wrong email or password (the message never says which) | |
| `TOO_MANY_ATTEMPTS` | 429 | Login is throttled. `Retry-After` is set. | "Try again in N minutes" |
| `EMAIL_TAKEN` | 409 | Registering an existing email | Offer "Log in instead" |
| `WEAK_PASSWORD` | 422 | `details.rules_failed` | |
| `AGE_RESTRICTED` | 403 | Under 18 (D3). **Nothing is stored.** | Final screen, no retry |
| `REFRESH_TOKEN_INVALID` | 401 | Refresh token expired or revoked | Go to Login |
| `REFRESH_TOKEN_REUSED` | 401 | Reuse detected. The whole session family is revoked. | Go to Login with a "signed out for security" notice |
| `OAUTH_TOKEN_INVALID` | 401 | The Apple or Google ID token failed verification | Retry sign-in |
| `ACCOUNT_LINK_REQUIRED` | 409 | A password account with this email already exists (§4.6) | "Log in with your password to link Apple/Google" |
| `REAUTH_REQUIRED` | 403 | A sensitive action without a fresh `X-Reauth-Token` | Show the re-authentication prompt |
| `ACCOUNT_DELETION_PENDING` | 410 | The account is being deleted | Go to the sign-up screen |
| **Idempotency and IDs** | | | |
| `IDEMPOTENCY_KEY_REQUIRED` | 400 | The header is missing on a mutating request | Bug: the client always adds it |
| `IDEMPOTENCY_KEY_REUSED` | 422 | Same key, different request | Bug: report |
| `IDEMPOTENCY_IN_PROGRESS` | 409 | The first attempt is still running. `Retry-After` is set. | Wait and retry with the same key |
| `INVALID_CLIENT_ID` | 422 | Not a UUIDv7, or its time is outside the allowed window (`01 §2.2`) | Bug or clock: generate a new ID |
| **Plans, consent, limits** | | | |
| `PRO_REQUIRED` | 403 | `details.feature`, `details.upgrade_prompt_key` | Upgrade sheet (subject to caps, `00 §6`) |
| `QUOTA_EXHAUSTED` | 429 | Shape shown in §3.1. `details.reason`: `daily_limit` \| `fair_use` | Free: limit sheet (ad / Pro / reset time). Pro fair use: "Let's continue tomorrow". |
| `CONSENT_REQUIRED` | 403 | `details.purpose`, `details.document_version` | Consent screen for that purpose |
| `CONFIRMATION_REQUIRED` | 409 | `details.confirm_field`: a destructive side effect needs explicit confirmation | Confirmation dialog, then resend with the field set |
| **Recognition and nutrition** | | | |
| `IMAGE_TOO_LARGE` | 413 | `details.max_mb` | |
| `IMAGE_BAD_FORMAT` | 415 | Not JPEG or PNG (the app converts HEIC to JPEG before uploading) | |
| `IMAGE_TOO_SMALL` | 422 | `details.min_width`, `details.min_height` (640×480, from GP2's FR03) | |
| `IMAGE_TOO_BLURRY` / `IMAGE_POOR_LIGHTING` | 422 | Quality check (kept from GP2) | Guidance on how to retake |
| `NO_FOOD_DETECTED` | 422 | Open-set food gate (kept from GP2) | "We couldn't see food" plus a manual search |
| `INFERENCE_UNAVAILABLE` | 503 | The model worker is down | Offer manual search or barcode |
| `FOOD_NOT_FOUND` | 404 | Unknown `food_id` | |
| `NUTRITION_SOURCE_UNAVAILABLE` | 503 | Barcode or USDA lookup failed and nothing is cached | "Try search instead" |
| **Coach** | | | |
| `COACH_BUSY` | 409 | Another message from this user is still being answered | Wait for the current reply |
| `COACH_UNAVAILABLE` | 503 | The language model is unreachable. The quota is refunded (`01 §15.2`). | "Your coach is temporarily unavailable" |
| `COACHING_PAUSED` | 403 | Paused by a safety event (FR-C5). `details.resources_url`; `details.action_required: "confirm_age"` when the pause is a suspected minor's | The safety screen, never a paywall; with `confirm_age`, the birth-date check |
| `ONBOARDING_COMPLETE` | 409 | `/onboarding/messages` or `/onboarding/complete` after onboarding has finished (M6 S6) | Go to the Coach tab |
| `MESSAGE_TOO_LONG` | 422 | `details.max_chars` (4,000) | |
| **Plans and body** | | | |
| `PROFILE_REQUIRED` | 409 | The plan engine needs more about the user first. `details.missing[]`: `profile` \| `height_cm` \| `weight` (M5 S5) | Open the profile form or the weigh-in |
| `PLAN_NOT_ACTIVATABLE` | 409 | Not a draft, and not superseded within the last 7 days | |
| `UNDO_NOT_AVAILABLE` | 409 | A weekly review's changes can't be undone: `details.reason` `nothing_to_undo` (none, or already undone) \| `expired` (after 7 days) (M5 S8) | Hide the undo |
| `PLAN_VALIDATION_FAILED` | 422 | The rules engine rejected a change. `details.violations[]` | Show what can't be done and why |
| `PHOTO_REJECTED` | 422 | `details.reason`: `nudity` \| `no_person` \| `multiple_people`. **Nothing is stored.** Other failed checks don't reject: they come back as the photo's `warnings` (§5.12) | "Choose another" with the reason's hint |
| `CHECKIN_INCOMPLETE` | 409 | `details.missing_views` | Ask for the missing photos |
| `CHECKIN_NOT_CAPTURING` | 409 | The check-in is complete (or rejected); photos can't be added | Start a new check-in |
| `INBODY_ALREADY_CONFIRMED` | 409 | `PATCH /inbody/{id}` on a confirmed reading (M7 S2) | Offer to delete and upload again |
| `INBODY_UNREADABLE` | (job) | A failed `inbody_extract` job's `error.code`: not an InBody sheet, no readable weight, or the model declined. The unit is refunded and the file deleted (M7 S2) | Offer a sharper photo or the manual form |
| **Billing** | | | |
| `BILLING_PROVIDER_UNAVAILABLE` | 503 | RevenueCat is unreachable on `/billing/refresh` | The entitlement will update via webhook; show the pending state |

---

## 4. Authentication and sessions

### 4.1 Tokens

| Token | Format | Lifetime | Stored where |
|---|---|---|---|
| **Access token** | JWT signed with HS256 via **PyJWT** (replaces `python-jose`, F22). The header carries `kid`, so keys can be rotated. Claims: `sub` (user id), `sid` (refresh family id), `iat`, `exp`, `ver: 1`. **No email and no health data in the token.** | **15 minutes** | Phone memory only |
| **Refresh token** | 32 random bytes, base64url. Opaque: it carries no meaning on its own. | **30 days**, rotated on every use. A family dies **180 days** after the original login, at which point the user logs in again. | Phone: `expo-secure-store`. Server: only its SHA-256 (`01 §3.5`). |
| **Reauth token** | 32 random bytes | 10 minutes, single use | Phone memory. Server: hash in `identity.one_time_token`. |

**Key rotation:** two signing keys are active (`JWT_KEYS` env var holds `{kid: secret}`).
New tokens are signed with the newest key, and both keys verify. The old key is removed 15
minutes after the newest key became the signer.

### 4.2 Passwords

- Hashed with **Argon2id** via `argon2-cffi` (replaces `passlib` and its bcrypt pin, F21).
  Parameters start at the OWASP minimum (memory 19 MiB, time 2, parallelism 1), then are
  tuned so one hash takes **50–150 ms** on the production CPU.
- On every successful login, `check_needs_rehash()` re-hashes the password if the
  parameters have changed since it was stored.
- **Rules:** 10–128 characters, and not on a list of the 100,000 most common passwords
  (bundled locally, no network call). No "must contain a symbol" rules.
- **Equal timing:** when the email doesn't exist, the server still runs a dummy Argon2
  verification, so response time doesn't reveal which emails have accounts.

### 4.3 Brute-force protection (fixes F1)

1. **Per-IP and per-email buckets** in `ops.rate_limit` (`01 §10.9`). The email bucket is
   keyed by `sha256(lowercase email)` and exists **whether or not the account exists**.
   - login: 20 per 10 minutes per IP, and 5 per 15 minutes per email;
   - signup: 5 per hour per IP.
2. **Per-account lockout that expires:**
   - 5 consecutive failures set `locked_until = now() + 1 min`;
   - each further failure doubles the lock (2, 4, 8, … minutes), capped at **60 minutes**;
   - a success, or using a password-reset token, resets `failed_login_count` and
     `locked_until`.
3. **Every throttled or locked login returns the same response:** `429 TOO_MANY_ATTEMPTS`
   with `Retry-After`. A failed login always returns `401 INVALID_CREDENTIALS`. An
   attacker can't tell a locked real account from a non-existent one, because the email
   bucket trips after the same 5 attempts for both.
4. **Accepted leak:** `POST /auth/register` returns `EMAIL_TAKEN`, which reveals that an
   account exists. Nearly every consumer app accepts this to keep signup simple, and the
   per-IP signup limit restricts how fast anyone can check emails this way.

### 4.4 Endpoints: email and password

**`POST /auth/register`** (public)
```json
// request
{ "email": "sam@example.com", "password": "correct horse battery", "display_name": "Sam",
  "birth_date": "1996-04-02", "timezone": "America/Chicago", "locale": "en-US",
  "consents": { "terms": "terms-2026-11", "privacy": "privacy-2026-11", "health_data": "health-2026-11" },
  "device": { "id": "0193…", "platform": "ios", "app_version": "1.0.0", "model": "iPhone15,2",
              "has_lidar": true, "has_arcore_depth": false } }
// 201
{ "access_token": "…", "access_expires_at": "…", "refresh_token": "…", "user": { …see GET /me… } }
```
- **Age gate:** if `birth_date` means the user is under 18 on the server's current date
  **in the user's time zone**, the response is `403 AGE_RESTRICTED` and **nothing is
  stored**, not even the email.
- **`unit_system`** is derived from `locale` (US region → `imperial`, `00 §17` Q7).
- **All three consents are required to create the account.** A missing one returns
  `422`. Each is written as an `identity.consent_event` row.
- **What gets created in the same transaction:** the user, the device, the consent
  events, an `entitlement` row (`free/none`), an `ops.notification_preference` row, and
  a first refresh-token family. A `verify_email` token is queued and the verification
  email is sent by a job.
- **Retries:** this endpoint has **no idempotency key**, because the user isn't
  authenticated yet. A retry after a network timeout gets `409 EMAIL_TAKEN`, and the app
  then tries `POST /auth/login` with the same credentials automatically.

**`POST /auth/login`** (public): `{email, password, device}` → `200` (same body as register),
or `401 INVALID_CREDENTIALS` / `429 TOO_MANY_ATTEMPTS`.

**`POST /auth/refresh`** (public):
- Request `{refresh_token, device_id}`. Response `200 {access_token, access_expires_at,
  refresh_token}`. **The old refresh token stops working immediately** (`01 §3.5`).
- Errors: `401 REFRESH_TOKEN_INVALID` or `401 REFRESH_TOKEN_REUSED`.

**`POST /auth/logout`** (auth): revokes the current family. `204`.
**`POST /auth/logout-all`** (auth + reauth): revokes every family. `204`.

**`POST /auth/password/forgot`** (public): `{email}` → **always `202`**. If the account
exists and isn't over the rate limit, a reset email with a 30-minute token is sent. The
response is identical either way.

**`POST /auth/password/reset`** (public):
- Request `{token, new_password}` → `204`.
- The token is used once. All refresh families are revoked, and the lockout is cleared.

**`POST /auth/email/verify`** (public): `{token}` → `204`. The token is valid for 24 hours.
**`POST /auth/email/resend`** (auth): `202`, rate-limited to 3 per hour.

An unverified email **doesn't block using the app.** It blocks only the data export (it's
sent to that address) and changing the email.

### 4.5 Apple and Google sign-in: `POST /auth/oauth/{provider}` (public)

```json
// request
{ "id_token": "<JWT from the native SDK>", "nonce": "<raw nonce the app generated>",
  "authorization_code": "<Apple only>", "display_name": "Sam",
  "birth_date": "1996-04-02",          // required when this creates a new account
  "timezone": "America/Chicago", "locale": "en-US", "consents": { … }, "device": { … } }
```

**What the server checks:**
- the signature against the provider's published JWKS (cached for 1 hour, refetched on an
  unknown `kid`);
- `iss`: `https://appleid.apple.com` or `https://accounts.google.com`;
- `aud`: our bundle or client ID;
- `exp`;
- **`nonce`**: the SHA-256 of the raw nonce has to match the token's claim, which blocks
  replaying a token captured elsewhere.

**What it returns:**
- **Existing link** (`provider` + `sub` already in `identity.auth_identity`): `200` with
  tokens.
- **New user**, no account with that email: create the account (the same age gate and
  consents as register) → `201`. If `birth_date` or the consents are missing, return
  `422 VALIDATION_ERROR` with `details.fields` listing them. The app then shows the short
  "finish signing up" form and resends.

### 4.6 Linking accounts and Apple's revocation rule

- **Automatic linking is allowed only when both sides have a verified email:** the
  provider says the email is verified, *and* the existing account's email is verified
  too. In every other case the response is `409 ACCOUNT_LINK_REQUIRED`: the user logs in
  with their password and links the provider from Settings
  (`POST /me/auth-identities/{provider}`, which needs reauth). This prevents taking over
  an account through an unverified provider email.
- **Apple only gives the user's name on the first sign-in.** The app sends it then as
  `display_name`; later sign-ins don't include it.
- **Apple requires the app to revoke the user's tokens when they delete their account.**
  At first sign-in the server exchanges `authorization_code` for an Apple refresh token,
  encrypts it with AES-256-GCM using `APPLE_TOKEN_KEY`, and stores it in
  `auth_identity.provider_refresh_token_enc`. The deletion job calls Apple's revoke
  endpoint before the cascade (`01 §11.1`).

### 4.7 Re-authentication for sensitive actions

**`POST /auth/reauth`** (auth):
- Request `{password}` **or** `{provider, id_token, nonce}`.
- Response `200 {reauth_token, expires_at}`, valid for 10 minutes and usable once.

**Actions that require `X-Reauth-Token`:** `DELETE /me`, `POST /me/export`, changing email
or password, `POST /auth/logout-all`, linking or unlinking a provider. Without it they
return `403 REAUTH_REQUIRED`.

### 4.8 How every authenticated request is processed (server middleware order)

1. Request ID → structured log context.
2. **App version check** (§9.2) → `426` if the app is too old.
3. **JWT verification** (signature, `exp`, `kid`) → `401 TOKEN_EXPIRED` or `401
   UNAUTHORIZED`.
4. **Load the user's status and entitlement** in a single query on primary keys,
   cached in the process for 30 seconds per user:
   - a pending deletion → `410 ACCOUNT_DELETION_PENDING`;
   - the entitlement is attached to the request context.
5. Open the database transaction and run `set_config('app.user_id', <sub>, true)`
   (`01 §16.2`).
6. Idempotency check for mutating methods (§7).
7. The handler.

**On the phone:**
- **One refresh at a time:** when any request gets `TOKEN_EXPIRED`, the app starts one
  refresh. Every other request that failed waits for it, then retries once with the new
  token.
- **Logging out:** only on `REFRESH_TOKEN_INVALID`, `REFRESH_TOKEN_REUSED`, or
  `UNAUTHORIZED` after a successful refresh. This replaces GP2's "any 401 logs out"
  (`HANDOFF.md` §5).

---

## 5. Endpoint catalogue

**Legend:**
- **Auth:** `P` = public, `A` = access token, `R` = access + reauth token.
- **Idem:** `K` = `Idempotency-Key` required.
- **Quota:** the `billing.plan_limit` feature it uses (`01 §9.1`).
- **Phase:** see `00 §7`.

### 5.0 Overview

| Method | Path | Auth | Idem | Quota | Phase |
|---|---|---|---|---|---|
| GET | `/health` · `/ready` | P | | | P0 |
| GET | `/meta/config` | P | | | P0 |
| GET | `/meta/food-labels` | A | | | P0 |
| POST | `/auth/register` · `/auth/login` · `/auth/refresh` | P | | | P0 |
| POST | `/auth/oauth/{apple\|google}` | P | | | P0 |
| POST | `/auth/logout` | A | | | P0 |
| POST | `/auth/logout-all` | R | | | P0 |
| POST | `/auth/password/forgot` · `/auth/password/reset` · `/auth/email/verify` | P | | | P0 |
| POST | `/auth/email/resend` · `/auth/reauth` | A | | | P0 |
| GET | `/me` | A | | | P0 |
| PATCH | `/me` | A | K | | P0 |
| DELETE | `/me` | R | K | | P0 |
| POST | `/me/export` | R | K | | P1 |
| GET | `/me/usage` | A | | | P1 |
| GET | `/me/consents` | A | | | P0 |
| PUT | `/me/consents/{purpose}` | A | K | | P0 |
| PUT | `/me/devices/{id}` | A | K | | P0 |
| DELETE | `/me/devices/{id}` | A | K | | P0 |
| POST · DELETE | `/me/auth-identities/{provider}` | R | K | | P1 |
| GET · PUT | `/me/profile` | A | ·/K | | P1 |
| POST | `/me/screenings` | A | K | | P1 |
| GET | `/me/injuries` | A | | | P1 |
| PUT · DELETE | `/me/injuries/{id}` | A | K | | P1 |
| GET | `/me/food-exclusions` | A | | | P1 |
| PUT · DELETE | `/me/food-exclusions/{id}` | A | K | | P1 |
| GET · PUT | `/me/notification-settings` | A | ·/K | | P1 |
| POST | `/me/notifications/{id}/opened` (idempotent, `10 §6`) | A | K | | P1 |
| GET | `/me/upgrade-eligibility` | A | | | P1 |
| POST | `/me/prompt-impressions` | A | K | | P1 |
| PATCH | `/me/prompt-impressions/{id}` | A | K | | P1 |
| POST | `/onboarding/messages` (SSE) | A | K | `onboarding_message` | P1 |
| POST | `/onboarding/complete` | A | K | | P1 |
| POST | `/recognitions` | A | K | `ai_food_scan` (only when the fallback runs) | P0 |
| POST | `/nutrition/preview` | A | | | P0 |
| GET | `/foods/search` · `/foods/recent` · `/foods/{id}` | A | | | P1 (`/foods/{id}`: P0) |
| GET | `/foods/barcode/{gtin}` | A | | | P1 |
| POST | `/foods` | A | K | | P1 |
| PATCH · DELETE | `/foods/{id}` | A | K | | P1 |
| PUT | `/meals/{id}` | A | K | | P0 |
| GET | `/meals/{id}` · `/meals` | A | | | P0 |
| DELETE | `/meals/{id}` | A | K | | P0 |
| GET | `/days/{date}` · `/days` | A | | | P0 |
| GET | `/targets/current` · `/targets` | A | | | P1 |
| POST | `/coach/messages` (SSE) | A | K | `coach_message` | P1 |
| GET | `/coach/messages` | A | | | P1 |
| DELETE | `/coach/messages` | A | K | | P1 |
| POST | `/coach/messages/{id}/feedback` `{kind: helpful\|not_helpful\|report, reason?, note?}` (`12` L10) | A | K | | P1 |
| POST | `/coach/age-confirmation` `{birth_date}` (after template E, `05 §8.1`; D3) | A | K | | P1 |
| GET | `/coach/memory` | A | | | P1 |
| DELETE | `/coach/memory/{id}` | A | K | | P1 |
| GET | `/coach/weekly-reviews` · `/coach/weekly-reviews/{week_start}` | A | | | P1 |
| POST | `/coach/weekly-reviews/{week_start}/undo` | A | K | | P1 |
| POST | `/plans/generate` | A | K | `plan_regen` | P1 |
| GET | `/plans/active` · `/plans/{id}` · `/plans` | A | | | P1 |
| POST | `/plans/{id}/activate` | A | K | | P1 |
| POST | `/plans/active/swap-exercise` | A | K | Pro only | P1 |
| GET | `/exercises` · `/exercises/{id}` · `/exercises/{id}/history` · `/exercise-progress` | A | | | P1 |
| PUT | `/workouts/{id}` | A | K | | P1 |
| GET | `/workouts/{id}` · `/workouts` | A | | | P1 |
| DELETE | `/workouts/{id}` | A | K | | P1 |
| PUT | `/weights/{id}` | A | K | | P1 |
| GET | `/weights` | A | | | P1 |
| DELETE | `/weights/{id}` | A | K | | P1 |
| POST | `/inbody` | A | K | `inbody_extract` | P1 |
| GET | `/inbody/{id}` · `/inbody` | A | | | P1 |
| PATCH · DELETE | `/inbody/{id}` | A | K | | P1 |
| POST | `/inbody/{id}/confirm` | A | K | | P1 |
| POST | `/checkins` | A | K | | P1 |
| PUT | `/checkins/{id}/photos/{view}` | A | K | | P1 |
| POST | `/checkins/{id}/complete` | A | K | | P1 |
| GET | `/checkins` · `/checkins/{id}` · `/checkins/compare` | A | | free: first ↔ latest only | P1 |
| DELETE | `/checkins/{id}` · `/checkins/{id}/photos/{view}` | A | K | | P1 |
| POST | `/billing/refresh` | A | K | | P1 |
| POST | `/webhooks/revenuecat` | P (shared secret) | | | P1 |
| GET | `/webhooks/admob-ssv` | P (ECDSA signature) | | | P1 |
| POST | `/webhooks/paddle` | P (HMAC) | | | P2 |
| GET | `/sync/changes` | A | | | P1 |
| GET | `/jobs/{id}` | A | | | P1 |
| POST | `/internal/collection/samples` (staff `data_collector` only, `08 §12`; in OpenAPI under the `internal` tag; **not** for public clients) | A + staff role | K | | P0 |

### 5.1 System and meta

- **`GET /health`**: process liveness, with no database call. `200 {"status":"ok"}`. Used
  by the platform to restart a dead process.
- **`GET /ready`**: checks the database (`SELECT 1`, 1-second timeout) and whether the
  models in service are loaded. `200` or `503`. Used to decide whether an instance
  receives traffic.
- **`GET /meta/config`** (public; `Cache-Control: public, max-age=300` + `ETag`):
```json
{ "min_supported_version": { "ios": "1.0.0", "android": "1.0.0" },
  "latest_version": { "ios": "1.2.0", "android": "1.2.0" },
  "store_urls": { "ios": "…", "android": "…" },
  "legal": { "terms": "terms-2026-11", "privacy": "privacy-2026-11", "health_data": "health-2026-11",
             "body_photos_store": "photos-2026-11", "images_train": "train-2026-11" },
  "features": { "depth_lidar": true, "depth_arcore": true, "rewarded_ads": true, "barcode": true },
  "plan_limits": { "free": { "coach_message": 5, "ai_food_scan": 5, "inbody_extract_per_month": 1,
                             "rewarded_bonus_per_day": 3 } },
  "support_email": "support@…" }
```
  - `features` are server-side switches: for example, turn the LiDAR tier off without an
    app release if a problem shows up.
  - `plan_limits` are **for display only**. Enforcement happens per request (A3).
- **`GET /meta/food-labels`** (`ETag`): the label vocabulary for the manual correction
  picker. It replaces GP2's `/meta/food-classes`.
  `{labels: [{key, display_name, taxonomy}]}`.

### 5.2 Account (`/me`)

**`GET /me`** is the app's single bootstrap call. It runs at launch, on returning to the
foreground, and after any purchase.
```json
{ "user": { "id": "…", "email": "sam@example.com", "email_verified": true, "display_name": "Sam",
            "birth_date": "1996-04-02", "sex": "male", "height_cm": 178.0, "timezone": "America/Chicago",
            "locale": "en-US", "unit_system": "imperial", "created_at": "…", "row_version": 3 },
  "entitlement": { "tier": "pro", "status": "trialing", "source": "app_store",
                   "expires_at": "2026-11-09T18:00:00Z", "will_renew": true },
  "usage": [ { "feature": "coach_message", "period": "day", "used": 2, "limit": null, "bonus": 0,
               "bonus_remaining_today": null, "resets_at": "2026-11-03T06:00:00Z" } ],
  "onboarding": { "completed": true, "has_active_plan": true },
  "consents": { "health_data": true, "body_photos_store": false, "images_train": false,
                "ads_personalised": false, "analytics": true, "push_coach": true, "push_reminders": true,
                "push_marketing": false },
  "safety": { "coaching_paused": false, "restrictions": [] },
  "server_time": "2026-11-02T18:31:04Z" }
```
- **`usage.limit` is `null` for Pro.** Fair use isn't advertised as a number (`00 §5`), but
  it is enforced.
- **`server_time`** lets the app notice a wrong phone clock, which would otherwise produce
  `INVALID_CLIENT_ID` errors.

**`PATCH /me`**:
- Fields: `display_name`, `height_cm`, `sex`, `unit_system`, `locale`, `timezone`,
  `row_version`.
- **Changing `timezone`** is applied at once for showing dates, and affects the quota day
  under the 24-hour anti-abuse rule (`01 §2.4`).
- **`birth_date` can't be changed** after signup without contacting support. Otherwise
  the 18+ gate would mean nothing.
- Changing **email** or **password** goes through `POST /me/email` and `POST /me/password`
  (both need reauth). They're omitted from the overview table because they're simple.

**`DELETE /me`** (R): → `202 {"status": "deletion_pending", "completes_within_minutes": 15}`.
The full flow is in `01 §11.1`. If an App Store or Play subscription is active, the
response adds `"subscription_notice": "cancel_in_store"`. **Deleting the account doesn't
cancel a store subscription.** Only the user can cancel it in the store, and the app must
show how before confirming the deletion (`08`).

**`POST /me/export`** (R): → `202 {job_id}`.
- The job builds one ZIP: JSON files for every user-owned table, plus the body photos.
- It uploads the ZIP privately and emails the verified address a download link valid for
  24 hours. The link requires being signed in to open.
- Rate limit: 1 per 24 hours.

**`GET /me/consents`**: the current state plus the document versions the user agreed to.

**`PUT /me/consents/{purpose}`** `{granted, document_version}`:
- It appends an `identity.consent_event` row.
- **Withdrawing `body_photos_store` or `images_train` deletes the matching data.** Without
  `"confirm_delete": true` the server answers `409 CONFIRMATION_REQUIRED`
  (`confirm_field: "confirm_delete"`). The deletion runs as a job through the cleanup
  trigger (`01 §10.2`).
- **Withdrawing `health_data` stops the coaching features:** the profile, plan and body
  endpoints return `403 CONSENT_REQUIRED`. Food logging keeps working. The user is told
  exactly this before confirming.

**`PUT /me/devices/{id}`** (upsert): `{platform, model, os_version, app_version, push_token,
has_lidar, has_arcore_depth}`. The app sends it at launch and whenever the push token
changes. If the push token is already registered to another user, it moves to this one
(`01 §3.4`).

### 5.3 Profile, screening, constraints

- **`GET /me/profile`** returns the `coach.profile` row.
  **`PUT /me/profile`** replaces it entirely (with `row_version`). Changing `goal`,
  `training_days_per_week`, `equipment` or `training_location` returns
  `"plan_update_suggested": true`, and the app offers to rebuild the plan.
- **`POST /me/screenings`**
  `{instrument: "parq_plus"|"ed_screen", instrument_version, answers}` →
  `201 {result, flags, restrictions, message, resources_url|null}`.
  - The **exact questions** come from versioned content files (`05`). The server scores
    the answers.
  - A positive eating-disorder screen updates `profile.safety_restrictions` in the same
    transaction (`01 §4.2`).
- **`PUT /me/injuries/{id}`** and **`PUT /me/food-exclusions/{id}`** are upserts.
  `DELETE` removes. The response to an injury write includes the plan exercises that are
  now excluded (`affected_exercises[]`), so the app can explain the change.

### 5.4 Onboarding

**`POST /onboarding/messages`** (SSE, the same stream format as §5.9):
- A friendly conversation about goals, schedule, experience and food preferences.
- **It doesn't use the coach quota.** It has its own allowance: `onboarding_message`, 60
  per month (`01 §9.1`).
- The model fills a structured profile through tool calls (`05`). Each update is streamed
  as an event:
  `event: profile_draft` `data: {"profile": {…partial…}, "missing": ["training_days_per_week"]}`.

**`POST /onboarding/complete`**
`{profile, injuries[], food_exclusions[], weight: {weight_kg, measured_at, timezone}}` →
`201 {"profile": …, "plan_job_id": "…"}`.
- **The health questionnaires aren't part of the chat.** PAR-Q+ and the eating-disorder
  screen use `POST /me/screenings` with their exact wording. If either hasn't been
  submitted, completing onboarding returns `409 CONFIRMATION_REQUIRED` with
  `confirm_field: "screenings"`.
- **On success** the server writes the profile, constraints, first weight entry and first
  calorie target, and queues the first plan generation. Free users get a `starter` plan;
  trial and Pro users get a `personalised` one.

### 5.5 Recognition: `POST /recognitions` (multipart)

**Request parts:**

| Part | Type | Notes |
|---|---|---|
| `image` | JPEG, ≤ 10 MB, ≥ 640×480 | The app resizes to a 1600 px long edge at quality 0.85 (about 400 KB) and converts HEIC to JPEG |
| `capture` | JSON | `{photo_id, captured_at, timezone, depth_source: "lidar"\|"arcore_depth"\|"monocular", intrinsics: {fx, fy, cx, cy, width, height}, tilt_deg, device_model}` |
| `depth` | binary, optional | `uint16` little-endian, **millimetres**, row-major. Width × height as given in `capture.depth_size`. The app converts ARKit's float32 metres to this format. |
| `depth_confidence` | binary, optional | `uint8` 0–255, same size as `depth`. ARKit's 0/1/2 map to 0/128/255. |

**Response `200`:**
```json
{ "photo_id": "…", "depth_source": "lidar", "warnings": [],
  "items": [ {
      "recognition_id": "…", "segment_no": 0, "bbox": [0.12, 0.30, 0.41, 0.38],
      "candidates": [ { "label": "food101/omelette", "display_name": "Omelette", "confidence": 0.41, "source": "model" },
                      { "label": "food101/breakfast_burrito", "display_name": "Breakfast burrito", "confidence": 0.12, "source": "model" } ],
      "llm_suggestion": { "display_name": "Scrambled eggs", "food_id": "…", "source": "llm" },
      "suggested": { "food_id": "…", "display_name": "Scrambled eggs", "cooking_method": "none" },
      "needs_confirmation": true,
      "portion": { "point_g": 180, "min_g": 150, "max_g": 215, "method": "depth_lidar" },
      "cooking_methods": ["none", "fried", "boiled"] } ],
  "fallback": { "used": true, "skipped_reason": null },
  "usage": { "feature": "ai_food_scan", "used": 3, "limit": 5, "bonus": 0 } }
```

- **When the Claude fallback runs** (spec 12 as superseded by `03 §5`, covering plates with
  several items): only when the open-set gate says "food" but our model has no confident
  answer. **Only then** is one unit of `ai_food_scan` used. The model and its prompt are
  defined in `03 §5`.
- **When the quota is used up, the request still succeeds.** It returns our model's
  candidates with `fallback.skipped_reason: "quota"`. The app shows the candidates plus
  the manual picker and the "watch an ad / Pro" options. **Recognition never fails
  because of a quota.**
- **Other values of `skipped_reason`:** `"disabled"` (a server switch) and
  `"unavailable"` (Claude timed out after 6 seconds).
- **A bad depth map never fails the request.** If the depth size doesn't match, the
  confidence is low, or the data is corrupt, the server answers with
  `depth_source: "monocular"` and `warnings: ["depth_ignored"]`.
- **Nothing is saved to the meal log here.** The server writes the `ml.recognition_event`
  rows, and the image is discarded unless the user consented to `images_train` (D19).
- **The user's confirmation is recorded when the meal is saved** (§5.7): `recognition_id`
  and `chosen_label` on each item update the event's `chosen_label` and `confirmed_g`.

### 5.6 Foods and nutrition

- **`POST /nutrition/preview`** `{items: [{food_id, quantity_g, cooking_method}]}` →
  `200 {items: [{food_id, kcal, protein_g, carbs_g, fat_g, fiber_g}], totals: {…}}`.
  - It reads the database only and writes nothing. It's a POST because the request body
    is structured (the same reason as GP2's `POST /nutrition`).
  - It drives the live numbers while the user moves the portion slider. The app debounces
    it to at most one call every 250 ms.
- **`GET /foods/search?q=&limit=25`**: the two-query search from `01 §5.1`.
  - `q`: 2–60 characters. Shorter queries return `422`.
  - Results: `{items: [{id, name, brand, kcal_per_100g, quality, source, is_custom}]}`,
    ranked using the user's recent foods.
- **`GET /foods/barcode/{gtin}`**: the barcode is normalised to GTIN-14 (`01 §5.2`).
  - It's looked up **in our own database first**, which holds the weekly import of the
    Open Food Facts data (`03 §7`). A hit answers `200`.
  - On a miss, the server tries **one live Open Food Facts lookup** with a 3-second
    timeout. It only does this while a **global** budget of 10 live lookups per minute
    has room (counted in `ops.rate_limit`, bucket `off_live:global`). That keeps us below
    their limit of 15 per minute per IP. A hit is saved and returned as `200`.
  - Otherwise: `404 FOOD_NOT_FOUND` with `details.suggest: "create_custom"`. A background
    job retries the lookup later, so the next scan of that barcode is likely to succeed.
- **`GET /foods/recent`** returns the user's 30 most recent foods (Q23).
- **`POST /foods`** creates a custom food or a recipe
  (`{id, name, brand, per_100g: {...}}`, or `{id, name, ingredients: [{food_id,
  quantity_g}]}`).
  **`PATCH /foods/{id}`** edits it. Meals already logged keep their snapshot (D18).
  **`DELETE /foods/{id}`** archives it, never hard-deletes it (`01 §5.1`).

### 5.7 Meals and days

**`PUT /meals/{id}`** creates or replaces a meal (the ID comes from the phone):
```json
{ "occurred_at": "2026-11-02T12:31:00-06:00", "timezone": "America/Chicago",
  "meal_type": "lunch", "source": "photo", "note": null,
  "row_version": null,
  "items": [ { "id": "…", "food_id": "…", "quantity_g": 180, "cooking_method": "none",
               "display_name": "Scrambled eggs", "recognition_id": "…",
               "chosen_label": null, "position": 0 } ] }
```
- **`row_version: null` means create.** If the meal already exists and this isn't a replay
  under the same idempotency key, the response is `409 VERSION_CONFLICT` with the
  current meal.
- **A number means replace.** It must equal the stored `row_version`, otherwise `409
  VERSION_CONFLICT`. The `items` list replaces the existing items completely: items left
  out are deleted, and items keep their IDs across edits.
- **The server computes** each item's nutrient snapshot, the meal totals, `local_date`,
  and the day summary, all in one transaction (`01 §15.1`).
- **Response:** `201` (created) or `200` (replaced) with `{meal, day_summary}`, where
  `day_summary` is the new summary for that day. The dashboard updates without a second
  call.
- **Limits:** 1–50 items. The client never sends calories or macros (kept from GP2).

**`GET /meals/{id}`** returns the meal with its items.
**`DELETE /meals/{id}`** → `204`. It recomputes the day summary and writes a sync
tombstone (`01 §10.8`).

**`GET /meals?cursor=&limit=20`**: the history list, newest first, using keyset pagination
(§6, Q4). Each meal includes its items.

**`GET /days/{date}`** → `{date, summary: {...totals, targets}, meals: [...]}` (Q1 + Q3).

**`GET /days?from=&to=`** returns only the summaries, for charts. At most 92 days per
request (Q2).

**`GET /targets/current`** returns the target in force today, plus its `method` and
`inputs` for the "why this number?" screen.
**`GET /targets`** returns the history.

### 5.8 Upgrade eligibility and usage

- **`GET /me/usage`** returns the same `usage[]` array as `GET /me`. The chat header
  polls it after each message.
- **`GET /me/upgrade-eligibility?surface=paywall_full&trigger=trial_after_plan`** →
  `{allowed: true|false, reason: "daily_cap"|"launch_cooldown"|"in_logging_flow"|"safety"|"is_pro"|null,
  next_allowed_at}`.
  - It applies every cap in `00 §6`, using `ops.prompt_impression` (Q28).
  - **The app asks before showing any upgrade surface**, and shows nothing when
    `allowed` is false.
- **`POST /me/prompt-impressions`** `{id, prompt_key, surface, shown_at}` records a prompt
  that was shown.
  **`PATCH /me/prompt-impressions/{id}`** `{outcome}` records what the user did.

### 5.9 Coach chat: `POST /coach/messages`

**Request:** `{"content": "Can I swap squats for leg press today? My knee is sore."}`, with
the `Idempotency-Key` header and `Accept: text/event-stream`. Use `Accept:
application/json` for tests and simple clients; that waits and returns the whole reply.

**What the server does before streaming:**

| Check | If it fails |
|---|---|
| The user is allowed to be coached | `403 COACHING_PAUSED` |
| `health_data` consent | `403 CONSENT_REQUIRED` |
| **No other reply in progress for this user** (a lease on `coach.context_state.busy_until` that expires by itself, `05 §3`. An advisory lock would keep a database connection open for the whole stream.) | `409 COACH_BUSY` |
| Use one `coach_message` unit (`01 §15.2`) | `429 QUOTA_EXHAUSTED` (JSON, before any stream) |
| Save the user's message, then commit **(tx1 from `01 §15.3`)** | |

**The stream** uses the SSE wire format. On the phone it's read with `expo/fetch`, which
supports streamed response bodies.
```
event: message.accepted
data: {"user_message": {"id": "…", "created_at": "…"}, "usage": {"used": 3, "limit": 5, "bonus": 0}}

event: status
data: {"text": "Checking your plan…"}

event: delta
data: {"text": "Good call — with a sore knee, "}

event: delta
data: {"text": "let's swap back squats for…"}

event: action
data: {"type": "plan_change_proposed", "plan_id": "…", "summary": "Leg day: back squat → leg press (3×10–12)"}

event: message.completed
data: {"assistant_message": {"id": "…", "created_at": "…", "content": "…full text…"}}

event: error
data: {"code": "COACH_UNAVAILABLE", "message": "…", "quota_refunded": true}
```

- **Keeping the connection alive:** a `: ping` comment every 15 seconds stops proxies from
  closing an idle connection.
- **If the phone disconnects mid-reply, the server keeps generating.** It finishes the
  reply, saves it (tx2) and records usage. The generation task is shielded from the
  request being cancelled. The app then fetches the finished reply with
  `GET /coach/messages?after=<user_message.created_at>`.
- **If the same `Idempotency-Key` is sent again after the reply is complete**, the server
  doesn't start a new stream. It returns `200 application/json` with the saved assistant
  message.
- **Plan changes are proposals, never applied silently.** A proposal is a `training.plan`
  row with `status = 'draft'`, already checked by the rules engine. The user accepts it
  with `POST /plans/{id}/activate` (§5.10).
- **`GET /coach/messages?before=<cursor>&limit=30`** pages back through history (Q10),
  and **`?after=`** fetches newer messages.
  **`DELETE /coach/messages`** (with `confirm: true`) clears the history and the rolling
  summary, but **keeps memory facts, injuries and exclusions**. The response lists what
  was kept, so the user isn't surprised.
- **`POST /coach/age-confirmation {birth_date}`** ends a suspected minor's pause (`05 §8.1`,
  template E). An adult date records the birth date and lifts the pause: `200 {status:
  "confirmed", coaching_paused: false}`. Under 18 records it and starts the account's deletion
  (D3, no parental-consent path): `202 {status: "under_18", coaching_paused: true}`, and every
  later request gets `410`.
- **A safety reply doesn't need the model.** A message whose pre-screen hit is confirmed (or
  can't be checked) is answered with its template even when the coach is otherwise
  unavailable, and it never uses up a `coach_message` unit (`05 §8.1`).
- **`GET /coach/memory`** shows the active memory facts: what the coach remembers about
  the user. **`DELETE /coach/memory/{id}`** lets the user remove one.
- **`GET /coach/weekly-reviews`** and **`/coach/weekly-reviews/{week_start}`** return
  `{week_start, kind: "template"|"ai", metrics, body_text, changes, undone_at, undo_until}`.
  **`POST /coach/weekly-reviews/{week_start}/undo`** takes back that week's changes (a new
  calorie target, a deload brought forward) within 7 days; `409 UNDO_NOT_AVAILABLE` otherwise
  (M5 S8). `undo_until` is null when there's nothing left to undo.

### 5.10 Plans and training

- **`POST /plans/generate`** `{reason: "onboarding"|"user_request"|"goal_changed"}` →
  `202 {job_id, plan_id}`.
  - The draft plan's ID is reserved at once.
  - Free users get a `starter` plan (deterministic, finished in under a second). Pro and
    trial users get a `personalised` one (rules engine + Opus, 20–90 seconds).
  - It uses `plan_regen` (free: 2 per month; Pro: 3 per day).
  - When a Pro plan is ready, a push notification is sent if the app is in the
    background.
- **`GET /plans/active`** returns the active plan with its sessions and exercises (Q12,
  Q14). The response carries an `ETag`; the app caches it and revalidates with
  `If-None-Match`.
- **`GET /plans/{id}`** returns any of the user's plans, including drafts proposed by the
  coach.
- **`POST /plans/{id}/activate`** works for a `draft` plan, or for a plan `superseded`
  within the last 7 days (the "undo" for weekly changes). In one transaction it
  supersedes the current active plan and activates this one (`01 §7.3`). Otherwise `409
  PLAN_NOT_ACTIVATABLE`.
- **`POST /plans/active/swap-exercise`** (Pro)
  `{plan_exercise_id, reason: "equipment"|"pain"|"preference", replacement_exercise_id|null}`.
  The replacement goes into that slot in every session dated today or later (M5 S9).
  - The engine picks or checks the replacement against injuries, equipment and the
    session's muscle targets.
  - Returns `200 {plan_exercise}`, or `422 PLAN_VALIDATION_FAILED` with the violations.
  - Free users get `403 PRO_REQUIRED`.
- **`GET /exercises`** returns the whole catalogue with an `ETag`. The app caches it, since
  it changes only when catalogue content changes.
- **`GET /exercises/{id}/history?limit=10`** returns the user's last working sets (Q15).
  **`GET /exercise-progress`** returns every `exercise_progress` row (Q16).
- **`PUT /workouts/{id}`** creates or replaces a workout with its sets. It follows the same
  rules as `PUT /meals` (`row_version`, items replaced, ID from the phone).
  - Sending `ended_at` marks the workout complete. The server then updates
    `exercise_progress` in the same transaction, locking rows in `exercise_id` order
    (`01 §7.5`, §15.5).
  - The response includes `{workout, progress_updates: [{exercise_id, new_best_e1rm_kg|null}]}`,
    so the app can celebrate a personal record.
- **`GET /workouts?cursor=`** (Q17), **`GET /workouts/{id}`**, and **`DELETE
  /workouts/{id}`** (writes a tombstone).

### 5.11 Body: weight and InBody

- **`PUT /weights/{id}`** `{measured_at, timezone, weight_kg, source, external_id|null}`.
  Imports from the Health apps send `external_id`, so a retried import adds nothing new
  (`01 §8.1`).
- **`GET /weights?from=&to=`** → `{entries: [...], trend: [{local_date, trend_weight_kg}]}`
  (Q18). At most 400 days per request.
- **`POST /inbody`** (multipart: `file` = JPEG/PNG ≤ 10 MB or PDF ≤ 5 pages,
  `measured_at`, `timezone`) → `202 {job_id, inbody_id}`.
  - Uses `inbody_extract` (free: 1 per month).
  - Requires `health_data` consent.
  - The job: Claude reads the image (or the PDF as a document) → structured output → the
    validator (`07`) → an `inbody_result` row with `confirmed_at = NULL` and
    `validation_flags`.
  - **An unreadable sheet ends the job as `failed`** with `error.code: "INBODY_UNREADABLE"`,
    and the quota unit is refunded.
- **`GET /inbody/{id}`** → every field plus `validation_flags[]` and
  `fields_needing_review[]` (fields with low confidence or failed checks). The app
  highlights those fields.
- **`PATCH /inbody/{id}`** lets the user correct fields before confirming
  (`row_version`): `{row_version, values: {column: value}, measured_at}`. `measured_at` sets
  the test date when the printed one was ambiguous, unreadable or missing: such a reading is
  flagged `date:measured_at` and needs review. InBody prints dates in more than one order
  (`2026.09.26.`, `11.07.2023.`), so the model copies the date as printed and the server reads
  it (`app/body/inbody/dates.py`, M7 S2).
- **`POST /inbody/{id}/confirm`** sets `confirmed_at`, and in the same transaction writes
  a `weight_entry` with `source = 'inbody'` and queues target recalculation (Katch-McArdle
  now that lean mass is known, F15).
  - **Only confirmed readings affect plans** (`01 §8.2`).
  - The uploaded sheet image is deleted 30 days later unless `keep_source: true` was sent
    (kept in `body.inbody_result.keep_source`, migration 0012). A reading never confirmed
    loses its sheet 30 days after upload.
  - Body: `{row_version, reviewed_fields[], keep_source}`. **Every field in
    `fields_needing_review` must be in `reviewed_fields`**, otherwise `409
    CONFIRMATION_REQUIRED` with `details.confirm_field: "reviewed_fields"` and
    `details.missing[]` (M7 S2). Confirming twice returns the reading and changes nothing.
  - **A job's own failure:** a job that ends with a reason the user should see (here
    `INBODY_UNREADABLE`, or `SERVICE_UNAVAILABLE` after 3 failed model calls) is `failed`
    with that code in `GET /jobs/{id}`'s `error`; any other failure still reads
    `INTERNAL_ERROR` (M7 S2).
- **`GET /inbody?cursor=`** (Q19) and **`DELETE /inbody/{id}`**.

### 5.12 Body check-ins (photos)

All check-in endpoints require `body_photos_store` consent; without it they return `403
CONSENT_REQUIRED`.

1. **`POST /checkins`** `{id, taken_at, timezone}` → `201 {checkin}` with `status:
   "capturing"` and the next `sequence_no`.
2. **`PUT /checkins/{id}/photos/{front|side|back}`** (multipart: `image` JPEG ≤ 8 MB,
   `capture_meta` JSON). **This runs synchronously, with a 10-second budget:**
   - decode, with protection against "decompression bomb" images;
   - **remove all EXIF metadata, including GPS location**;
   - re-encode the image;
   - run the person, pose and nudity checks (`07 §4.2`), and blur or crop the face;
   - make a 512 px thumbnail;
   - save to private storage, then insert the `body.photo` row.

   A photo with no person, more than one person, or nudity returns `422 PHOTO_REJECTED`
   (`details.reason`, plus `details.check` naming the rule for the hint), and **nothing is
   stored** (`01 §8.3`). Every other failed check is advice: the photo is stored, and the
   returned photo carries `warnings: [{check}]` in the `07 §4.2` order (empty when all pass).
   `capture_meta` carries `source` (`camera` | `library`). If the models can't
   answer (the inference service is down, or there's no moderation score), it's `503
   SERVICE_UNAVAILABLE` with `Retry-After: 60`, and nothing is stored either (`07 §4.4`).
   Uploading a view again replaces it; the old files go through the cleanup trigger.
   The server is the only place the photo is checked (`07` B5); the app shows its verdict.
3. **`POST /checkins/{id}/complete`**: requires all three views ("3 pics"). Otherwise `409
   CHECKIN_INCOMPLETE`.
4. **`GET /checkins`** lists check-ins with thumbnail URLs.
   **`GET /checkins/{id}`** returns full-size photo URLs.
   - **Every URL is signed and expires after 5 minutes.**
   - The images are served with `Cache-Control: private, max-age=300`.
   - With R2 the URL is presigned; in local storage it's `GET /v1/media/{token}` (an HMAC of
     the key and its expiry; the token is the permission, since an image view sends no
     bearer token). A bad or expired token is a `404`.
5. **`GET /checkins/compare?from={id}&to={id}`** returns both check-ins' URLs plus
   alignment hints (crop boxes from the pose keypoints): `{from, to, alignment: {front|side|
   back: {aspect, from: {box, padded}, to: {box, padded}} | null}}`. `from` is always the
   earlier check-in, whatever order the ids came in. Both must be complete (`409
   CHECKIN_INCOMPLETE` otherwise). A box is normalised to its photo and may reach past an edge
   (`padded: true`): the app fills the margin, so both photos keep the same geometry.
   - **Free users may compare only the first check-in with the latest.** Any other pair
     returns `403 PRO_REQUIRED` with
     `upgrade_prompt_key: "compare_any_checkins"` (`00 §5`).
6. **`DELETE /checkins/{id}`** and **`DELETE /checkins/{id}/photos/{view}`**: rows go
   immediately, files through the cleanup trigger (`01 §10.2`).

### 5.13 Billing, ads and webhooks

- **Prices and products come from the stores** through the RevenueCat SDK's offerings.
  There is no server endpoint for prices, so they're always the store's localised price.
- **`POST /billing/refresh`**: the app calls it right after a purchase or restore. The
  server fetches the subscriber from RevenueCat's REST API, updates
  `billing.entitlement` using the ordering guard (`01 §15.4`), and returns the
  entitlement. That way the user is Pro within seconds instead of waiting for the
  webhook. Limited to 10 per hour.
- **`POST /webhooks/revenuecat`**:
  - verifies the `Authorization` header against the shared secret configured in
    RevenueCat (compared in constant time);
  - inserts the event into `billing.provider_event` with `ON CONFLICT DO NOTHING` and
    returns `200` within 100 ms (the inbox pattern, `01 §9.4`);
  - a worker processes the event.
- **`GET /webhooks/admob-ssv`**: Google's server-side verification callback for rewarded
  ads.
  - The server verifies the **ECDSA signature** over the query string, using Google's
    published verifier keys (cached for 24 hours, refetched on an unknown `key_id`).
  - The app sets `user_id` (our user ID) and `custom_data` (`coach_message` or
    `ai_food_scan`) when it loads the ad.
  - The server grants the bonus as described in `01 §15.2`, together with the
    `billing.ad_reward` row.
  - **It always answers `200`** once the signature checks out, even when the daily ad cap
    is already reached. A replayed `transaction_id` is ignored.
  - After the ad finishes, the app polls `GET /me/usage` every second for up to 10
    seconds, showing "Adding your bonus…".
- **`POST /webhooks/paddle`** (P2): verifies the HMAC in `Paddle-Signature` and uses the
  same inbox.

### 5.14 Sync and jobs

**`GET /sync/changes?cursor=<opaque>&limit=200`**:
```json
{ "meals": [ …full meals with items… ], "workouts": [ …with sets… ], "weights": [ … ],
  "deleted": [ { "entity": "meal", "id": "…", "deleted_at": "…" } ],
  "next_cursor": "…", "has_more": false }
```
- **The cursor** is base64url of `{t: <max updated_at seen>, v: 1}`, signed with an HMAC
  so the server can reject a tampered cursor.
- **The server reads with the 2-minute overlap** from `01 §10.8`. The app merges by `id`
  and keeps the copy with the higher `row_version`.
- **No cursor, or a cursor older than 30 days**, means a full resync: everything from
  the last 90 days, page by page. Older history is fetched on demand from the history
  endpoints.
- **Writing happens through the normal `PUT` and `DELETE` endpoints.** The phone's offline
  queue replays its operations in order, each with the idempotency key it was created
  with (§7).

**`GET /jobs/{id}`** → `{id, kind, status: "queued"|"running"|"succeeded"|"failed",
result: {resource: "plan"|"inbody"|"export", id}|null, error: {code, message}|null,
poll_after_ms}`.
- Only the user's own jobs are visible; anything else is `404`.
- `poll_after_ms` starts at 1000 and grows to 5000.

---

## 6. Pagination

- **Keyset (cursor) pagination only. No `OFFSET` anywhere** (FR-N11). `OFFSET 1000` makes
  Postgres read and throw away 1,000 rows. Keyset reads only the rows it returns, using
  the indexes in `01 §12`.
- **Request:** `?cursor=<opaque>&limit=<1–100, default 20>`.
- **Response:** `{"items": [...], "next_cursor": "<opaque>"|null}`. `null` means the end.
- **The cursor** is base64url JSON of the last row's sort keys, for example
  `{"d": "2026-10-30", "t": "…", "i": "…"}` for meals. It's HMAC-signed, and the server
  rejects one that doesn't verify with `422`. **The app treats it as opaque.**
- **Order is always stable:** sorting by time always ends with `id` as the tiebreaker, so
  two rows with the same timestamp can't swap places or repeat between pages.

---

## 7. Idempotency (how a retried write never becomes two writes)

### 7.1 Two mechanisms

1. **IDs from the phone** make *duplicate entities* impossible. A meal with ID X can exist
   only once, enforced by the primary key (`01 §2.2`).
2. **`Idempotency-Key`** makes a *retried request return the original result*. It covers
   actions that aren't simply "create a row", like sending a chat message or generating a
   plan. It also covers creates, so a retry after a lost response gets the same `201`
   instead of a confusing `409`.

### 7.2 Server algorithm (`ops.idempotency_key`, `01 §10.5`)

- **Fingerprint:** `sha256(method | route template | canonical JSON body)`. For multipart
  requests the image's hash replaces the image bytes.
- **First request:** insert `(user_id, key, fingerprint, 'in_progress')` in the
  handler's first transaction, then run the handler. At the end, store the status code.
  The **response body is stored only for action endpoints**: coach messages, plan
  generation, InBody, export, billing refresh. For `PUT` or `DELETE` of an entity, a
  replay re-reads the entity's current state instead. That avoids storing about 2 KB of
  JSON for every logged meal.
- **The same key again:**

  | Stored status | Fingerprint | Response |
  |---|---|---|
  | `done` | same | Replay the stored status, and the stored or re-read body |
  | `in_progress` | same | `409 IDEMPOTENCY_IN_PROGRESS` with `Retry-After: 2` |
  | either | different | `422 IDEMPOTENCY_KEY_REUSED` |

- **Failures:** if the handler fails with a 5xx, the key row is deleted, so the retry
  runs again from scratch. 4xx results are stored and replayed.
- **Keys expire after 48 hours** (`01 §11.2`). The offline queue drops operations older
  than 30 days, and its user-facing warning says so (`08`).

### 7.3 Client rules (`08` implements them)

- **One key per logical operation**, created when the operation is queued and reused for
  every retry. Never one key per HTTP attempt.
- **Which requests the app retries:** network errors, `5xx`, `429` (after `Retry-After`)
  and `409 IDEMPOTENCY_IN_PROGRESS`.
- **How:** exponential backoff with jitter, from 1 second up to 60 seconds. Network errors
  are retried for 30 days (the offline queue); everything else for 10 minutes.
- **Never retried automatically:** any other `4xx`. The app shows it or reports it.

---

## 8. Rate limits and quotas

**Rate limits and quotas are different things, and the app must treat them differently:**
- A **rate limit** protects the service from abuse. It's never shown as a product limit.
  Code `RATE_LIMITED` or `TOO_MANY_ATTEMPTS`, with `Retry-After`.
- A **quota** is the product's free-plan allowance. It's shown with upgrade options.
  Code `QUOTA_EXHAUSTED`, with the detailed `details` from §3.1.

| Scope | Limit | Where it's counted |
|---|---|---|
| Login per IP | 20 / 10 min | `ops.rate_limit` (shared by all instances) |
| Login per email (hashed) | 5 / 15 min, plus the expiring account lock (§4.3) | `ops.rate_limit` + `app_user` |
| Signup per IP | 5 / hour | `ops.rate_limit` |
| Password reset and email resend per email | 3 / hour (excess requests are dropped silently; still `202`) | `ops.rate_limit` |
| General, per authenticated user | 120 requests/min, bursts up to 60 | In-memory token bucket in each process |
| `POST /recognitions` per user | 20 / min | In memory |
| `POST /coach/messages` per user | **1 at a time** + 10 / min | Lease in `coach.context_state` + in memory |
| Photo and InBody uploads per user | 20 / hour | In memory |
| `POST /billing/refresh` | 10 / hour | In memory |
| `POST /me/export` | 1 / 24 hours | `ops.job` deduplication |

**Why in-memory buckets are acceptable:** with N instances, the real general limit is N ×
120 per minute. That's fine for stopping abuse, because these limits aren't exact
promises to anyone. **Quotas are exact** (`01 §15.2`), and so are the login limits, which
are shared through Postgres.

---

## 9. Versioning and compatibility

### 9.1 API version

- **The version is in the path: `/v1`.** Inside v1, changes are **additive only**:
  - new endpoints;
  - new optional request fields;
  - new response fields;
  - new enum values (the app has to tolerate them, §2.1);
  - new error codes (the app handles an unknown code by its HTTP status, then falls back
    to the generic error).
- **Breaking changes go to `/v2`.** `/v1` stays online for at least **6 months** after the
  last app version that uses it, announced with the `Deprecation` and `Sunset` headers.
- **CI enforces this** with `oasdiff breaking` against the private repository's `main` branch (§10).

### 9.2 Minimum app version

- `GET /meta/config` publishes `min_supported_version` for each platform.
- A request whose `X-App-Version` is below it gets `426 UPGRADE_REQUIRED`. The only
  exceptions are `/meta/config`, `/health`, `/ready` and `/webhooks/*`.
- The minimum is raised **only** for a security fix or for removing an API version, never
  just to push adoption.

---

## 10. OpenAPI: the contract, enforced by machine (fixes F23)

1. **Every FastAPI route** declares `response_model`, explicit status codes, and the error
   codes it can return (as OpenAPI `responses`).
2. **CI exports `openapi.json`** to `backend/openapi/v1.json`, which is committed.
   - **The build fails** if the exported file differs from the committed one, so a
     contract change is always reviewed in the diff.
   - **`oasdiff breaking`** compares it with `main` and fails on any breaking change
     (§9.1).
3. **The app generates its types:** `npm run gen:api` runs `openapi-typescript` on the
   committed file and produces `src/types/api.gen.ts`, which replaces the hand-written
   `src/types/api.ts`.
   - `src/api/endpoints.ts` keeps the wrapper-per-endpoint pattern from `HANDOFF.md` rule
     2, now typed from the generated file.
   - CI fails if the generated file is out of date.
4. **SSE event payloads** are described as named schemas in a `components.schemas.Sse*`
   section, so the stream's event shapes get generated types too.

---

## 11. Uploads and media

- **Every upload goes through the API.** There are no direct-to-storage URLs in P1.
  Volumes are small (a few photos per user per month, plus food photos, which were never
  stored anyway). Going through the API means every file is checked, cleaned of EXIF and
  scanned before it can reach storage. Direct uploads would let unchecked files land
  first.
- **The server sniffs the real file type** from the first bytes and ignores the
  `Content-Type` header. JPEG and PNG are accepted, plus PDF for InBody only.
- **Images are decoded with Pillow** with `Image.MAX_IMAGE_PIXELS = 40_000_000`. A larger
  image raises `DecompressionBombError` and is answered with `413`.
- **EXIF is removed from every stored image**, which drops GPS location, camera serial
  numbers and timestamps. Images are re-encoded as JPEG at quality 85 and their pixels
  never leave our servers. Food images that aren't stored are dropped from memory after
  inference (D19).
- **Storage keys** look like `u/{user_id}/checkins/{checkin_id}/{view}-{random uuid}.jpg`.
  The random part keeps keys unguessable. Keys never contain names or emails.
- **Downloads use signed URLs that expire after 5 minutes.** They're never public or
  cached by a CDN. The app keeps the images in its memory cache only for the session.
- **Size limits:**

  | What | Maximum |
  |---|---|
  | JSON body | 256 KB |
  | Food image | 10 MB |
  | Body photo | 8 MB |
  | InBody file | 10 MB |
  | Depth map | 512 KB |
  | Whole multipart request | 12 MB |

  The reverse proxy enforces these limits before the app server reads the body.

---

## 12. Security checklist (applies to every endpoint)

### 12.1 Public endpoints (the only ones without an access token)

`/health`, `/ready`, `/meta/config`, `/auth/register`, `/auth/login`, `/auth/refresh`,
`/auth/oauth/*`, `/auth/password/*`, `/auth/email/verify`, `/webhooks/*`. Webhooks are
authenticated by signature or shared secret instead.

### 12.2 Rules

- **The user comes from the token, never from the request.** No endpoint accepts a
  `user_id` from the client (AdMob's server-side callback is the only exception, and its
  signature is verified).
- **Every query is filtered by `user_id`**, and row-level security backs that up
  (`01 §16`). Another user's resource returns `404`, never `403`.
- **Pydantic models in strict mode,** with `extra = "forbid"`. Unknown fields are
  rejected, which catches client bugs and attempts to set fields like
  `tier: "pro"`. Every string has a maximum length and every number a range, matching the
  database's `CHECK` constraints.
- **Responses never include** password hashes, token hashes, `raw_extraction` (only
  through a debug flag on the InBody detail endpoint), internal job payloads, or object
  storage keys (only signed URLs).
- **Logging:**
  - Every line records the request ID, route template, status, latency and user ID
    (the ID is pseudonymous).
  - **Request and response bodies are never logged** for `/coach/*`, `/onboarding/*`,
    `/me/screenings`, `/inbody/*`, `/checkins/*`, `/recognitions` or `/auth/*`.
  - Sentry runs with `send_default_pii=False`, and a `before_send` hook removes request
    bodies.
- **CORS is off.** No browser clients exist in P1, and it will be re-enabled for one
  specific origin when the web app arrives in P2.
- **Every response has** `X-Content-Type-Options: nosniff` and HSTS, and user-data
  responses have `Cache-Control: no-store`.
- **Webhook secrets and every comparison of a token or signature use constant-time
  comparison** (`hmac.compare_digest`).
- **Secrets** (`JWT_KEYS`, `APPLE_TOKEN_KEY`, the RevenueCat secret, the Anthropic key,
  the database URL) come only from environment variables or the platform's secret store.
  The app bundle contains none of them (kept from GP2 D6 / `07`).

---

## 13. Performance budgets and timeouts

| Kind of endpoint | p95 server target | Server timeout | App timeout |
|---|---|---|---|
| Reads (`/me`, `/days`, `/meals`, `/plans/active`, …) | < 300 ms | 10 s | 15 s |
| Entity writes (`PUT /meals`, `/workouts`, …) | < 400 ms | 10 s | 20 s |
| `POST /recognitions`, our model only | < 3 s | 20 s | 30 s |
| `POST /recognitions` with the Claude fallback | < 7 s (the fallback alone is capped at 6 s, then `skipped_reason: "unavailable"`) | 20 s | 30 s |
| `PUT /checkins/{id}/photos/{view}` | < 4 s | 10 s | 30 s |
| Endpoints that start a job (202) | < 300 ms | 10 s | 15 s |
| `POST /coach/messages`, first `delta` | < 2 s | 120 s for the whole stream | No overall timeout; 30 s with no bytes arriving |
| Webhooks | < 100 ms (inbox insert only) | 5 s | n/a |

**Response compression:** gzip for JSON responses over 1 KB. Recognition responses are
small by design (no masks, only bounding boxes).

---

## 14. Caching

- **Catalogues** (`/exercises`, `/meta/food-labels`, `/meta/config`) and `/plans/active`
  carry an `ETag`. The app revalidates with `If-None-Match` and usually gets an empty
  `304`.
- **User data** is never cached by any proxy (`no-store`). On the phone, TanStack Query
  manages freshness; the stale times are set in `08`.
- **On the server:** an in-process cache for `plan_limit` (60 s), `entitlement` +
  `status` (30 s per user, cleared immediately when this process changes the
  entitlement), the provider JWKS (1 h) and Google's AdMob keys (24 h). **There is no
  shared cache server at launch** (D12). A cache entry that's stale for 30 seconds can
  only delay an upgrade, never give away Pro features after they expire, because expiry
  is also checked against `expires_at` (`01 §9.2`).

---

## 15. Mapping from the GP2 API

| GP2 (`03-api-specification.md`) | Carefity v1 | What changed |
|---|---|---|
| `POST /auth/register`, `/auth/login` | Same paths | Refresh tokens, age gate, consents, device; no `username` |
| `GET /users/me` | `GET /me` | Adds the entitlement, usage, consents, safety flags |
| `PATCH /users/me/goal` | `PUT /me/profile` | The goal is part of the coach profile |
| `PATCH /users/me/metrics` | `PATCH /me` (height, sex) + `PUT /weights/{id}` | Weight becomes a time series |
| `DELETE /users/me` (never built) | `DELETE /me` | Asynchronous, needs reauth, cleans up files (F3) |
| `POST /recognise` | `POST /recognitions` | Several items per photo, depth, the fallback, the quota |
| `POST /nutrition` | `POST /nutrition/preview` | Several items in one call |
| `POST /meals` | `PUT /meals/{id}` | ID from the phone, idempotent, returns the day summary |
| `GET /meals`, `GET/DELETE /meals/{id}` | Same | Cursor pagination, UUIDs |
| `GET /recommendations`, `POST /recommendations/refresh`, `PATCH /recommendations/{id}/read` | `GET /coach/weekly-reviews` + coach chat | The fixed insight engine is replaced (F19) |
| `GET /meta/food-classes` (never built) | `GET /meta/food-labels` | Covers several taxonomies |
| `GET /health` | `GET /health` + `GET /ready` | Separate liveness and readiness checks |

---

## Resolved questions


- **How the meal and sync routes fill §5.7 and §5.14's gaps (M3, 2026-11-03).**
  - A saved item with `recognition_id` and no `chosen_label` confirms the model's
    prediction: the event's `chosen_label` becomes its `predicted_label`.
  - A `chosen_label` that isn't a known label is a `422`; an item id that already belongs to
    another of the user's meals is a `422`.
  - Times come back in UTC (`occurred_at`), whatever the database session's time zone.
  - `GET /sync/changes` pages meals by `(updated_at, id)`. Within one pull the cursor also
    carries the last row, and the next page continues strictly after it, with no overlap, so
    a burst of more than `limit` changes inside two minutes can't loop forever. The 2-minute
    overlap applies when a new pull starts. Deletions arrive with a pull's first page.
  - A full resync returns what changed in the last 90 days (by `updated_at`).
  - `GET /jobs/{id}` reads only the user's own jobs, shows `dead` as `failed`, and never
    returns the internal error (migration 0005 grants the API those columns only).
- **Idempotent replays store the response body for every mutating request, up to 64 KB (M2,
  2026-11-02).** §7.2 stored bodies only for action endpoints, and replayed entity writes by
  re-reading the entity. But a re-run `PATCH` carrying a `row_version` answers `409` rather than
  the original `200`, so the re-read would be wrong. Keys live 48 hours, so storing the body is
  cheap. SSE streams (the coach) store only their status. **A key still `in_progress` after 5
  minutes** belonged to a request whose process died, and the next retry of the same request
  takes it over.
- **`INVALID_CLIENT_ID` is a shared path parameter, `ClientId` (M2).** The first routes that
  take phone-created ids (meals, M3) use it. M2 tests it on a probe route (API-6).

- **A password reset also clears that email's login rate-limit bucket (found by the M2 tests,
  2026-11-02).** §4.3 says a reset clears the account lock, but the per-email bucket (5 per
  15 minutes) kept the user out for up to 15 more minutes after proving they own the
  mailbox. A successful reset now sets that bucket's count to 0. The per-IP bucket stays.

None were open when this file was written. Every choice above follows from `00` §4/§17 and
`01`. New questions found while building go here first, before any code.

---

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why do you need both IDs from the phone and idempotency keys?"**
A: They solve different problems. A phone-created ID guarantees there's only one meal X.
An idempotency key guarantees that a retry gets *the same answer* as the first attempt.
Without it, a retried create after a lost response would get a confusing `409`, and a
retried chat message would be answered (and charged) twice.

**Q: "Why stream chat with SSE instead of WebSockets?"**
A: The conversation is one request followed by one streamed reply, and SSE is exactly
that over plain HTTP. It passes through every proxy and load balancer, works with
`expo/fetch`, and needs no connection state on the server. WebSockets would add a stateful
connection layer for a feature that doesn't need two-way streaming.

**Q: "Why does a used-up quota still return a recognition result?"**
A: Because the core feature, logging food, must never be blocked by the upgrade system
(`00 §6`). Our own model costs us nothing to run, so the user always gets its answer. Only
the paid Claude fallback is limited.

**Q: "Why are long operations jobs instead of just waiting for the response?"**
A: A Pro plan takes up to 90 seconds. Holding an HTTP request open that long breaks on
mobile networks and ties up server workers. A job survives app restarts and network
switches, and the app can pick up the result at any time (A4).

**Q: "How do you stop someone testing which emails have accounts?"**
A: Login responses are identical for wrong passwords and unknown emails, timing is
equalised with a dummy hash, and the throttling triggers after the same number of attempts
either way. Signup does reveal that an email is taken. That's an accepted trade-off, and
it's rate-limited (§4.3).

**Q: "Why not let the app compute the day's totals? It already has the meals."**
A: Two phones, offline edits and retries would each compute something slightly different.
The server is the only place with all the data and with the locks that keep the totals
right (`01 §15.1`). The app shows what the server says (A1).

## COMMON MISTAKES

- **Logging the user out on any 401.** Only the refresh errors log out; `TOKEN_EXPIRED`
  means "refresh and retry" (§4.8).
- **Creating a new idempotency key for each retry.** That turns retries into duplicate
  operations. Use one key per operation (§7.3).
- **Showing a `RATE_LIMITED` error as if it were a paywall,** or showing
  `QUOTA_EXHAUSTED` as a plain error. They're different things (§8).
- **Failing a recognition because the quota ran out, or because a depth map was bad.**
  Both degrade gracefully (§5.5).
- **Accepting `user_id`, `tier`, calories or totals from the client.** Strict models
  reject unknown fields (§12.2).
- **Returning `403` for another user's resource.** It tells the caller the ID exists. Use
  `404`.
- **Using `OFFSET` for pagination** (§6).
- **Calling Claude inside the request's database transaction** (`01 §15.3`). The chat
  endpoint commits tx1 before streaming.
- **Hard-coding prices in the app or the server.** Prices come from the stores through
  RevenueCat (§5.13).
- **Trusting the app's photo checks.** The server repeats the pose and nudity checks on
  every body photo (§5.12).
- **Writing request bodies of health endpoints to logs or Sentry** (§12.2).
- **Editing `src/types/api.ts` by hand.** It's generated now (§10).
