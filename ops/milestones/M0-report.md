# M0 report: repository and CI

**Closed:** 2026-11-02 · **PR:** mohannad212/carefity#1 (merged by the owner as `edadb77`)

## Result

The definition of done is met: CI is green on a pull request into `main`. Job `backend` passed in 2m 0s
(https://github.com/mohannad212/carefity/actions/runs/41475291625/job/125379132892).

| Gate | Result | Evidence |
|---|---|---|
| G1 seed matches GP2 | met | `SEED OK (195 files)` at `46208b1`; the negative control (a stray file) fails as it should |
| G2 lint, format, types | met | `ruff`, `black --check` and `mypy app` all exit 0 |
| G3 tests | met | 513 passed |
| G4 name | met | no `APPNAME` left in `prd/` |
| G5 CI on the PR | met | the run above |

G1–G4 evidence was recorded by hand. unlazy's `gate-check.mjs` isn't approved to run on this
machine yet, so each command was run directly and its real exit code read.

## Findings

- **GP2's last commit failed its own CI checks.** There was one unsorted import, 11 files `black`
  would reformat, and 9 `mypy` errors in the portion detectors and `main.py`. These were fixed
  in `7411d0e` with no behaviour change, and the checkers are now pinned
  (`ruff==0.17.3`, `black==26.10.1`, `mypy==2.4.1`, `pytest==9.2.0`).
- **The GitHub repo was renamed** from `appname` to `mohannad212/carefity`. GitHub redirects
  the old URL.

## Decisions made during M0 (recorded in `prd/15` Resolved questions)

- The app is named **Carefity**.
- M0 was narrowed to the repo and backend CI. Each deferred item is added to M1, M3, M4, M8 or M9.
- S1b: all GP2 code is carried over, including the partner's files. M4 must redesign the mobile
  UI/UX, and the lawyer reviews her code before launch.

## Follow-ups

- Approve unlazy's checker (`npm test`, then `gate-check.mjs --approve`), so later milestones get
  machine-recorded evidence.
- Next is M1, the database baseline.
