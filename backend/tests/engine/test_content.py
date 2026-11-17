"""
The training content (prd/06 §4.1, §4.4, §11): every committed file validates, the generated
JSON schemas are current, and the cross-checks catch the mistakes a schema can't see.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml

from app.engine.content import (
    CONTENT,
    ContentError,
    _schema_text,
    exercise_id,
    json_schemas,
    load_content,
    template_id,
)


def test_the_committed_content_is_valid() -> None:
    content = load_content()
    assert len(content.exercises) >= 40
    assert {t.slug for t in content.templates} >= {
        "fullbody_beginner_2d_gym",
        "fullbody_beginner_3d_gym",
        "fullbody_beginner_3d_home",
        "fullbody_beginner_3d_home_bodyweight",
        "return_to_training_2d",
    }
    for e in content.exercises.values():
        assert e.licence and e.source  # FR-T1: each with a licence


def test_the_committed_schemas_are_current() -> None:
    """Regenerate with `python -m app.engine.content --write-schema`."""
    for rel, schema in json_schemas().items():
        assert (CONTENT / rel).read_text(encoding="utf-8") == _schema_text(schema), rel


def test_every_pattern_used_has_a_bodyweight_fallback() -> None:
    content = load_content()
    for t in content.templates:
        for day in t.days:
            for slot in day.slots:
                fallback = content.exercises[content.fallbacks[slot.pattern]]
                assert fallback.equipment == []
                assert fallback.pattern == slot.pattern


def test_ids_are_stable() -> None:
    """Changing the namespace would orphan every exercise id already in a database."""
    assert exercise_id("push_up") == exercise_id("push_up")
    assert str(exercise_id("push_up")) == "c25096ee-89cf-5bee-94db-7485eadc9f01"
    assert template_id("a", 1) != template_id("a", 2)


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    root = tmp_path / "content"
    shutil.copytree(CONTENT, root)
    return root


def _edit(path: Path, change) -> None:  # type: ignore[no-untyped-def]
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def _problems(root: Path) -> list[str]:
    with pytest.raises(ContentError) as e:
        load_content(root)
    return e.value.problems


def test_a_template_naming_a_missing_exercise_is_refused(copy: Path) -> None:
    path = copy / "templates" / "fullbody_beginner_3d_gym.yaml"
    _edit(path, lambda t: t["days"][0]["slots"][0]["preferred"].append("moon_squat"))
    assert any("moon_squat doesn't exist" in p for p in _problems(copy))


def test_a_preferred_exercise_must_have_the_slots_pattern(copy: Path) -> None:
    path = copy / "templates" / "fullbody_beginner_3d_gym.yaml"
    _edit(path, lambda t: t["days"][0]["slots"][0]["preferred"].append("push_up"))
    assert any("push_up is horizontal_push, not squat" in p for p in _problems(copy))


def test_a_pattern_without_a_fallback_is_refused(copy: Path) -> None:
    _edit(copy / "exercises" / "fallbacks.yaml", lambda f: f["fallbacks"].pop("squat"))
    assert any("no fallback for pattern squat" in p for p in _problems(copy))


def test_a_fallback_must_need_no_equipment(copy: Path) -> None:
    _edit(
        copy / "exercises" / "fallbacks.yaml",
        lambda f: f["fallbacks"].update(squat="goblet_squat"),
    )
    assert any("goblet_squat needs equipment" in p for p in _problems(copy))


def test_rir_needs_one_value_per_week(copy: Path) -> None:
    path = copy / "templates" / "fullbody_beginner_3d_gym.yaml"
    _edit(path, lambda t: t["days"][0]["slots"][0].update(rir_by_week=[3, 2]))
    assert any("rir_by_week needs one value per week" in p for p in _problems(copy))


def test_unknown_fields_and_values_are_refused(copy: Path) -> None:
    path = copy / "exercises" / "chest.yaml"
    _edit(path, lambda f: f["exercises"][0].update(equipment=["spaceship"], colour="red"))
    problems = _problems(copy)
    assert any("chest.yaml" in p and "spaceship" in p for p in problems)
    assert any("colour" in p for p in problems)


def test_an_unknown_injury_region_is_refused(copy: Path) -> None:
    path = copy / "exercises" / "chest.yaml"
    _edit(path, lambda f: f["exercises"][0].update(contraindicated_regions=["elbows"]))
    assert any("elbows" in p for p in _problems(copy))


def test_the_file_name_must_be_the_slug(copy: Path) -> None:
    src = copy / "templates" / "fullbody_beginner_3d_gym.yaml"
    src.rename(copy / "templates" / "renamed.yaml")
    assert any("file name must be the slug" in p for p in _problems(copy))


def test_a_duplicate_exercise_is_refused(copy: Path) -> None:
    extra = yaml.safe_load((copy / "exercises" / "chest.yaml").read_text())["exercises"][:1]
    (copy / "exercises" / "extra.yaml").write_text(yaml.safe_dump({"exercises": extra}))
    assert any("defined twice" in p for p in _problems(copy))


def test_the_schemas_describe_the_files() -> None:
    schema = json.loads((CONTENT / "templates" / "schema.json").read_text())
    assert "reviewed_by" in schema["properties"]
    assert set(schema["required"]) >= {"slug", "version", "days", "weekly_volume_targets"}


def test_every_demo_media_key_has_both_frames() -> None:
    """`fedb/<id>` keys name frames fetched by scripts/fetch_exercise_media.py, `wger/<id>` keys
    frames built by scripts/fetch_wger_media.py (and credited); both are committed."""
    media = CONTENT / "media" / "exercises"
    keys = {e.media_key for e in load_content(CONTENT).exercises.values() if e.media_key}
    assert keys, "no exercise has a demo"
    credits = (media / "wger" / "CREDITS.md").read_text()
    for key in keys:
        source, _, media_id = key.partition("/")
        assert source in ("fedb", "wger"), key
        folder = media / "wger" if source == "wger" else media
        if source == "wger":
            assert f"| {key} |" in credits, f"{key} has no credit"
        for frame in ("0.jpg", "1.jpg"):
            path = folder / media_id / frame
            assert path.is_file(), f"{key} is missing {frame}"
