# Gates: M7 S3 InBody evaluation (AI-8)

OWNS: backend/scripts/eval_inbody.py, backend/app/body/inbody/service.py, backend/tests/test_eval_inbody.py, training/reports/inbody/**, ops/milestones/M7-S3-GATES.md

Scope: the AI-8 harness (`prd/07 §2.5`, `prd/14` AI-8): the test-set and ground-truth format, reconciling the two typed entries, the scorer and its four gates, the report. The real run is a handoff (the key and the owner's 60 + 20 sheets).

Outside the script: `service.run_job`'s "read the sheet, then the rules" part is now `service.assess()` (plus `service.unreadable()`), a pure function the job and the evaluation both call, so the score is of exactly what users get. No behaviour change; the S2 tests pass unchanged.

Design choices to defend:
- **Exact match is numeric equality with the printed number**, not rounding to its precision: `72.40` = `72.4`, but `72.43` for a printed `72.4` is a made-up digit and wrong. The unit has to match too, except `%`, level, score and ratio, where `null` and the kind's own unit are the same.
- **What's scored:** the 10 numbers, the 10 segmental numbers and the test date, wherever the sheet prints one or the model returns one. An invented value is an error like a missed one.
- **Caught means the real pipeline sends the field to review** (`fields_needing_review` after `assess`), run with no app weight (I9 off) and the eval's date as today. **Segmental numbers have no rule, so a wrong one is never caught**, and the caught gate counts them (the spec says "the wrong fields"). If the model misreads segmental values, AI-8 fails on this gate: that's the honest reading, and the fix is a rule or I10 on segmental values, not a narrower gate. The report shows the per-field split so this is visible.
- **A failed sheet** (error or timeout after the job's 3 attempts, a refusal, `is_inbody_report: false`, no weight) counts every printed field as wrong but caught: the user is told and gets the manual form. It hurts exact match, never the caught rate; the rejected real sheets are listed.
- **A negative is recognised** by a refusal or `is_inbody_report: false`. An error isn't.
- **No data never passes:** a set without hard cases or negatives can't pass AI-8. Gates are compared as fractions, so 291/300 passes 97 % exactly.
- **The committed report has no sheet values** (rates, counts, sheet ids, field names); the value-level detail goes to `details-<date>.md` in the set folder, which is gitignored with the set (`training/data/`).
- **Reconciling:** the typists' entries must agree number-for-number (`83.70` and `83.7` agree); a disagreement is written as `{"conflict": [a, b]}` for a third person to resolve against the sheet, and `run` refuses until none is left. An existing truth file is never overwritten without `--force`, so a resolution survives a re-run.
- **Exit codes:** 0 pass (or skip), 2 the gates fail, 1 a malformed set.

- [x] G1: the scorer and the gate maths on synthetic ground truth - exact match to the printed precision (a made-up extra digit is wrong, `72.40` = `72.4`), the unit must match, a missed and an invented value are wrong, clear vs hard split, caught = the field is in `fields_needing_review` after the real `normalise` + `check` + date reading, a failed or refused call on a real sheet counts its fields wrong but caught, the negatives (100 %), each gate's boundary (97 / 90 / 95 / 100 % pass exactly at the line, fail just under)
  CHECK: .venv/bin/pytest -q -p no:warnings tests/test_eval_inbody.py -k "not cli" && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [x] G2: the set format and the command line - reconciling two entries (agreed fields become truth, any disagreement is listed and blocks scoring until resolved), a malformed entry is refused with its file named, the template is a valid empty entry, and the script skips loudly (`SKIPPED:` on stderr, exit 0, no report) with no key or no set; the report is written to `training/reports/inbody/<date>.md` with no values from the sheets in it
  CHECK: .venv/bin/pytest -q -p no:warnings tests/test_eval_inbody.py -k cli && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [x] G3: nothing else broke - ruff, black, mypy, the whole backend suite
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app inference scripts/eval_inbody.py && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

## Handoffs

- [ ] G4 ABANDON: the real AI-8 run - needs `ANTHROPIC_API_KEY` and the owner's 60 clear + 20 hard sheets and 20 negatives, consented, redacted and typed twice.

## Gate run (owner-approved, 2026-11-08)

The CHECKs ran as written at `a041930` (the merged S3 tip): G1 PASS (25 passed), G2 PASS (14 passed), G3 PASS (ruff, black and mypy clean; 1387 passed, 48 skipped). G3's pytest output was piped through `tail` for this run, which hides pytest's exit code, so the pass is read from pytest's own summary line (`1387 passed`, no failures), not from the echo.

## Evidence (development runs, 2026-11-08)

- G1 + G2: `tests/test_eval_inbody.py` 39 passed.
- **Negative controls**, each a one-line break in `scripts/eval_inbody.py`, restored afterwards (a real script file, not a bare `python3 -`):

  | Break | Caught by |
  |---|---|
  | A made-up extra digit accepted (rounding to the printed precision) | the precision test |
  | Every wrong field counted as caught | 7 tests |
  | Units ignored | the unit test |
  | A failed sheet's fields not caught | the failed-sheet test |
  | An error counted as a recognised negative | the negatives test |
  | Gates compared with `>` | 6 tests (the boundaries) |
  | Reconcile ignores a disagreement | the reconcile test |
  | A printed value leaks into the report | the report test (missed at first: it didn't check the score's own value; tightened, then caught) |
  | No retries | the retry test |

- G3: backend 1387 passed, 48 skipped (the opt-in volume tests and the live key); ruff, black and mypy clean. The S2 InBody tests (55) pass unchanged after the `assess()` refactor.
- `python -m scripts.eval_inbody run` here prints `SKIPPED: no ANTHROPIC_API_KEY; no InBody test set at .../training/data/inbody` and exits 0.
