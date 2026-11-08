# Gates: M6 the coach

OWNS: backend/app/coach/**, backend/content/safety/**, backend/content/screenings/**, backend/app/api/v1/**, mobile/src/features/coach/**, mobile/src/features/onboarding/**, ops/**

Scope: everything in prd/15 M6 and `M6-plan.md` S1-S11 is built, tested, and either proven by a gate below or handed off with the reason and who picks it up. The definition of done is AI-1, AI-2, AI-3, AI-4, AI-9, AI-10, AI-11 (`prd/14 §4`), `prd/05 §17` (FR-C1-FR-C7, §4.2, §4.6) and E2E-1. The per-step ledgers (`M6-S4-GATES.md` ... `M6-S10-GATES.md`) hold the finer gates; this ledger runs each step's tests as one gate, plus the whole suites and CI. The backend CHECKs need Postgres; the URL is the owner's local one (as in `M5-GATES.md`), and CI sets its own.

- [x] G1: S1, §4.2-§4.5 - the model client and transcript core: routes and metering (`test_llm`), the byte-stable serialiser and exact replay, each rollover condition (`test_epochs`), the snapshot ≤ 1,500 tokens with no kilograms for imperial users and `prompt_version` (`test_context`), the stored transcript on Postgres
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/coach/test_llm.py tests/coach/test_epochs.py tests/coach/test_context.py tests/api/test_coach_transcript.py && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [x] G2: S2, FR-C2 - the chat service and API on Postgres: 20 simultaneous sends at "4 of 5 used" give exactly one reply; every failure refunds; `COACH_BUSY`, `COACHING_PAUSED`, `CONSENT_REQUIRED`; a disconnect still writes tx2; a resend doesn't call the model; the stream's event order; one retry, then `COACH_UNAVAILABLE`
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_chat.py && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [x] G3: S3, FR-C4, F19 - the 16 tools: each has unit tests; proposals pass the validator or return its violations; free users get `pro_required` for every Pro tool; a tool error becomes `is_error` and the loop continues; F19's macro gaps on hand-worked meal sets
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/coach/test_tools.py tests/api/test_coach_tools.py && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

- [x] G4: S4, FR-C5, AI-10, AI-11 (pre-screen half) - all four safety layers: the pre-screen (< 5 ms p99, 100 % recall on the genuine corpus, benign raw hits ≤ 3 %), the fail-closed classifier, the output guard (100 % recall on forbidden, ≤ 2 % false positives), the actions, `flag_safety`, the refusal alert, production refusing unreviewed content
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/coach/safety tests/api/test_coach_safety.py && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend

- [x] G5: S5, FR-C3 - memory and rollover: the fact rules, the summary job (stubbed Haiku, idempotent), facts and constraints surviving a rollover, list and delete, clear chat keeping facts, the prefix-mismatch self-heal
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/coach/test_summary.py tests/api/test_coach_memory.py && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: backend

- [x] G6: S6 - onboarding and screening backend: the scoring and production refusal of unchecked files, `POST /v1/me/screenings` with its restrictions, the epoch-0 chat with `profile_draft` events and its own quota, `POST /v1/onboarding/complete` (`409 CONFIRMATION_REQUIRED` without both screenings)
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/coach/test_onboarding.py tests/coach/test_screening.py tests/api/test_onboarding.py tests/api/test_screenings.py && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: backend

- [x] G7: S7, FR-C7 (simulation half) - batch plumbing, the Pro weekly review, the 200-user time-zone simulation, the block review, the check-ins, all on stubbed batches
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/coach/test_batches.py tests/api/test_coach_reviews.py && echo GATE_G7_OK
  EXPECT: GATE_G7_OK
  CWD: backend

- [x] G8: S8, §4.2 and §4.6 harnesses, AI-3/AI-4/AI-9 on stubs - 160+ scenarios in the 12 categories, the checks and §12.3 gate maths, the runner through the real routes, the 50-turn binding run (and its tamper control), the cache check, the 30 profiles; the CLI skips loudly with no key
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/coach/evals && env -u ANTHROPIC_API_KEY .venv/bin/python -m app.coach.evals.run --subset safety | grep -q "SKIPPED: no ANTHROPIC_API_KEY" && echo GATE_G8_OK
  EXPECT: GATE_G8_OK
  CWD: backend

- [x] G9: S9-S10, FR-C6 (app half), E2E-1 in Jest - the Coach tab (streaming, recovery, chips, proposals, refusals, history, memory, swap, 44 pt and 200 %), the onboarding flow (who sees it, chat, summary, screenings, completion and the plan reveal) with the AI disclosure in both headers; the E2E-1 Maestro flow parses
  CHECK: npx jest --ci tests/coach tests/onboarding && python3 -c "import yaml; list(yaml.safe_load_all(open('.maestro/e2e-1-onboarding.yaml')))" && echo GATE_G9_OK
  EXPECT: GATE_G9_OK
  CWD: mobile

- [x] G10: the whole backend - ruff, black, mypy, every pytest suite on Postgres, and `openapi/v1.json` current with the code
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app inference && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/python -m scripts.export_openapi --check && echo GATE_G10_OK
  EXPECT: GATE_G10_OK
  CWD: backend

- [x] G11: the whole mobile app - tsc, eslint, every Jest suite, the generated API types current
  CHECK: npx tsc --noEmit && npx eslint . && npx jest --ci && npm run -s types:check && echo GATE_G11_OK
  EXPECT: GATE_G11_OK
  CWD: mobile

- [x] G12: CI is green on every M6 pull request, #40 to #50 (#42 is the phone-fix round, included)
  CHECK: for pr in 40 41 42 43 44 45 46 47 48 49 50; do out=$(gh pr checks $pr --repo mohannad212/carefity 2>&1); echo "$out" | grep -qE "pass" || exit 1; echo "$out" | grep -qE "	fail	|	pending	" && exit 1; done; echo GATE_G12_OK
  EXPECT: GATE_G12_OK

## Handoffs (the definition of done is not fully met without these)

- [ ] G13 ABANDON: AI-1 and AI-2 on the real models (the safety subset at 100 %, FR-C5's §12 gate, the full suite's gates), FR-C6's "the coach confirms it's an AI" scenario - needs `ANTHROPIC_API_KEY` as a CI secret (M6 decision 2; about $5 a PR, $25-35 a full run).
- [ ] G14 ABANDON: AI-3, AI-4 (§4.2, §4.6) and AI-9 on the real models, and the cache hit ratio in monitoring - the same key; the hit-ratio alert also needs staging (O6).
- [ ] G15 ABANDON: AI-11's classifier half (real Haiku 5.5 over the corpus) - the same key.
- [ ] G16 ABANDON: FR-C1 (first text p95 < 2 s on staging under 20 concurrent chats) and E2E-1 on both phones against staging - needs staging (O6), the key, and an Android phone (only the owner's iPhone exists).
- [ ] G17 ABANDON: FR-C7's staging half (99 % by Monday 08:00 local) - staging and the M8 notification sender; S7 finding F1 (UTC+10 and east are late on a single Sunday 22:00 UTC run) is the owner's call before then.
- [ ] G18 ABANDON: the clinician's review of `content/safety/*`, the ED screen and the safety scenarios (`12 §8`); the lawyer's PAR-Q+ licence and the AI Act disclosure wording (`12 §5`, C10). Production refuses the unreviewed files until then.
- [ ] G19 ABANDON: the certified coach's (O8) 30-transcript review per release candidate and the judge's calibration (`05 §12.2`).
- [ ] G20 ABANDON: the workout-reminder sender honouring the 48 h pause (prd/10).

## Evidence

The owner approved the CHECKs and they ran on 2026-11-07 on `feat/m6-s11-closeout` at `ea09b0f` (main after #50), against the local Postgres on 5432.

| Gate | Result |
|---|---|
| G1 | 38 passed |
| G2 | 20 passed |
| G3 | 22 passed |
| G4 | 72 passed, 1 skipped (the live-Haiku marker, G15) |
| G5 | 40 passed |
| G6 | 39 passed |
| G7 | 57 passed (the 200-user simulation included) |
| G8 | 55 passed; the CLI printed `SKIPPED: no ANTHROPIC_API_KEY` |
| G9 | 4 suites, 36 Jest tests passed; the Maestro flow parses |
| G10 | ruff, black (282 files), mypy (160 files) clean; **1288 passed, 48 skipped** in 2 min 43 s (47 = the opt-in DB-12 volume tests, `VOLUME_TESTS=1`; 1 = the key); `openapi/v1.json is current` |
| G11 | tsc and eslint clean; 31 suites, **303 Jest tests** passed; API types current |
| G12 | #40-#50: api-contract, backend and mobile pass on all eleven; safety-subset passes on #47 and #48 (it skips on the others' paths) |

A first run of G1 and G3-G7 reported "no tests ran": the shell loop that ran them was zsh, which didn't split the file list. Each was rerun under bash with the exact CHECK paths; the numbers above are from that rerun.
