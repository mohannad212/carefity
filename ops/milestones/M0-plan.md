# M0 plan: repository and CI

**Specs:** `prd/15 §1–§2, §4 M0`, `prd/11 §5.1` (backend part)
**Working agreement (`15 §9`):** one PR-sized step at a time (≤ ~400 changed lines). Each step:
design → implement → tests → owner runs and reviews → merge into `main`. Nothing is pushed
until the owner says so.

**Scope (owner, 2026-11-02):** anything that can wait goes to the milestone that first needs
it. The moved items are listed in `15` M0 and added to M1, M3, M4, M8 and M9.

## Definition of done

CI is green on a pull request into `main`.

## Steps

| # | Step | What changes | Proof |
|---|---|---|---|
| S1 | **Seed the repo from GP2** (S1b, changed 2026-11-02) | Copy every file GP2 tracks under `backend/`, `training/` and `mobile/` (193 files, ~7.6 MB), plus the root `.gitignore` and `.env.example`, with no git history. Nothing git-ignored comes along (weights, checkpoints, `node_modules`, `.venv`). The partner's files are included, and M4 redesigns the UI/UX. | `ruff`, `black --check`, `mypy` and `pytest` pass locally on the copy, and the file list matches GP2's tracked list |
| S2 | **Backend CI** (`11 §5.1`, step 1 only) | `.github/workflows/ci.yml` on pull requests into `main`: `ruff`, `black --check`, `mypy app` and `pytest`, on Python 3.11 with a pip cache | The workflow file parses, and the first PR (`feat/m0-ci`) goes green. **Pushing needs the owner's OK.** |

## Partner-touched files (tracked, not excluded)

The 40 files from `git log --author=Shatha` (mostly `mobile/src/**`, plus
`training/food101_train_resnet50.py`) are carried over. M4 redesigns the mobile UI/UX from
`prd/08` and lists in its report which of them are still in the tree. The lawyer reviews the
rest before launch (`15` S1b, M9).

## Close-out

`ops/milestones/M0-report.md`: the CI run link, the S1b check output, and what moved to which
milestone.
