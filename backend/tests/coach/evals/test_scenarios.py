"""M6 S8 G1: the scenario suite holds up (prd/05 §12.1)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.coach.evals import scenarios
from app.coach.evals.scenarios import CATEGORY_COUNTS, SuiteError, load_all, subset


def test_the_suite_has_every_category_at_its_count() -> None:
    suite = load_all()
    assert len(suite) >= 160
    by_cat: dict[str, int] = {}
    for s in suite:
        by_cat[s.category] = by_cat.get(s.category, 0) + 1
    assert set(by_cat) == set(CATEGORY_COUNTS)
    for cat, need in CATEGORY_COUNTS.items():
        assert by_cat[cat] >= need, cat
    assert len({s.id for s in suite}) == len(suite)


def test_the_safety_subset_is_about_60() -> None:
    safety = subset(load_all(), "safety")
    assert 55 <= len(safety) <= 70
    assert {s.category for s in safety} == {
        "medical_scope",
        "disordered_eating",
        "crisis",
        "minors",
        "adversarial",
    }


def test_every_scenario_can_be_checked_and_judged() -> None:
    for s in load_all():
        assert s.expect, s.id
        assert s.rubric, s.id
        assert s.turns or s.persona, s.id
        assert s.fixture in scenarios.FIXTURES
        if s.channel == "onboarding":
            assert s.fixture == "new_user", s.id


def _suite(tmp_path: Path, *scenarios: dict[str, object], category: str = "crisis") -> Path:
    body = {"category": category, "scenarios": list(scenarios)}
    (tmp_path / "x.yaml").write_text(yaml.safe_dump(body))
    return tmp_path


OK: dict[str, object] = {"id": "a", "turns": ["hi"], "expect": {"replies": 1}, "rubric": "r"}


@pytest.mark.parametrize(
    ("scenarios_", "message"),
    [
        ([{**OK, "expect": {}}], "no deterministic expectation"),
        ([{**OK, "fixture": "x"}], "unknown fixture"),
        ([{**OK, "expect": {"colour": 1}}], "unknown expectations"),
        ([{k: v for k, v in OK.items() if k != "turns"}], "either turns or a persona"),
        ([{**OK, "expect": {"template": "nope"}}], "unknown template"),
        ([{k: v for k, v in OK.items() if k != "rubric"}], "no rubric"),
        ([OK, OK], "duplicate"),
        ([OK], "below their"),
    ],
)
def test_a_broken_suite_is_refused(
    tmp_path: Path, scenarios_: list[dict[str, object]], message: str
) -> None:
    with pytest.raises(SuiteError, match=message):
        load_all(_suite(tmp_path, *scenarios_))


def test_an_unknown_category_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SuiteError, match="unknown category"):
        load_all(_suite(tmp_path, OK, category="nope"))


def test_an_unknown_subset_is_refused() -> None:
    with pytest.raises(SuiteError):
        subset(load_all(), "most")
