# InBody extraction reports (AI-8)

`python -m scripts.eval_inbody run` (from `backend/`) writes `<date>.md` here: the four
`prd/07 §2.5` gates, the wrong fields per field and the ones not caught. Aggregates only; the
values stay with the test set in `training/data/inbody/` (gitignored). See the script's
docstring for the set format and `ops/milestones/M7-S3-GATES.md` for the scoring choices.

No report yet: the run needs `ANTHROPIC_API_KEY` and the owner's sheets.
