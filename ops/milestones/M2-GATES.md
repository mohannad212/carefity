# Gates: M2 identity and accounts

Evidence is manual: unlazy's checker is blocked by auto mode, so each command was run
directly and its real exit code read (Postgres 17.11, macOS).

- [x] G1: API-1 (envelope), API-12 (426) — tests/api/test_v1_foundations.py, 22 passed
- [x] G2: API-2, API-3 (lockout, equal timing ±20%, control 0.14x), API-14 (limits shared across two instances) — tests/api/test_auth.py, 29 passed
- [x] G3: API-4 (Apple/Google, linking, nonce control) — tests/api/test_oauth.py, 16 passed
- [x] G4: DB-4 (every user-owned table empty, files queued; 0.23 s on the volume seed, budget 5 s), DB-5 (from M1) — test_deletion.py 10 passed + volume suite 47 passed
- [x] G5: API-5, API-6, PR-3, OpenAPI current — tests/api/test_requests.py, 16 passed
- [x] G6: whole backend: ruff 0, black 0, mypy clean, 947 passed + 47 volume
- [ ] G7: CI green on PRs #11–#16 — pending their runs

HANDOFF (need the owner, not faked):
- Real Apple/Google audiences, Apple team id, key id and .p8 key (prd/15 O3/O4/O6).
- The 100,000-entry common-password list download (needs approval).
- Email sending (Resend) — M8; verification/reset jobs wait queued.
- R2 storage client for the file sweeper — M3 (O6).
- API-6 on real phone-created-id routes — M3 (meals).
