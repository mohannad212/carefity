# Gates: M6 S7, batch reviews and check-ins

OWNS: backend/app/coach/batches.py, backend/app/coach/reviews.py, backend/app/coach/prompts/review_weekly_v1.md, backend/app/coach/prompts/review_block_v1.md, backend/app/coach/prompts/checkin_v1.md, backend/content/notifications/**, backend/alembic/versions/0011_coach_batches.py, backend/app/engine/weekly_job.py, backend/app/engine/blocks.py, backend/app/jobs.py, backend/scripts/run_weekly_review.py, backend/scripts/run_block_reviews.py, backend/scripts/run_checkin_batch.py, render.yaml, backend/tests/coach/test_batches.py, backend/tests/api/test_coach_reviews.py, ops/milestones/M6-S7-GATES.md

Scope: `M6-plan.md` S7, `prd/05 §10` (C15), `prd/10 §3` (N7, the check-in text), `prd/06 §6` and `§10` (the block). Decision 2 applies: no Anthropic key, so every batch runs against a scripted fake client that returns results out of order, with errors and expiries. The backend CHECKs need Postgres, as in `M6-S6-GATES.md`.

Design (to defend):
- **Template first, AI upgrades it.** The Sunday job writes every review from the template, as before; for Pro the batch's text replaces it only while it's still the template and not undone. A batch that fails, expires or never comes back leaves a delivered review. The check-in works the same way: the nightly run schedules the template check-in at once, and the AI text upgrades that row.
- **`custom_id` is `<kind>_<user_id>_<period>`**, not `kind:user:period`: the Batches API only accepts `[a-zA-Z0-9_-]{1,64}`.
- **What was submitted is read from `ops.job`**: each submission queues a `coach.collect_batch` job whose payload lists its `custom_ids`. A re-run skips an id that's already in one, and the collect job re-queues itself until the batch ends or its 24 hours run out.
- **The model can't add numbers to a review**: every number in the AI text has to be one the metrics or the engine's changes contain, and the text passes the output guard; anything else falls back.

- [ ] G1: batch plumbing (`coach/batches.py`, unit) - `custom_id` round-trips and fits the API's pattern for every kind; results are matched by `custom_id` whatever their order; an unknown or malformed id is ignored and counted; the real client's request shape (betas lifted to the batch, params per item) is what the SDK takes
  CHECK: .venv/bin/pytest -q -p no:warnings tests/coach/test_batches.py && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [ ] G2: the Pro weekly review on Postgres - the Sunday run submits one item per Pro review (none for free); collecting writes `kind = 'ai'` and the model; results in reverse order land on the right users; collecting the same results twice, or a second batch with the same ids, writes nothing twice; an errored, expired, refused, guard-failing or invented-number item keeps the template; a review undone before its result arrives keeps the template
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_reviews.py -k "weekly" && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [ ] G3: FR-C7 simulation on Postgres - 200 users (a quarter of them Pro) in 14 time zones from UTC-8 to UTC+13 go through Sunday 22:00 UTC, the batch ending an hour later with every tenth Pro item failing, and the collect: every Pro item that succeeded is AI text and every failed one the template; every user whose Monday 08:00 local is after the run has a review in place by then, and the AI text too where it's after the batch ends; the only late users are in UTC+10 and east (Sydney, Auckland), which the run measures and prints (finding F1 below)
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_reviews.py -k "simulation" && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

- [ ] G4: the 4-week block review on Postgres - two local days before `ends_on` a Pro user's next block goes into an Opus batch item (a free user's doesn't); a valid choice is saved as the next block's personalised draft with its rationale and activated at block end instead of the deterministic one; a choice outside the option space, an error or an expiry saves nothing and the block rolls over deterministically; a second run or a duplicate result saves one draft
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_reviews.py -k "block" && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend

- [ ] G5: the check-in text on Postgres - the nightly run schedules one `coach_checkin` for tomorrow at the preferred time (default 08:30, moved out of quiet hours) for each Pro user with `push_coach` consent and none already that day, and submits one Haiku item; a valid result upgrades the row to `is_ai` with its title and body; a body over 110 characters, a title over 40, a digit next to a body word or a guard match keeps the template; free users, users without the consent and users with a chat-scheduled check-in that day get nothing new; a second run adds nothing
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_reviews.py -k "checkin" && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: backend

- [ ] G6: nothing else broke - the whole backend suite, ruff, black and mypy pass, and the migration goes up and down
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: backend

## Findings

- **F1: a Sunday 22:00 UTC run is too late for UTC+10 and east.** There it's already Monday 08:00-11:00, so FR-C7 (by Monday 08:00 local) can't hold for Sydney (summer), Auckland and the Pacific, whatever the batch does: 28 of the simulation's 200 users. The fix is the owner's call because it changes M5's weekly job and the spec's schedule: run the weekly job hourly and take each user once their local time passes Sunday 21:00 (one batch per hour). Not changed in S7.

## Handoffs (need the owner; never faked)

- [ ] G7 ABANDON: the review and check-in text quality on the real models, and a real batch's turnaround - needs an Anthropic key; joins the S8 evaluation suite.
- [ ] G8 ABANDON: FR-C7 and FR-M3 on staging (99 % delivered by Monday 08:00 local; check-ins at the preferred time ±5 minutes) - needs staging (O6) and the M8 notification sender.
