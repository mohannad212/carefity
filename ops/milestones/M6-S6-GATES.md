# Gates: M6 S6, onboarding and screening (backend)

OWNS: backend/app/coach/onboarding.py, backend/app/coach/screening.py, backend/app/coach/prompts/onboarding_system_v1.md, backend/app/coach/service.py, backend/app/coach/prompt.py, backend/app/coach/epochs.py, backend/app/coach/tools/base.py, backend/app/api/v1/onboarding.py, backend/app/api/v1/profile.py, backend/app/api/v1/app.py, backend/content/screenings/**, backend/tests/coach/test_screening.py, backend/tests/coach/test_onboarding.py, backend/tests/api/test_onboarding.py, backend/tests/api/test_screenings.py, ops/milestones/M6-S6-GATES.md

Scope: `M6-plan.md` S6, `prd/05 §9`, `prd/02 §5.3-§5.4`, `prd/01 §4.2`. Decision 1 applies: the PAR-Q+ file holds the instrument's structure and scoring with placeholder wording and `licence_checked: false`, the eating-disorder screen's wording is unreviewed (`reviewed_by: null`), and production refuses both. Every model call is stubbed (decision 2). The backend CHECKs need Postgres, as in `M6-S5-GATES.md`.

- [ ] G1: screening content and scoring (`coach/screening.py`) - both files load with their version, questions and result messages; production refuses an unchecked or unreviewed file; PAR-Q+ is `clear` with every answer "no" and `refer` with any "yes"; the ED screen is positive (`restricted`) at 2 or more "yes" answers; a missing, extra or non-boolean answer is a validation error
  CHECK: .venv/bin/pytest -q -p no:warnings tests/coach/test_screening.py && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [ ] G2: `POST /v1/me/screenings` on Postgres - stores the answers exactly with result and flags and answers `201 {result, flags, restrictions, message, resources_url}`; a positive ED screen adds `no_weight_loss_targets` and `no_calorie_nudges` to an existing profile in the same transaction; an unknown instrument version is a `422`; `PUT/DELETE /v1/me/food-exclusions/{id}` upsert and remove (`GET` lists them)
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_screenings.py && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [ ] G3: the onboarding chat on Postgres - `POST /v1/onboarding/messages` runs in epoch 0 with its own prompt and its one tool `update_profile_draft`; each call streams a `profile_draft` event `{profile, missing}` with the draft merged so far; it spends `onboarding_message` (not `coach_message`); the 31st user message is refused; it's refused once onboarding is complete; the coach's first message afterwards opens epoch 1; `GET /v1/onboarding` returns the draft, what's missing and the messages used
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_onboarding.py -k "chat" && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

- [ ] G4: `POST /v1/onboarding/complete` on Postgres - without both screenings it's `409 CONFIRMATION_REQUIRED` (`confirm_field: "screenings"`) and writes nothing; with them it writes the profile (with the screenings' and any safety event's restrictions, and `onboarding_completed_at`), the injuries, the food exclusions, the first weight and the first calorie target in one transaction and queues the first plan (free: a `starter` draft; Pro with personalisation on: the personalise job); a second call is refused
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_onboarding.py -k "complete" && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend

- [ ] G5: nothing else broke - the whole backend suite, ruff, black and mypy pass
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: backend

## Handoffs (need the owner; never faked)

- [ ] G6 ABANDON: the official PAR-Q+ wording under its terms of use - needs the lawyer's licence check (`12 §5`); until then the questions are placeholders and production refuses the file.
- [ ] G7 ABANDON: the eating-disorder screen's wording - needs the clinician's review (`12 §8`).
- [ ] G8 ABANDON: the onboarding conversation's quality on a real model - needs an Anthropic key; it joins the S8 evaluation suite (`05 §12`, onboarding category).
