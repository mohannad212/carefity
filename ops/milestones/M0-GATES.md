# Gates: M0 repository and CI

- [x] G1: the seed has exactly the files GP2 tracks under backend/, training/ and mobile/
  CHECK: SEED_REV=46208b1 python3 ops/milestones/m0_check_seed.py
  EXPECT: SEED OK
  EVIDENCE: manual, SEED OK (195 files) at 46208b1; negative control (stray file) -> SEED MISMATCH, exit 1

- [x] G2: backend lint, format and type checks pass on the seed
  CHECK: cd backend && .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app && echo LINT OK
  EXPECT: LINT OK
  EVIDENCE: manual, ruff 0, black --check 0, mypy: no issues in 53 source files (macOS, Python 3.11.18)

- [x] G3: backend tests pass on the seed
  CHECK: cd backend && .venv/bin/pytest -q && echo TESTS OK
  EXPECT: TESTS OK
  EVIDENCE: manual, 513 passed (macOS, Python 3.11.18)

- [x] G4: no Carefity placeholder is left in the specs
  CHECK: ! grep -rn APPNAME prd && echo NAME OK
  EXPECT: NAME OK
  EVIDENCE: manual, no APPNAME in prd/ after 0236d44

- [x] G5: CI is green on the M0 pull request into main (manual)
  EVIDENCE: manual, PR mohannad212/carefity#1, job backend: pass in 2m0s (https://github.com/mohannad212/carefity/actions/runs/41475291625/job/125379132892); merged by the owner
