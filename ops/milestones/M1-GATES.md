# Gates: M1 database baseline

The ledger follows the unlazy format. unlazy's `gate-check.mjs` is not approved to run on this
machine (auto mode blocks it as external code), so each CHECK was run directly and its real
exit code read. EVIDENCE is marked `manual`.

- [x] G1: the DB suites DB-1 to DB-3, DB-5 to DB-11, DB-13, DB-15 and DB-16 pass on Postgres 17
  CHECK: cd backend && TEST_DATABASE_URL=$TEST_DATABASE_URL .venv/bin/pytest -q tests/db && echo DB OK
  EXPECT: DB OK
  EVIDENCE: manual, 314 passed (46 volume tests skipped without VOLUME_TESTS) on Postgres 17.11, macOS. Per suite: DB-1 102 parametrised bad rows across 9 domains, DB-2 97, DB-6 3, DB-7 2, DB-8 2 (one is a deadlocking control), DB-9 4, DB-10 1, DB-11 2, DB-13 4, DB-15 2 (one control), DB-16 2 (one control)

- [x] G2: DB-12, every named query Q1-Q35 has an indexed plan within budget on the volume seed
  CHECK: cd backend && VOLUME_TESTS=1 TEST_DATABASE_URL=$TEST_DATABASE_URL .venv/bin/pytest -q tests/db/test_explain_plans.py && echo PLANS OK
  EXPECT: PLANS OK
  EVIDENCE: manual, 46 passed: 45 statements (Q1-Q35), the missing-index control, the sample coverage check and DB-14. All statements but Q20 under 3 ms; Q20 8.5 ms (budget 30 ms, see prd/01 Resolved questions)

- [x] G3: DB-14, migrations go up, down and up on an empty and on a seeded database, and squawk is clean
  CHECK: cd backend && PATH=$PWD/.venv/bin:$PATH scripts/squawk_migrations.sh && echo SQUAWK OK
  EXPECT: SQUAWK OK
  EVIDENCE: manual, squawk "Found 0 issues"; up/down/up on empty (identical snapshot) and seeded (test_db14_migrations_go_down_and_up_on_the_seeded_database) both passed

- [x] G4: the whole backend passes lint, format, types and tests
  CHECK: cd backend && .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app && .venv/bin/pytest -q && echo ALL OK
  EXPECT: ALL OK
  EVIDENCE: manual, ruff 0, black 0, mypy "no issues in 70 source files", pytest 842 passed + 46 skipped

- [ ] G5: CI is green on every M1 pull request (manual)
  EVIDENCE: pending, #2-#6 merged green; #7, #8, #9 and the S9 PR await their runs

ABANDON: none
DEFERRED (by the spec, not by choice): DB-4 (account deletion end to end within 5 s on the volume seed) is an M2 gate, because the deletion job is M2 work (prd/15 M1 "Done when").
