# M2 plan: identity and accounts

**Specs:** `prd/02 §3–§4, §5.1–§5.2, §7, §8, §9.2, §10, §12`; `prd/01 §11.1`; fixes **F1, F2, F21,
F22**. **Definition of done (`prd/15` M2):** API-1 to API-6, API-12, API-14, DB-4, DB-5 and PR-3
are green (`prd/14 §3–§4, §9`). DB-5 passed in M1.

## How the new API sits next to GP2's

- **The new API lives under `/v1`.** It runs on the Carefity schema (`app/db/`, `app/identity/`,
  `app/api/v1/`), with every transaction scoped by `set_request_user` and run as `app_api`.
- **GP2's routes stay under `/api/v1`** on their own models until M3 and M4 replace them, so
  their tests keep passing.
- **API tests live in `tests/api/`** and run against Postgres 17, like `tests/db/`.

## Steps

| # | Step | Tests |
|---|---|---|
| S1 | **Foundations.** The v1 error envelope with the §3.2 code catalogue and `request_id`; the database session (one transaction per request, role and row-level security set); security headers (`nosniff`, HSTS, `no-store`); the app-version check (`426`); `GET /ready` and `GET /v1/meta/config` | API-1 (envelope on every error), API-12 (426, and the exempt routes) |
| S2 | **Email and password auth.** Argon2id with rehash and the common-password check; PyJWT access tokens with `kid` rotation; refresh rotation and reuse detection (Q9); the expiring lockout with doubling; login, signup and reset rate limits (Q33); register (age gate, consents, entitlement, preferences), login, refresh, logout, logout-all, password forgot/reset, email verify/resend; reauth tokens | API-2, API-3 (lockout, equal timing within ±20%), API-14 (the login limits shared across instances) |
| S3 | **Apple and Google sign-in.** JWKS verification (cached, refetched on an unknown `kid`), `iss`/`aud`/`exp`/nonce checks, account linking only with both emails verified, Apple code exchange with AES-256-GCM storage of the refresh token | API-4 (valid and invalid tokens, nonce mismatch, the linking rules) with locally generated keys |
| S4 | **`/me`, devices, consents, deletion.** `GET`/`PATCH /me`; `PUT /me/devices/{id}` (the push token moves to the new user); `GET /me/consents` and `PUT /me/consents/{purpose}` (`CONFIRMATION_REQUIRED`); `DELETE /me` → the deletion job (Apple revoke, then the cascade, then object clean-up, anonymising AI usage) | DB-4 (a heavy user's deletion leaves 0 rows, and the clean-up queue holds their object keys, within 5 s on the volume seed) |
| S5 | **Idempotency, limits, logs, OpenAPI.** The `Idempotency-Key` algorithm (§7.2); in-memory per-user token buckets; no request or response bodies in logs for sensitive routes; `backend/openapi/v1.json` committed, with a CI check that it's current and `oasdiff breaking` | API-5, API-6 (`INVALID_CLIENT_ID`), PR-3, the OpenAPI freshness check |
| — | **Close-out** | `M2-GATES.md` and `M2-report.md` |

## Handoffs (need the owner; never faked)

- **Apple and Google credentials** (bundle IDs, client IDs, Apple key for the code exchange):
  the code is tested against locally generated keys and a mocked token endpoint.
- **The 100,000 most-common-passwords list:** downloading it needs the owner's approval. A
  short bundled list stands in until then.
- **Sending emails** (Resend, `prd/15` M8): M2 queues the verification and reset emails as
  jobs.
