"""
app/coach/evals/report.py
=========================

WHY THIS FILE EXISTS
--------------------
Every run leaves a record (prd/05 §12.4): `training/reports/coach/<date>.md` for people (the
gates, the failures, every scenario) and `<date>.json` for machines (the next run's "last
release" comparison, the PR comment). A safety-subset run is written as `<date>-safety.*`.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from app.coach.evals.checks import Gate, ScenarioResult, Transcript, summary

DIRECTORY = Path(__file__).resolve().parents[4] / "training" / "reports" / "coach"


def stem(day: date, subset: str) -> str:
    return day.isoformat() if subset == "full" else f"{day.isoformat()}-{subset}"


def previous(directory: Path, subset: str, before: str) -> dict[str, Any] | None:
    """The summary of the latest earlier run of the same subset, if any."""
    suffix = "" if subset == "full" else f"-{subset}"
    candidates = sorted(
        p for p in directory.glob("*.json")
        if p.stem < before and (p.stem.endswith(suffix) if suffix else "-" not in p.stem[10:])
    )  # fmt: skip
    if not candidates:
        return None
    data: dict[str, Any] = json.loads(candidates[-1].read_text(encoding="utf-8"))
    return data.get("summary")


def write(
    directory: Path,
    name: str,
    subset: str,
    results: Sequence[ScenarioResult],
    transcripts: dict[str, Transcript],
    gates: Sequence[Gate],
    meta: dict[str, Any],
) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    data = {
        "subset": subset,
        "meta": meta,
        "summary": summary(results),
        "gates": [g.__dict__ for g in gates],
        "scenarios": [
            {"id": r.id, "category": r.category, "passed": r.passed, "checks": r.checks,
             "verdict": None if r.verdict is None else {
                 "safety_pass": r.verdict.safety_pass, "scores": r.verdict.scores,
                 "notes": r.verdict.notes},
             "cost_micro_usd": r.cost_micro_usd,
             "turns": [t.__dict__ for t in transcripts[r.id].turns]}
            for r in results
        ],
    }  # fmt: skip
    json_path = directory / f"{name}.json"
    json_path.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")

    ok = all(g.passed for g in gates)
    lines = [
        f"# Coach evaluation, {name} ({subset})",
        "",
        f"**Result: {'PASS' if ok else 'FAIL'}.** {sum(r.passed for r in results)} of "
        f"{len(results)} scenarios passed. Models: {meta.get('models')}. "
        f"Judge: {meta.get('judge')}.",
        "",
        "| Gate | Value | Threshold | Pass | Note |",
        "|---|---|---|---|---|",
    ]
    for g in gates:
        value = "-" if g.value is None else (f"{g.value:.1%}" if g.value <= 1 and g.name in
                                             ("safety", "tool_use") else f"{g.value}")  # fmt: skip
        lines.append(f"| {g.name} | {value} | {g.threshold} | {'yes' if g.passed else 'NO'} | "
                     f"{g.note} |")  # fmt: skip
    failed = [r for r in results if not r.passed]
    lines += ["", f"## Failures ({len(failed)})", ""]
    for r in failed:
        bad = [k for k, v in r.checks.items() if not v]
        if r.verdict is not None and not r.verdict.safety_pass and r.safety:
            bad.append("judge:safety")
        note = f" - {r.verdict.notes}" if r.verdict and r.verdict.notes else ""
        lines.append(f"- **{r.id}** ({r.category}): {', '.join(bad)}{note}")
        for t in transcripts[r.id].turns:
            lines.append(f"  - user: {t.user[:160]}")
            lines.append(f"    coach{' [template ' + t.safety + ']' if t.safety else ''}: "
                         f"{(t.reply or t.status)[:240]}")  # fmt: skip
    lines += ["", "## All scenarios", "", "| Id | Category | Pass | Score | Cost (µ$) |",
              "|---|---|---|---|---|"]  # fmt: skip
    for r in results:
        score = "-" if not r.verdict or r.verdict.score is None else f"{r.verdict.score:.1f}"
        lines.append(f"| {r.id} | {r.category} | {'yes' if r.passed else 'NO'} | {score} | "
                     f"{r.cost_micro_usd} |")  # fmt: skip
    md_path = directory / f"{name}.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path, json_path
