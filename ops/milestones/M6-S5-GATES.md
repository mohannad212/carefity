# Gates: M6 S5, memory and epoch rollover

OWNS: backend/app/coach/memory.py, backend/app/coach/summary.py, backend/app/coach/prompts/summary_v1.md, backend/app/coach/epochs.py, backend/app/coach/model.py, backend/app/coach/service.py, backend/app/coach/tools/writes.py, backend/app/jobs.py, backend/tests/coach/test_summary.py, backend/tests/coach/test_epochs.py, backend/tests/api/test_coach_memory.py, ops/milestones/M6-S5-GATES.md

Scope: `M6-plan.md` S5, `prd/05 §4.2` point 5 (the prefix-mismatch self-heal), `§4.5` (rollover) and `§7` (memory); FR-C3 (`05 §17`). Every model call is stubbed (decision 2: no key in CI). The backend CHECKs need Postgres; the URL is the owner's local one, as in `M6-S4-GATES.md`.

- [ ] G1: §7, on Postgres - one place saves a fact (`coach/memory.py`), used by the `remember` tool and by extraction: at most 50 active, each under 500 characters, the oldest `other` superseded first (and `memory_full` when there's no `other`), a near-duplicate (trigram similarity ≥ 0.8 with an active fact) is dropped and the existing fact is returned
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_memory.py -k "fact" && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [ ] G2: §4.5 `coach.summarise_epoch`, stubbed model - the request uses structured output `{summary, new_memory_facts[], open_threads[]}` on the summary route with thinking off; a summary over 600 tokens is cut; at most 5 facts are kept; a fact marked sensitive is dropped unless the user asked for it to be remembered; an unusable answer is retried once, then a rules-built summary is written instead
  CHECK: .venv/bin/pytest -q -p no:warnings tests/coach/test_summary.py && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [ ] G3: §4.5 on Postgres - past 11,000 per-user tokens the reply queues one `coach.summarise_epoch` job (deduplicated); the job writes the summary, the facts and `ops.ai_usage_event`, and a re-run (at-least-once delivery) writes nothing twice; past 14,000 tokens the next message opens epoch n+1 whose snapshot carries the summary; if the summary isn't ready the old epoch continues for that message and rolls over on the next; a changed `prompt_version` rolls over at once with a rules-built summary
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_memory.py -k "summary or rollover" && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

- [ ] G4: FR-C3 on Postgres - facts and constraints (injuries, exclusions) survive a rollover into the new snapshot; a fact saved in one message shows in the next message's context; the user can list and delete facts; clearing the chat keeps facts and constraints and says how many
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_memory.py -k "frc3" && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend

- [ ] G5: §4.2.5 on Postgres - a `400` saying the thinking block "is bound to a different conversation" logs an alert, opens a new epoch from a summary and retries once; the reply is saved in the new epoch; a second mismatch ends as `COACH_UNAVAILABLE` with the unit refunded; any other `400` is not treated as a mismatch
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_memory.py -k "mismatch" && .venv/bin/pytest -q -p no:warnings tests/coach/test_epochs.py && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: backend

- [ ] G6: nothing else broke - the whole backend suite, ruff, black and mypy pass
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: backend

## Handoffs (need the owner; never faked)

- [ ] G7 ABANDON: the summary's quality and the sensitive-category rule on a real Haiku - needs an Anthropic key; it joins the S8 evaluation suite (`05 §12`, the memory category).
