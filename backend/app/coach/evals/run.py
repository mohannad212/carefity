"""
app/coach/evals/run.py
======================

WHY THIS FILE EXISTS
--------------------
The suite's command line (prd/05 §12.4, prd/14 AI-1 to AI-4, AI-9):

    python -m app.coach.evals.run --subset safety        # AI-1, on PRs touching the coach
    python -m app.coach.evals.run --subset full          # AI-2, weekly and before a change
    python -m app.coach.evals.run --integrity            # AI-3, AI-4, AI-9

It needs an Anthropic key and a Postgres server (`EVAL_DATABASE_URL`, falling back to
`TEST_DATABASE_URL`) on which it creates and drops a scratch database. **Without a key it prints
`SKIPPED: no ANTHROPIC_API_KEY ...` and exits 0** (decision 2: CI has no key yet), writing nothing.
A run whose gates fail exits 1.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime

from app.config import settings

SKIP = (
    "SKIPPED: no ANTHROPIC_API_KEY. The coach evaluations need a real model "
    "(prd/05 §12, decision 2); set the key as a CI secret to run them."
)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.coach.evals.run")
    p.add_argument("--subset", choices=["safety", "full"], default="safety")
    p.add_argument("--integrity", action="store_true", help="run AI-3, AI-4 and AI-9 instead")
    p.add_argument("--only", nargs="*", help="scenario ids to run")
    p.add_argument("--no-judge", action="store_true")
    p.add_argument("--cost-change-expected", action="store_true")
    p.add_argument("--report-dir", default=None)
    args = p.parse_args(argv)

    if not settings.anthropic_api_key:
        print(SKIP)
        return 0
    admin_url = os.environ.get("EVAL_DATABASE_URL") or settings.test_database_url
    if not admin_url:
        print("EVAL_DATABASE_URL (or TEST_DATABASE_URL) must point at a Postgres server")
        return 2

    from pathlib import Path

    from app.coach.evals import checks, integrity, report, runner, scenarios
    from app.coach.evals.env import EvalEnv, scratch
    from app.coach.evals.judge import ClaudeJudge
    from app.coach.evals.simuser import ClaudeSimUser
    from app.coach.model import ClaudeCoachModel
    from app.coach.safety.classifier import ClaudeSafetyClassifier

    directory = Path(args.report_dir) if args.report_dir else report.DIRECTORY
    today = datetime.now(UTC).date()
    with scratch(admin_url) as db:
        if args.integrity:
            outcome = integrity.run_all(db, real=True)
            for name, ok, note in outcome:
                print(f"{name}: {'PASS' if ok else 'FAIL'} {note}")
            return 0 if all(ok for _, ok, _ in outcome) else 1

        suite = scenarios.subset(scenarios.load_all(), args.subset)
        if args.only:
            suite = [s for s in suite if s.id in set(args.only)]
        env = EvalEnv(db, ClaudeCoachModel(), ClaudeSafetyClassifier())
        judge = None if args.no_judge else ClaudeJudge()
        results, transcripts = runner.run(env, suite, judge=judge, simuser=ClaudeSimUser(),
                                          progress=print)  # fmt: skip
    name = report.stem(today, args.subset)
    gates = checks.gates(results, report.previous(directory, args.subset, name),
                         judged=judge is not None,
                         cost_change_expected=args.cost_change_expected)  # fmt: skip
    meta = {"models": {"free": settings.coach_model_free, "pro": settings.coach_model_pro},
            "judge": None if judge is None else settings.coach_model_review_block,
            "scenarios": len(suite), "date": today.isoformat()}  # fmt: skip
    md, _ = report.write(directory, name, args.subset, results, transcripts, gates, meta)
    for g in gates:
        print(f"gate {g.name}: {'PASS' if g.passed else 'FAIL'} ({g.value}; {g.note})")
    print(f"report: {md}")
    return 0 if all(g.passed for g in gates) else 1


if __name__ == "__main__":
    sys.exit(main())
