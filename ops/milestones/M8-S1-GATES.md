# Gates: M8 S1 entitlements from RevenueCat (FR-P2, server)

OWNS: backend/app/billing/**, backend/app/api/v1/billing.py, backend/app/api/v1/deps.py, backend/app/api/v1/app.py, backend/app/jobs.py, backend/app/config.py, backend/app/core/problems.py, backend/alembic/versions/0015_billing_refresh_and_retry.py, backend/openapi/v1.json, backend/tests/billing/**, backend/tests/api/test_billing.py, mobile/src/types/api.gen.ts, ops/milestones/M8-plan.md, ops/milestones/M8-S1-GATES.md

Scope: `prd/09 §4.1-§4.2`, `02 §5.13` (`/billing/refresh`, `/webhooks/revenuecat`), `02 §14`'s
entitlement cache, `01 §9.2`'s expiry backstop. Reconciliation and promo grants are S2; the app's
purchase flow is S8. **No RevenueCat project exists yet** (O3/O4): every test runs against a stub
REST client and payloads hand-built from RevenueCat's documented shapes (`tests/billing/fixtures.py`).

Found while planning (both existed before M8):
- **Nothing ever made a user Pro.** The entitlement row was created free at sign-up and only the
  coach evals changed it by hand; no webhook, refresh or reconciliation existed.
- **The per-request tier ignored `expires_at`.** `deps.current_user` read `tier` alone, so a missed
  expiry webhook would have kept Pro forever. It now lapses an hour after `expires_at` (Q6's rule).

- [x] G1: state derivation, unit - every row of `09 §4.2`'s table (none, trialing, active, grace with the grace expiry, billing_retry, refunded including a `CUSTOMER_SUPPORT` cancellation, expired), `will_renew`, the promotional lifetime grant with no subscription row; **500 random subscriber states always satisfy the entitlement CHECK and never give grace with free** (`09 §12.2`); the webhook secret compared exactly and refused when unconfigured; malformed bodies; the REST client's 5 attempts with 0.2 s doubling on timeouts, 429 and 5xx, no retry on 401; the 1-hour expiry backstop
  CHECK: .venv/bin/pytest -q -p no:warnings tests/billing && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [x] G2: webhook → inbox → processor on Postgres (`09 §12.1`) - a missing or wrong secret is `401` and stores nothing; a redelivered event is stored once; TEST and production-SANDBOX events are kept but never applied; a trial purchase is Pro `trialing` with the subscription row and the day-5 10:00-local reminder; trial → renewal → cancel → uncancel → product change → billing issue (grace, one notice) → expiry (billing_retry); an old event never overwrites a newer one; a refund ends Pro; a transfer recomputes both users and moves the subscription; an unknown user waits with backoff and is given up after 7 days, never after 20 attempts; RevenueCat down waits and gives up after 20; no key leaves events pending; billing notices at most one every 3 days
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_billing.py -k "not refresh" && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [x] G3: `POST /v1/billing/refresh` on Postgres (`02 §5.13`) - a buyer is Pro in one call and `/v1/me` sees it at once (the cache is cleared); RevenueCat down or unconfigured is `503 BILLING_PROVIDER_UNAVAILABLE` and changes nothing; 10 an hour, the 11th is `429`; signed-in only; it writes no subscription row
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_billing.py -k refresh && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

- [x] G4: the whole backend - ruff, black, mypy, every pytest suite on Postgres, `openapi/v1.json` current
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app inference scripts/eval_inbody.py scripts/eval_checkins.py && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/python -m scripts.export_openapi --check && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend

- [x] G5: the whole mobile app - tsc, eslint, every Jest suite, the generated API types current
  CHECK: npx tsc --noEmit && npx eslint . && npx jest --ci && npm run -s types:check && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: mobile

Handoffs:
- **Recorded RevenueCat payloads** (sandbox webhooks and subscriber answers for every event type)
  replace the hand-built fixtures once O3/O4 and the RevenueCat project exist; G1-G2 must pass
  unchanged. Owner.
- **The webhook URL and secret** in RevenueCat's dashboard (`https://api.<domain>/v1/webhooks/revenuecat`,
  32 random bytes as the Authorization value, `REVENUECAT_WEBHOOK_SECRET`) and `REVENUECAT_API_KEY`
  on staging. Needs O6 and O12. Owner.
