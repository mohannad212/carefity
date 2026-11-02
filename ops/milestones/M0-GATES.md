# Gates: M0 repository and CI

- [ ] G1: the seed has exactly the files GP2 tracks under backend/, training/ and mobile/
  CHECK: SEED_REV=46208b1 python3 ops/milestones/m0_check_seed.py
  EXPECT: SEED OK
  EVIDENCE: pending

- [ ] G2: backend lint, format and type checks pass on the seed
  CHECK: cd backend && .venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/mypy app && echo LINT OK
  EXPECT: LINT OK
  EVIDENCE: pending

- [ ] G3: backend tests pass on the seed
  CHECK: cd backend && .venv/bin/pytest -q && echo TESTS OK
  EXPECT: TESTS OK
  EVIDENCE: pending

- [ ] G4: no Carefity placeholder is left in the specs
  CHECK: ! grep -rn APPNAME prd && echo NAME OK
  EXPECT: NAME OK
  EVIDENCE: pending

- [ ] G5: CI is green on the M0 pull request into main (manual)
  EVIDENCE: pending
