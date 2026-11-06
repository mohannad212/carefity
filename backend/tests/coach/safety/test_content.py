"""G8 (prd/12 §8): the safety files carry `reviewed_by`; unreviewed ones run outside production
and are refused in it, at load time and at app startup."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.coach.safety import content


def test_every_safety_file_carries_reviewed_by_and_is_still_a_draft() -> None:
    files = content.read()
    assert set(files) == set(content.FILES)
    for name, data in files.items():
        assert "reviewed_by" in data, name
        assert data["reviewed_by"] is None, f"{name}: a review must be recorded in REVIEW.md"


@pytest.mark.parametrize("env", ["development", "staging", "test"])
def test_unreviewed_content_loads_outside_production_marked_dev_unreviewed(env: str) -> None:
    loaded = content.check(content.read(), env)
    assert loaded.dev_unreviewed and set(loaded.unreviewed) == set(content.FILES)


def test_production_refuses_unreviewed_content() -> None:
    with pytest.raises(content.UnreviewedSafetyContent, match="prd/12"):
        content.check(content.read(), "production")


def test_production_loads_once_every_file_is_reviewed(tmp_path: Path) -> None:
    for name in content.FILES:
        data = yaml.safe_load((content.SAFETY_DIR / name).read_text(encoding="utf-8"))
        data["reviewed_by"] = "Dr Example, 2027-01-01"
        (tmp_path / name).write_text(yaml.safe_dump(data), encoding="utf-8")
    loaded = content.check(content.read(tmp_path), "production")
    assert not loaded.dev_unreviewed


def test_a_file_without_the_field_is_rejected(tmp_path: Path) -> None:
    for name in content.FILES:
        data = yaml.safe_load((content.SAFETY_DIR / name).read_text(encoding="utf-8"))
        if name == "templates_v1.yaml":
            del data["reviewed_by"]
        (tmp_path / name).write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValueError, match="reviewed_by"):
        content.read(tmp_path)


def test_the_app_refuses_to_start_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import FastAPI

    from app.api.v1 import app as v1
    from app.config import settings

    monkeypatch.setattr(settings, "app_env", "production")
    content.load.cache_clear()
    try:
        with pytest.raises(content.UnreviewedSafetyContent):
            v1.install_v1(FastAPI(), database=None)  # type: ignore[arg-type]
    finally:
        content.load.cache_clear()


def test_normalise_and_clauses() -> None:
    assert content.normalise("Don’t eat 1,200 kcal, Café!") == "dont eat 1200 kcal cafe"
    assert content.normalise("2.5 days") == "2point5 days"
    assert content.clauses("No, I passed out. Then: ok") == ["no", "i passed out", "then", "ok"]
