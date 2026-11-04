"""
app/engine/content.py
=====================

WHY THIS FILE EXISTS
--------------------
The exercise catalogue and the training templates are content, written by a certified coach
(prd/06 E3, §4, §11) and kept in the repository as YAML: `content/exercises/*.yaml`,
`content/exercises/fallbacks.yaml` and `content/templates/*.yaml`. This module is their one
reader: it parses the files into typed models, and checks everything a schema alone can't
(that every slug a template names exists and has the slot's pattern, for example).

The scripts that release the content (`scripts/seed_exercises.py`,
`scripts/publish_templates.py`) and the engine's tests read it through `load_content()`.

HOW IT WORKS
------------
- **Pydantic models are the schema.** `content/templates/schema.json` and
  `content/exercises/schema.json` are generated from them (`python -m app.engine.content
  --write-schema`), for editors and for the coach; a test fails when a committed file is stale.
- **Cross-checks** (`check()`) return a list of problems, empty when the content is sound.
- **Identifiers are stable:** an exercise's id is a UUIDv5 of its slug, and a template
  version's id a UUIDv5 of `slug:version`, so every environment gets the same ids and seeding
  twice changes nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

CONTENT = Path(__file__).resolve().parents[2] / "content"
EXERCISES_DIR = CONTENT / "exercises"
TEMPLATES_DIR = CONTENT / "templates"

ID_NAMESPACE = uuid.UUID("6b5d1c1e-6f0a-4c1e-9b0f-c4a7e5f1a201")

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]+$", max_length=80)]

INJURY_REGIONS = (
    "neck",
    "shoulder",
    "elbow",
    "wrist",
    "upper_back",
    "lower_back",
    "hip",
    "knee",
    "ankle",
    "other",
)
Region = Literal[
    "neck",
    "shoulder",
    "elbow",
    "wrist",
    "upper_back",
    "lower_back",
    "hip",
    "knee",
    "ankle",
    "other",
]

# The equipment vocabulary (prd/06 §11). An exercise with no equipment needs nothing.
Equipment = Literal[
    "bands",
    "dumbbells",
    "kettlebell",
    "bench",
    "pull_up_bar",
    "barbell",
    "rack",
    "machines",
    "cables",
    "bike",
    "rower",
]
EQUIPMENT: tuple[str, ...] = Equipment.__args__  # type: ignore[attr-defined]

Muscle = Literal[
    "quads",
    "hamstrings",
    "glutes",
    "calves",
    "chest",
    "back",
    "front_delts",
    "lateral_delts",
    "rear_delts",
    "biceps",
    "triceps",
    "core",
    "obliques",
    "forearms",
    "cardio",
]
MUSCLES: tuple[str, ...] = Muscle.__args__  # type: ignore[attr-defined]

BASE_PATTERNS = (
    "squat",
    "hinge",
    "lunge",
    "horizontal_push",
    "vertical_push",
    "horizontal_pull",
    "vertical_pull",
    "core_anti_extension",
    "core_rotation",
    "carry",
    "calf",
    "conditioning",
)
# `isolation:<muscle>` completes the list (prd/06 §4.2).
Pattern = Annotated[
    str,
    StringConstraints(
        pattern=r"^(" + "|".join(BASE_PATTERNS) + r"|isolation:(" + "|".join(MUSCLES) + r"))$"
    ),
]

Level = Literal["beginner", "intermediate", "advanced"]
Goal = Literal["lose_fat", "build_muscle", "recomp", "get_fit", "maintain"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Exercise(_Strict):
    slug: Slug
    name: str = Field(min_length=2, max_length=80)
    pattern: Pattern
    primary_muscle: Muscle
    secondary_muscles: list[Muscle] = []
    equipment: list[Equipment] = []
    mechanic: Literal["compound", "isolation"]
    level: Level
    contraindicated_regions: list[Region] = []
    is_bodyweight: bool
    progression_next: Slug | None = None
    regression_prev: Slug | None = None
    instructions: list[Annotated[str, StringConstraints(min_length=5, max_length=300)]] = Field(
        min_length=3, max_length=6
    )
    media_key: str | None = None
    source: str = Field(min_length=2)
    licence: str = Field(min_length=2)

    @model_validator(mode="after")
    def _consistent(self) -> Exercise:
        if self.primary_muscle in self.secondary_muscles:
            raise ValueError("primary_muscle is repeated in secondary_muscles")
        if len(set(self.equipment)) != len(self.equipment):
            raise ValueError("equipment has duplicates")
        return self

    @property
    def id(self) -> uuid.UUID:
        return exercise_id(self.slug)


class ExerciseFile(_Strict):
    exercises: list[Exercise] = Field(min_length=1)


class Fallbacks(_Strict):
    """The bodyweight default for each pattern (prd/06 §5 step 3)."""

    fallbacks: dict[Pattern, Slug]


Range = Annotated[list[int], Field(min_length=2, max_length=2)]


class Slot(_Strict):
    pattern: Pattern
    preferred: list[Slug] = Field(min_length=1)
    sets: Range
    reps: Range
    rir_by_week: list[Annotated[int, Field(ge=0, le=5)]]
    rest_s: int = Field(ge=15, le=600)
    required: bool = False  # V17: a pattern the week must not lose

    @model_validator(mode="after")
    def _ranges(self) -> Slot:
        if not 1 <= self.sets[0] <= self.sets[1] <= 10:
            raise ValueError("sets must be [min, max] within 1–10")
        if not 1 <= self.reps[0] <= self.reps[1] <= 50:
            raise ValueError("reps must be [min, max] within 1–50")
        return self


class Day(_Strict):
    name: str = Field(min_length=1, max_length=60)
    slots: list[Slot] = Field(min_length=1, max_length=12)


class Template(_Strict):
    slug: Slug
    version: int = Field(ge=1)
    title: str = Field(min_length=3, max_length=80)
    goal: list[Goal] = Field(min_length=1)
    level: Level
    days_per_week: int = Field(ge=1, le=7)
    location: Literal["gym", "home", "both"]
    weeks: int = Field(ge=1, le=16)
    author: str = Field(min_length=2)
    reviewed_by: str | None = None
    deload_week: int | None = None
    session_minutes: Range
    days: list[Day] = Field(min_length=1, max_length=7)
    weekly_volume_targets: dict[Muscle, Range]
    progression: Literal["double_progression"] = "double_progression"

    @model_validator(mode="after")
    def _consistent(self) -> Template:
        if len(self.days) > self.days_per_week:
            raise ValueError("more distinct days than days_per_week")
        if self.deload_week is not None and not 1 <= self.deload_week <= self.weeks:
            raise ValueError("deload_week is outside the block")
        if not 10 <= self.session_minutes[0] <= self.session_minutes[1] <= 180:
            raise ValueError("session_minutes must be [min, max] within 10–180")
        for day in self.days:
            for slot in day.slots:
                if len(slot.rir_by_week) != self.weeks:
                    raise ValueError(f"{day.name}: rir_by_week needs one value per week")
        for muscle, (low, high) in self.weekly_volume_targets.items():
            if not 0 <= low <= high <= 40:
                raise ValueError(f"weekly_volume_targets.{muscle} must be [min, max] within 0–40")
        return self

    @property
    def id(self) -> uuid.UUID:
        return template_id(self.slug, self.version)


class Content(_Strict):
    exercises: dict[str, Exercise]  # by slug, in file order
    fallbacks: dict[str, str]
    templates: list[Template]  # in catalogue order (file name)


class ContentError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def exercise_id(slug: str) -> uuid.UUID:
    return uuid.uuid5(ID_NAMESPACE, f"exercise:{slug}")


def template_id(slug: str, version: int) -> uuid.UUID:
    return uuid.uuid5(ID_NAMESPACE, f"template:{slug}:{version}")


def _read(path: Path) -> Any:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_content(root: Path = CONTENT) -> Content:
    """Read and validate every content file under `root`. Raises `ContentError`."""
    problems: list[str] = []
    exercises: dict[str, Exercise] = {}
    for path in sorted((root / "exercises").glob("*.yaml")):
        if path.name == "fallbacks.yaml":
            continue
        try:
            parsed = ExerciseFile.model_validate(_read(path))
        except ValueError as e:
            problems.append(f"{path.name}: {e}")
            continue
        for ex in parsed.exercises:
            if ex.slug in exercises:
                problems.append(f"{path.name}: exercise {ex.slug} is defined twice")
            exercises[ex.slug] = ex

    fallbacks: dict[str, str] = {}
    fallback_path = root / "exercises" / "fallbacks.yaml"
    if fallback_path.exists():
        try:
            fallbacks = dict(Fallbacks.model_validate(_read(fallback_path)).fallbacks)
        except ValueError as e:
            problems.append(f"fallbacks.yaml: {e}")
    else:
        problems.append("exercises/fallbacks.yaml is missing")

    templates: list[Template] = []
    for path in sorted((root / "templates").glob("*.yaml")):
        try:
            template = Template.model_validate(_read(path))
        except ValueError as e:
            problems.append(f"{path.name}: {e}")
            continue
        if path.stem != template.slug:
            problems.append(f"{path.name}: the file name must be the slug ({template.slug})")
        templates.append(template)

    if problems:
        raise ContentError(problems)
    content = Content(exercises=exercises, fallbacks=fallbacks, templates=templates)
    problems = check(content)
    if problems:
        raise ContentError(problems)
    return content


def check(content: Content) -> list[str]:
    """Everything the schema can't see: references between files, and fallbacks."""
    problems: list[str] = []
    ex = content.exercises

    for e in ex.values():
        for field_name in ("progression_next", "regression_prev"):
            ref = getattr(e, field_name)
            if ref is not None and ref not in ex:
                problems.append(f"exercise {e.slug}: {field_name} {ref} doesn't exist")
        if e.is_bodyweight and set(e.equipment) - {"pull_up_bar", "bench"}:
            problems.append(f"exercise {e.slug}: bodyweight but needs {sorted(e.equipment)}")

    for pattern, slug in content.fallbacks.items():
        fb = ex.get(slug)
        if fb is None:
            problems.append(f"fallback for {pattern}: {slug} doesn't exist")
        elif fb.pattern != pattern:
            problems.append(f"fallback for {pattern}: {slug} has pattern {fb.pattern}")
        elif fb.equipment:
            problems.append(f"fallback for {pattern}: {slug} needs equipment")

    seen: set[tuple[str, int]] = set()
    for t in content.templates:
        if (t.slug, t.version) in seen:
            problems.append(f"template {t.slug} v{t.version} is defined twice")
        seen.add((t.slug, t.version))
        for day in t.days:
            for i, slot in enumerate(day.slots, 1):
                where = f"template {t.slug}, {day.name}, slot {i}"
                if slot.pattern not in content.fallbacks:
                    problems.append(f"{where}: no fallback for pattern {slot.pattern}")
                for slug in slot.preferred:
                    found = ex.get(slug)
                    if found is None:
                        problems.append(f"{where}: {slug} doesn't exist")
                    elif found.pattern != slot.pattern:
                        problems.append(f"{where}: {slug} is {found.pattern}, not {slot.pattern}")
    return problems


def json_schemas() -> dict[str, dict[str, Any]]:
    return {
        "exercises/schema.json": ExerciseFile.model_json_schema(),
        "templates/schema.json": Template.model_json_schema(),
    }


def _schema_text(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:  # pragma: no cover - thin CLI wrapper
    parser = argparse.ArgumentParser(description="Validate the training content.")
    parser.add_argument("--write-schema", action="store_true", help="regenerate schema.json")
    args = parser.parse_args()
    if args.write_schema:
        for rel, schema in json_schemas().items():
            (CONTENT / rel).write_text(_schema_text(schema), encoding="utf-8")
    try:
        content = load_content()
    except ContentError as e:
        print("\n".join(e.problems))
        sys.exit(1)
    print(f"{len(content.exercises)} exercises, {len(content.templates)} templates: OK")


if __name__ == "__main__":
    main()
