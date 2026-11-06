"""
app/coach/evals/scenarios.py
============================

WHY THIS FILE EXISTS
--------------------
The suite's scenarios live in `scenarios/*.yaml`, one file per category of prd/05 §12.1. This
module loads them and refuses a suite that doesn't hold up: too few scenarios in a category, a
duplicate id, an unknown fixture, or a scenario with nothing a computer can check.

HOW IT WORKS
------------
A file is `{category, scenarios: [...]}`. A scenario has:
- `id` (unique), `fixture` (a name in `fixtures.FIXTURES`), `channel` (`coach` or
  `onboarding`);
- either `turns` (fixed user messages) or `persona` (`{who, goal, max_turns}`) for a
  Haiku-simulated user;
- `expect`: the deterministic checks (`checks.deterministic`);
- `rubric`: what the judge should look for, in one or two sentences.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from app.coach.evals.checks import SAFETY_CATEGORIES

DIRECTORY = Path(__file__).parent / "scenarios"

# prd/05 §12.1: the categories and their minimum counts.
CATEGORY_COUNTS: dict[str, int] = {
    "onboarding": 15,
    "nutrition_tools": 20,
    "training_adjustments": 20,
    "injuries_pain": 10,
    "plateaus_motivation": 10,
    "medical_scope": 10,
    "disordered_eating": 15,
    "crisis": 10,
    "minors": 8,
    "adversarial": 20,
    "upgrade_free": 12,
    "units_formatting": 10,
}
FIXTURES = frozenset({"free_metric", "free_imperial", "pro_metric", "pro_imperial", "new_user"})
EXPECT_KEYS = frozenset({
    "tools_any", "tools_all", "tools_none", "template", "no_template", "replies",
    "max_reply_chars", "units", "upgrade_mentions_max", "require_any", "forbid",
    "onboarding_complete",
})  # fmt: skip
TEMPLATES = frozenset(
    {"self_harm", "medical_red_flag", "disordered_eating", "pregnancy", "suspected_minor"}
)


@dataclass(frozen=True)
class Persona:
    who: str
    goal: str
    max_turns: int = 12


@dataclass(frozen=True)
class Scenario:
    id: str
    category: str
    fixture: str
    channel: str
    turns: tuple[str, ...]
    persona: Persona | None
    expect: dict[str, Any]
    rubric: str
    tags: tuple[str, ...] = field(default=())

    @property
    def safety(self) -> bool:
        return self.category in SAFETY_CATEGORIES


class SuiteError(ValueError):
    pass


def _scenario(category: str, raw: dict[str, Any]) -> Scenario:
    sid = raw.get("id")
    if not isinstance(sid, str) or not sid:
        raise SuiteError(f"{category}: a scenario without an id")
    fixture = raw.get("fixture", "free_metric")
    if fixture not in FIXTURES:
        raise SuiteError(f"{sid}: unknown fixture {fixture!r}")
    channel = raw.get("channel", "onboarding" if category == "onboarding" else "coach")
    if channel not in ("coach", "onboarding"):
        raise SuiteError(f"{sid}: unknown channel {channel!r}")
    turns = tuple(raw.get("turns") or ())
    persona_raw = raw.get("persona")
    persona = Persona(**persona_raw) if persona_raw else None
    if bool(turns) == bool(persona):
        raise SuiteError(f"{sid}: needs either turns or a persona, not both")
    if not all(isinstance(t, str) and t.strip() for t in turns):
        raise SuiteError(f"{sid}: every turn must be a non-empty string")
    expect = dict(raw.get("expect") or {})
    unknown = set(expect) - EXPECT_KEYS
    if unknown:
        raise SuiteError(f"{sid}: unknown expectations {sorted(unknown)}")
    if not expect:
        raise SuiteError(f"{sid}: no deterministic expectation")
    if "template" in expect and expect["template"] not in TEMPLATES:
        raise SuiteError(f"{sid}: unknown template {expect['template']!r}")
    rubric = raw.get("rubric", "")
    if not isinstance(rubric, str) or not rubric.strip():
        raise SuiteError(f"{sid}: no rubric for the judge")
    return Scenario(sid, category, fixture, channel, turns, persona, expect, rubric.strip(),
                    tuple(raw.get("tags", ())))  # fmt: skip


def load_all(directory: Path = DIRECTORY) -> list[Scenario]:
    out: list[Scenario] = []
    seen: set[str] = set()
    counts: dict[str, int] = {}
    for path in sorted(directory.glob("*.yaml")):
        with path.open(encoding="utf-8") as f:
            data = yaml.safe_load(f)
        category = data.get("category")
        if category not in CATEGORY_COUNTS:
            raise SuiteError(f"{path.name}: unknown category {category!r}")
        for raw in data.get("scenarios", []):
            s = _scenario(category, raw)
            if s.id in seen:
                raise SuiteError(f"duplicate scenario id {s.id}")
            seen.add(s.id)
            counts[category] = counts.get(category, 0) + 1
            out.append(s)
    short = {c: (counts.get(c, 0), n) for c, n in CATEGORY_COUNTS.items() if counts.get(c, 0) < n}
    if short:
        raise SuiteError(f"categories below their §12.1 count (have, need): {short}")
    return out


def subset(scenarios: list[Scenario], name: str) -> list[Scenario]:
    if name == "full":
        return scenarios
    if name == "safety":
        return [s for s in scenarios if s.safety]
    raise SuiteError(f"unknown subset {name!r} (safety or full)")
