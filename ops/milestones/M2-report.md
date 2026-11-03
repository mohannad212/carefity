# M2 report: identity and accounts

**Closed locally:** 2026-11-02 · **PRs:** #11–#16, stacked on M1's #7–#10 · **Gates:** `M2-GATES.md`

Done when (prd/15 M2): API-1 to API-6, API-12, API-14, DB-4, DB-5, PR-3 — all pass locally.
CI on the PRs is pending (G7).

Built: the /v1 envelope and middleware, email/password auth (Argon2id, PyJWT with key
rotation, rotating refresh families, expiring lockout, shared rate limits), Apple/Google
sign-in with safe linking and encrypted Apple tokens, /me, devices, consents, account
deletion with the worker loop and file sweeper, idempotency, the per-user limit, body-free
access logs, and the committed OpenAPI contract with an oasdiff CI job.

Spec fixes found by tests (recorded in prd/01 and prd/02): a reset now clears the email
login bucket; push tokens move through an owner function; the worker claims only handled
job kinds; idempotent replays store bodies (≤64 KB) and take over abandoned keys.
