"""
app/engine/core/options.py
==========================

WHY THIS FILE EXISTS
--------------------
Pro personalisation is a bounded choice (prd/06 E5, §6): the engine lists what is allowed, the
model picks among it, and every pick is checked (V16). This module is the deterministic half:
the option space, the shape of a choice, the V16 check, and the plan a valid choice builds.
Pure (E2).

HOW IT WORKS
------------
- **`option_space`**: up to 3 eligible templates (`plan_builder.eligible_templates`); for each
  slot of each, up to 5 exercises in `selection.rank` order (equipment, level and injuries
  already filtered), the allowed sets (the template's range) and the reps (the template's,
  fixed: V11 checks them exactly); and the weekdays: the user's own when they chose them,
  otherwise any distinct days, one per session.
- **`check_choice`** (V16): the template is one of the options; every (day, slot) named exists,
  appears once, and picks a listed exercise with sets and reps inside the slot's range; the
  weekdays are allowed. Everything else (volume, spacing, session time) is the validator's.
- **`plan_from_choice`**: the plan the choice describes (`build_from_template` with picks).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from app.engine.content import Exercise, Template
from app.engine.core.plan_builder import (
    PlanDraft,
    build_from_template,
    eligible_templates,
    weekdays_for,
)
from app.engine.core.selection import rank
from app.engine.core.types import EngineInput

MAX_TEMPLATES = 3
MAX_EXERCISES = 5


@dataclass(frozen=True)
class SlotOptions:
    day_index: int
    slot_index: int
    day_name: str
    pattern: str
    exercises: tuple[str, ...]  # best first
    sets: tuple[int, int]
    reps: tuple[int, int]
    required: bool


@dataclass(frozen=True)
class TemplateOptions:
    slug: str
    version: int
    title: str
    days_per_week: int
    session_minutes: tuple[int, int]
    slots: tuple[SlotOptions, ...]


@dataclass(frozen=True)
class OptionSpace:
    templates: tuple[TemplateOptions, ...]
    fixed_weekdays: tuple[int, ...] | None  # the user's own days, when they chose them

    def as_json(self) -> dict[str, Any]:
        return asdict(self)

    def template(self, slug: str) -> TemplateOptions | None:
        return next((t for t in self.templates if t.slug == slug), None)


@dataclass(frozen=True)
class SlotPick:
    day_index: int
    slot_index: int
    exercise_slug: str
    sets: int
    rep_min: int
    rep_max: int


@dataclass(frozen=True)
class PlanChoice:
    template_slug: str
    weekdays: tuple[int, ...]
    slots: tuple[SlotPick, ...]


def option_space(
    inp: EngineInput,
    templates: Sequence[Template],
    catalogue: Mapping[str, Exercise],
    *,
    user_key: str,
) -> OptionSpace:
    out: list[TemplateOptions] = []
    for t in eligible_templates(inp, templates, MAX_TEMPLATES):
        slots: list[SlotOptions] = []
        for d, day in enumerate(t.days):
            for s, slot in enumerate(day.slots):
                ranked = rank(
                    slot.pattern,
                    slot.preferred,
                    inp,
                    catalogue,
                    user_key=user_key,
                    slot_key=f"{t.slug}:{d}:{s}",
                )
                slots.append(
                    SlotOptions(
                        day_index=d,
                        slot_index=s,
                        day_name=day.name,
                        pattern=slot.pattern,
                        exercises=tuple(e.slug for e in ranked[:MAX_EXERCISES]),
                        sets=(slot.sets[0], slot.sets[1]),
                        reps=(slot.reps[0], slot.reps[1]),
                        required=slot.required,
                    )
                )
        out.append(
            TemplateOptions(
                slug=t.slug,
                version=t.version,
                title=t.title,
                days_per_week=t.days_per_week,
                session_minutes=(t.session_minutes[0], t.session_minutes[1]),
                slots=tuple(slots),
            )
        )
    fixed = tuple(sorted(set(inp.training_weekdays))) if inp.training_weekdays else None
    return OptionSpace(templates=tuple(out), fixed_weekdays=fixed)


def allowed_weekdays(space: OptionSpace, inp: EngineInput, template: TemplateOptions) -> str:
    """How the weekday rule reads in the prompt and in a V16 message."""
    if space.fixed_weekdays:
        chosen = weekdays_for(inp, template.days_per_week)
        return f"exactly {list(chosen)} (the user's own days)"
    return f"{template.days_per_week} different days from 1 (Monday) to 7 (Sunday)"


def check_choice(space: OptionSpace, inp: EngineInput, choice: PlanChoice) -> list[str]:
    """V16: what in the choice is outside the option space (empty when nothing is)."""
    problems: list[str] = []
    t = space.template(choice.template_slug)
    if t is None:
        return [f"Template {choice.template_slug!r} is not one of the options."]

    days = tuple(choice.weekdays)
    if space.fixed_weekdays:
        if days != weekdays_for(inp, t.days_per_week):
            problems.append(f"Weekdays must be {allowed_weekdays(space, inp, t)}.")
    elif (
        len(days) != t.days_per_week
        or len(set(days)) != len(days)
        or not all(1 <= d <= 7 for d in days)
    ):
        problems.append(f"Weekdays must be {allowed_weekdays(space, inp, t)}.")

    by_slot = {(o.day_index, o.slot_index): o for o in t.slots}
    seen: set[tuple[int, int]] = set()
    for p in choice.slots:
        key = (p.day_index, p.slot_index)
        where = f"day {p.day_index} slot {p.slot_index}"
        o = by_slot.get(key)
        if o is None:
            problems.append(f"{where} doesn't exist in {t.slug}.")
            continue
        if key in seen:
            problems.append(f"{where} is chosen twice.")
        seen.add(key)
        if p.exercise_slug not in o.exercises:
            problems.append(f"{where}: {p.exercise_slug!r} is not one of {list(o.exercises)}.")
        if not o.sets[0] <= p.sets <= o.sets[1]:
            problems.append(f"{where}: sets must be {o.sets[0]}–{o.sets[1]}.")
        if (p.rep_min, p.rep_max) != o.reps:
            problems.append(f"{where}: reps must be {o.reps[0]}–{o.reps[1]}.")
    for key, o in by_slot.items():
        if key not in seen and o.exercises:
            problems.append(f"day {key[0]} slot {key[1]} ({o.pattern}) needs an exercise.")
    return problems


def plan_from_choice(
    inp: EngineInput,
    template: Template,
    catalogue: Mapping[str, Exercise],
    fallbacks: Mapping[str, str],
    choice: PlanChoice,
    *,
    user_key: str,
    starts_on: date | None = None,
) -> PlanDraft:
    picks = {(p.day_index, p.slot_index): (p.exercise_slug, p.sets) for p in choice.slots}
    return build_from_template(
        inp,
        template,
        catalogue,
        fallbacks,
        user_key=user_key,
        starts_on=starts_on,
        picks=picks,
        weekdays=tuple(sorted(choice.weekdays)),
    )
