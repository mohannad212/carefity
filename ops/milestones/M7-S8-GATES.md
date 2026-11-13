# Gates: M7 S8 moderation and blur evaluation (`prd/07 §4.6`)

OWNS: backend/scripts/eval_checkins.py, backend/app/body/checkins/service.py, backend/tests/test_eval_checkins.py, training/reports/checkins/**, ops/milestones/M7-S8-GATES.md

Scope (`M7-plan.md` S8): the §4.6 harness. That means the set format, the false-rejection rate
that tunes `MODERATION_NSFW_MIN`, head-blur coverage and the "not identifiable" check by two
reviewers, the p95 processing time, and a synthetic timing harness. The real gates are a
handoff: the owner's 200 consenting sportswear photos, the inference service with its models,
and two reviewers.

Outside the script: `put_photo`'s processing steps (`prd/07 §4.3` steps 2-8: decode, EXIF
strip, the models, the pose check, moderation, the blur, the encodes) are now
`service.process()`. It's a function with no I/O of its own that both the route and the
evaluation call, so the evaluation scores and times exactly what users get, as S3 did with
`assess()`. There's no behaviour change: the check-in suites (127) pass unchanged.

Design choices to defend:
- **False rejection is moderation's own verdict** (score ≥ `MODERATION_NSFW_MIN`) on every
  photo, even one the pose check rejected first: the threshold is what's being tuned, and every
  photo in the set is legitimate by construction. Pose rejections are listed apart. They aren't
  moderation's error, but the capture flow shouldn't have let them through.
- **The threshold sweep** (0.50-0.95 in 0.05 steps) names the strictest value whose rate is
  within 2 %. Recording a tuned value in `content/body/moderation_v1.yaml`
  (`threshold_tuned_by`) is the owner's call after the real run.
- **Groups:** the rate split by clothing (the §4.6 range, a fixed list), skin tone, build and
  lighting. Any group of 10+ photos over 2 % is called out: §4.4's known limit is that the
  model's training data can't be checked, and this is how uneven rejection would show.
- **The blur gates need both reviewers:** a photo passes only when both say the head is blurred
  and both say it isn't identifiable. A disagreement fails it, and so does a photo either sheet
  leaves out. A missing sheet means every photo is unreviewed. Only kept front and side photos
  are reviewed: the back view has no face, and a rejected photo is never stored.
- **The automated pre-check** checks that each detected face and the head landmarks lie inside
  a blurred region. It's reported, never a gate: §4.6 says the check is manual. It catches a
  regression in `redact.regions` (a negative control below shows it does).
- **Time is `service.process` per photo with the real models.** Storage and the database
  aren't in it; p95 under real storage is the staging handoff, as in the plan.
- **No data never passes, and the set needs 200 photos** (§4.6). A 2 % rate over fewer photos
  says too little, so a smaller set can never pass.
- **The committed report has no per-photo score** (rates, counts, group splits, photo ids). The
  scores go to `details-<date>.md` in the set folder, which is gitignored with the photos
  (`training/data/`).
- **Exit codes:** 0 pass (or skip), 2 the gates fail, 1 a malformed set or review, or the
  inference service failing mid-run (no report from half a run).

- [x] G1: the scorer and the gate maths on a synthetic set - each photo goes through the real
  `service.process` (a scripted analyzer stands in for the models), false rejection at 2 %
  exactly passes and one more fails, moderation counted even after a pose rejection, the
  sweep and the strictest passing threshold, the group split and the uneven call-out, both
  reviewers required (one "identifiable", a disagreement, a missing row, a missing sheet each
  fail), the back view not reviewed, the review photos blurred with no EXIF, the pre-check
  catching an unblurred face, p95 at 4 s exactly passes and 4.001 s fails, 199 photos never
  pass, the timing harness
  CHECK: .venv/bin/pytest -q -p no:warnings tests/test_eval_checkins.py -k "not cli" && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: backend

- [x] G2: the set format and the command line - a malformed manifest (view, clothing, angle,
  no photo, a duplicate, a missing file) and a malformed review are refused with the file and
  line named; the template is the manifest's header; with no set or no inference service the
  script skips loudly (`SKIPPED:` on stderr, exit 0, no report); a failing service stops the
  run with no report; `run` writes `training/reports/checkins/<date>.md` with no photo's score
  in it, the blurred review photos and a blank review sheet, and passes once both sheets are
  in; `time` prints p50 and p95
  CHECK: .venv/bin/pytest -q -p no:warnings tests/test_eval_checkins.py -k cli && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: backend

- [x] G3: nothing else broke - ruff, black, mypy, the whole backend suite
  CHECK: .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app inference scripts/eval_inbody.py scripts/eval_checkins.py && TEST_DATABASE_URL=postgresql+psycopg://mohannadalhemsi@localhost:5432/postgres .venv/bin/pytest -q -p no:warnings && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: backend

## Handoffs

- [ ] G4 ABANDON: the real §4.6 run - needs the owner's 200 consenting sportswear photos
  (the §4.6 range of skin tones, builds, clothing and light), the inference service at
  `INFERENCE_URL` with the three body models loaded, and two reviewers filling in
  `review/review_a.csv` and `review/review_b.csv`. Then record the tuned threshold in
  `content/body/moderation_v1.yaml`.
- [ ] G5 ABANDON: p95 under real storage - staging (O6).

## Evidence (development runs, 2026-11-13)

- G1 + G2: `tests/test_eval_checkins.py` 24 passed.
- **Negative controls**, each a one-line break in `scripts/eval_checkins.py`, restored afterwards:

  | Break | Caught by |
  |---|---|
  | The 2 % gate compared with `<` | 2 tests (the boundary) |
  | Only moderation rejections the user saw counted (not after a pose rejection) | the pose-first test |
  | One reviewer enough for "head blurred" | the reviewers test |
  | An unreviewed photo counted as passing | 2 tests |
  | The 200-photo minimum ignored | 2 tests |
  | The pre-check always true | the unblurred-face test |
  | A wrongly rejected photo's score in the report | the report test (missed at first: the test only used scores under the threshold; tightened, then caught) |
  | The back view sent to the reviewers | 2 tests |
  | The p95 gate compared with `<` | the boundary test |
  | A report directory written after a failed run | the failing-service test |

- The timing harness with the stub analyzer on a 12-megapixel synthetic photo, on the owner's
  Mac: `StubBodyAnalyzer, 5 runs: p50 273 ms, p95 284 ms`. That's the pipeline's own cost
  without the models; the real figure needs G4.
- `python -m scripts.eval_checkins run` here prints `SKIPPED: no check-in test set at
  .../training/data/checkins (prd/07 §4.6; the owner's photos); the inference service isn't
  ready at http://localhost:8001` and exits 0.
- G3: ruff, black and mypy clean; backend 1371 + 24 passed with #64's two date fixes. Without
  #64, `main` has two failures that predate this step (see #64).
