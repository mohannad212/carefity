# Coach evaluation reports

One pair per run of `python -m app.coach.evals.run` (prd/05 §12.4):

- `<date>.md` / `<date>.json`: the full suite (AI-2), weekly and before any model, prompt or
  tool change;
- `<date>-safety.md` / `<date>-safety.json`: the safety subset (AI-1), on pull requests that
  touch the coach or its safety content.

The `.json` file's `summary` is what the next run compares with (the average judge score may
drop at most 0.2; the cost per scenario may move at most ±25 %). CI uploads each run's
reports as an artifact; commit a release's full-suite pair here so it becomes the baseline.

No run has happened yet: the suite needs the `ANTHROPIC_API_KEY` secret (M6 decision 2).
