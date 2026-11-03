"""The fallback's evaluation gate (prd/03 §5.7, R5, AI-5): which Claude model ships.

    python -m scripts.eval_fallback path/to/set --models claude-haiku-5-5 claude-sonnet-5-5

The set is a folder with `labels.csv` (columns `image, dishes, foods, is_food`): `dishes` and
`foods` list the names a person accepts, separated by `|` (`foods` are USDA food names). It
holds 300 photos where our classifier is unsure (p1 < 0.60), from the owner's collection (O11).
Each model runs the whole set; the report goes to `training/reports/fallback/<date>.md`, and
the cheapest model that passes every gate ships. Re-run when the prompt, the model or the
taxonomy changes.

| Metric | Gate |
|---|---|
| a person would accept the dish name (top item) | ≥ 85% |
| correctly named items resolved to an acceptable USDA food | ≥ 90% |
| real food rejected (`is_food: false`) | ≤ 1% |
| latency p95, request to parsed result | ≤ 5 s |
| cost per photo | recorded |
"""

from __future__ import annotations

import argparse
import csv
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

GATES = {"dish": 0.85, "resolved": 0.90, "false_negative": 0.01, "p95_ms": 5000}


@dataclass
class Case:
    image: Path
    dishes: set[str]
    foods: set[str]
    is_food: bool


@dataclass
class Outcome:
    is_food: bool | None  # None: the call failed
    dish: str | None
    food: str | None  # the resolved USDA food's name
    latency_ms: int
    cost_micro_usd: int


def load(folder: Path) -> list[Case]:
    with (folder / "labels.csv").open() as handle:
        return [
            Case(
                folder / row["image"],
                {d.strip().lower() for d in row["dishes"].split("|") if d.strip()},
                {f.strip().lower() for f in row["foods"].split("|") if f.strip()},
                row.get("is_food", "true").strip().lower() != "false",
            )
            for row in csv.DictReader(handle)
        ]


def score(cases: list[Case], outcomes: list[Outcome]) -> dict[str, Any]:
    food_cases = [(c, o) for c, o in zip(cases, outcomes, strict=True) if c.is_food]
    named = [(c, o) for c, o in food_cases if o.dish and o.dish.lower() in c.dishes]
    resolved = [o for c, o in named if o.food and o.food.lower() in c.foods]
    rejected = [o for _, o in food_cases if o.is_food is False]
    latencies = sorted(o.latency_ms for o in outcomes)
    p95 = latencies[max(int(len(latencies) * 0.95) - 1, 0)] if latencies else 0
    result = {
        "photos": len(cases),
        "dish": len(named) / len(food_cases) if food_cases else 0.0,
        "resolved": len(resolved) / len(named) if named else 0.0,
        "false_negative": len(rejected) / len(food_cases) if food_cases else 0.0,
        "p95_ms": p95,
        "cost_per_photo_usd": sum(o.cost_micro_usd for o in outcomes) / max(len(outcomes), 1) / 1e6,
    }
    result["passes"] = (
        result["dish"] >= GATES["dish"]
        and result["resolved"] >= GATES["resolved"]
        and result["false_negative"] <= GATES["false_negative"]
        and result["p95_ms"] <= GATES["p95_ms"]
    )
    return result


def report(results: dict[str, dict[str, Any]]) -> str:
    lines = [f"# Fallback evaluation, {date.today().isoformat()} (prd/03 §5.7)", "",
             "| Model | Dish | Resolved | Food rejected | p95 | Cost/photo | Passes |",
             "|---|---|---|---|---|---|---|"]  # fmt: skip
    for model, r in results.items():
        lines.append(
            f"| `{model}` | {r['dish']:.1%} | {r['resolved']:.1%} | {r['false_negative']:.1%} "
            f"| {r['p95_ms']} ms | ${r['cost_per_photo_usd']:.5f} "
            f"| {'yes' if r['passes'] else 'no'} |"
        )
    passing = [m for m, r in results.items() if r["passes"]]
    cheapest = min(passing, key=lambda m: results[m]["cost_per_photo_usd"]) if passing else None
    lines += ["", f"**Ships:** `{cheapest}`" if cheapest else "**No model passes every gate.**"]
    return "\n".join(lines) + "\n"


def run_model(cases: list[Case], identify: Callable[[Case], Outcome]) -> list[Outcome]:
    return [identify(case) for case in cases]


def main() -> None:  # pragma: no cover - needs the photo set (O11) and an Anthropic key
    import anthropic
    from PIL import Image

    from app.config import settings
    from app.db.session import Database
    from app.recognition.fallback_llm import FallbackClient, Hint
    from app.recognition.resolve import resolve_item

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--models", nargs="+", default=["claude-haiku-5-5", "claude-sonnet-5-5"])
    args = parser.parse_args()
    cases = load(args.folder)
    db = Database.from_url(settings.database_url)
    results = {}
    for model in args.models:
        client = FallbackClient(anthropic.Anthropic(api_key=settings.anthropic_api_key), model)

        def identify(case: Case, client: FallbackClient = client) -> Outcome:
            image = Image.open(case.image).convert("RGB")
            call = client.identify(image, [Hint(1, (0.0, 0.0, 1.0, 1.0), [])], "whole_plate")
            if call.result is None:
                return Outcome(None, None, None, call.latency_ms, call.cost_micro_usd)
            top = call.result.items[0] if call.result.items else None
            food = None
            if top is not None:
                with db.transaction() as conn:
                    found = resolve_item(conn, top).food
                    food = found.name if found is not None else None
            return Outcome(call.result.is_food, top.display_name if top else None, food,
                           call.latency_ms, call.cost_micro_usd)  # fmt: skip

        results[model] = score(cases, run_model(cases, identify))
    out = Path(__file__).resolve().parents[2] / "training" / "reports" / "fallback"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{date.today().isoformat()}.md"
    path.write_text(report(results))
    print(path.read_text())


if __name__ == "__main__":
    main()
