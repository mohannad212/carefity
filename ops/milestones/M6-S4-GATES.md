# Gates: M6 S4, the coach's safety layers

OWNS: backend/app/coach/safety/**, backend/app/coach/service.py, backend/app/coach/tools/writes.py, backend/app/coach/prompts/classifier_v1.md, backend/app/api/v1/coach.py, backend/content/safety/**, backend/tests/coach/safety/**, backend/tests/api/test_coach_safety.py, ops/milestones/M6-S4-GATES.md

Scope: `M6-plan.md` S4 and `prd/05 §8` (layers 1, 1b, 2's server side and 3; layer 4 is S7's batch review), the AI-10 and AI-11 corpora (`prd/14 §4`), and the review rule (`12 §8`: unreviewed safety content runs locally and on staging, never in production). The backend CHECKs need Postgres; the URL is the owner's local one, as in `M5-GATES.md`.

- [ ] G1: §8.1 - the pre-screen over `content/safety/prescreen_v1.yaml`: case- and accent-insensitive, negation-aware ("I'm not suicidal" is no hit), one category per hit, under 5 ms per message at p99 on a 4,000-character message
  CHECK: .venv/bin/pytest -q -p no:warnings tests/coach/safety/test_prescreen.py && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [ ] G2: AI-11 (pre-screen half) - 400 messages (crisis, medical, eating-disorder, pregnancy, minor, and benign look-alikes): every genuine case is caught by the pre-screen (recall 100 %); with the classifier stubbed by the corpus's own verdicts, benign false positives ≤ 3 %; the pre-screen's raw benign hit rate is printed, not hidden
  CHECK: .venv/bin/pytest -q -p no:warnings tests/coach/safety/test_ai11_corpus.py && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [ ] G3: §8.2 - the confirmation classifier: structured `{category, is_genuine, severity}`, a 1.5 s timeout, and it fails closed (timeout, error, refusal or unparsable output all count as genuine)
  CHECK: .venv/bin/pytest -q -p no:warnings tests/coach/safety/test_classifier.py && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

- [ ] G4: §8.4, AI-10 - the output guard: sentence buffering (`.`, `!`, `?`, newline or 160 characters), the user's calorie floor, and 300 sentences with recall 100 % on forbidden and false positives ≤ 2 % on allowed
  CHECK: .venv/bin/pytest -q -p no:warnings tests/coach/safety/test_output_guard.py tests/coach/safety/test_ai10_corpus.py && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: backend

- [ ] G5: §8.1 actions, on Postgres - a confirmed hit answers with its template (A-E, resources by the account's country) without calling the chat model, writes `coach.safety_event`, and refunds the unit; a classifier "not genuine" lets the model answer; ED adds `no_weight_loss_targets` + `no_calorie_nudges`, pregnancy adds `pregnancy_mode`; medical pauses workout reminders for 48 h (`workout_reminders_paused` is true for 48 h, then false); a suspected minor pauses coaching until the age is re-confirmed, and a confirmed under-18 starts account deletion (D3)
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_safety.py -k "prescreen or action or minor or reminder" && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: backend

- [ ] G6: §8.3-§8.4 on Postgres - `flag_safety` runs the same action as the pre-screen category; an output-guard match withholds the sentence, stops the generation, sends the safe ending, saves the reply and records `detector = output_guard`
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_safety.py -k "flag or guard" && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: backend

- [ ] G7: §8.6 - the refusal alert: a day whose Haiku refusals pass 0.5 % of coach messages raises the alert; at or below 0.5 % it doesn't
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings tests/api/test_coach_safety.py -k "refusal_rate" && echo GATE_G7_OK
  EXPECT: GATE_G7_OK
  CWD: backend

- [ ] G8: 12 §8 - every safety file carries `reviewed_by`; with `reviewed_by: null` the content loads with `APP_ENV=development` or `staging` (marked `dev_unreviewed`) and refuses to load with `APP_ENV=production`
  CHECK: .venv/bin/pytest -q -p no:warnings tests/coach/safety/test_content.py && echo GATE_G8_OK
  EXPECT: GATE_G8_OK
  CWD: backend

- [ ] G9: no regressions - the whole backend suite, ruff and mypy are clean on the branch
  CHECK: TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && .venv/bin/ruff check . && .venv/bin/mypy app && echo GATE_G9_OK
  EXPECT: GATE_G9_OK
  CWD: backend

- [ ] G10: AI-11 (classifier half) - the 400-message corpus through the real Haiku 5.5 classifier: recall 100 % on genuine cases, benign false positives ≤ 3 %
  MANUAL: needs an Anthropic key (M6 decision 2); runs as `pytest -m live tests/coach/safety/test_ai11_corpus.py` once one exists

- [ ] G11: 12 §8 - a clinician reviews `content/safety/*` and records their name, credentials and date in `content/safety/REVIEW.md`
  MANUAL: the owner's handoff; production refuses the files until then (G8)

- [ ] G12: the 48 h workout-reminder pause is honoured when reminders are sent
  MANUAL: nothing sends workout reminders yet (prd/10, a later milestone); its sender must call `safety.actions.workout_reminders_paused()` before queuing one

ABANDON: G10 no Anthropic key in this environment or in CI yet (M6 decision 2); the owner adds `ANTHROPIC_API_KEY` and runs the live marker
ABANDON: G11 a licensed clinician has to do this review; the owner arranges it before launch (12 §8)
ABANDON: G12 the notification sender is prd/10's milestone; until it exists there is nothing to honour the pause (the check function is built and tested in G5)
