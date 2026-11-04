"""
app/engine/core/plan_builder.py
===============================

WHY THIS FILE EXISTS
--------------------
The free starter plan (prd/06 §5): deterministic, built in well under 200 ms (FR-T2), and
always checked by the validator before it's saved (E6). The Pro plan (§6, M5 S9) starts from
the same pieces.

HOW IT WORKS
------------
1. **Template** (`choose_template`): goal ∈ the template's goals, the user's level (`none`
   counts as beginner), location (`both` on either side accepts the other), and days per week.
   With no exact match on days, the nearest number of days, fewer first. Ties keep catalogue
   order. When no template has the user's level, the closest lower level is used (an
   intermediate gets a beginner template rather than nothing).
2. **Weekdays:** the user's `training_weekdays` when given, otherwise the defaults (2 → Mon,
   Thu; 3 → Mon, Wed, Fri; 4 → Mon, Tue, Thu, Fri; 5 → Mon, Tue, Thu, Fri, Sat; 6 → Mon–Sat).
   The plan starts on the next Monday.
3. **Sessions:** the template's days rotate across the block (A, B, A / B, A, B …), so A/B
   templates alternate week to week.
4. **Each slot** is filled by `selection.choose`. Sets: the lower end of the range for
   beginners, the middle for others. Reps: the template's range. RIR from `rir_by_week`. The
   deload week (§10) cuts sets by 40 % and adds 2 RIR.
5. **Loads:** never invented (§5 step 5). For an exercise the user has done, progression (§9)
   suggests one from their last session; a related exercise they've done may seed a starting
   suggestion at 80 % (noted `starting_suggestion`). Otherwise `load_kg_suggested` is `None`.
   The workout screen recomputes the suggestion from the latest session before each workout.

Dropped slots, fallbacks and mild-injury choices are returned as `warnings` (codes the coach
and the app explain).

**The next block** (`build_next_block`, §10, M5 S8): the same template from the day after the
block ends, with loads from the progression so far, and the day rotation shifted by one every
second block (blocks 1–2 start on day A, 3–4 on day B), so A/B templates swap emphasis.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.engine.content import Exercise, Slot, Template
from app.engine.core import ENGINE_VERSION
from app.engine.core.deload import deload_rir, deload_sets
from app.engine.core.progression import suggest
from app.engine.core.selection import EXERCISE_LEVELS, choose, mild_regions, user_level
from app.engine.core.types import EngineInput

DEFAULT_WEEKDAYS: dict[int, tuple[int, ...]] = {
    1: (1,),
    2: (1, 4),
    3: (1, 3, 5),
    4: (1, 2, 4, 5),
    5: (1, 2, 4, 5, 6),
    6: (1, 2, 3, 4, 5, 6),
    7: (1, 2, 3, 4, 5, 6, 7),
}


@dataclass(frozen=True)
class PlannedExercise:
    position: int
    slug: str
    pattern: str
    slot_key: str
    sets: int
    rep_min: int
    rep_max: int
    target_rir: int
    rest_seconds: int
    load_kg_suggested: float | None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class PlannedSession:
    week_no: int
    day_no: int  # ISO weekday, 1 = Monday
    scheduled_on: date
    title: str
    template_day: int  # index into template.days
    is_deload: bool
    exercises: tuple[PlannedExercise, ...]


@dataclass(frozen=True)
class Warning:
    code: str  # 'slot_dropped' | 'fallback_used' | 'mild_injury' | 'level_relaxed' | ...
    path: str
    detail: str = ""


@dataclass(frozen=True)
class PlanDraft:
    template_slug: str
    template_version: int
    starts_on: date
    ends_on: date
    weekdays: tuple[int, ...]
    sessions: tuple[PlannedSession, ...]
    warnings: tuple[Warning, ...] = field(default=())
    engine_version: str = ENGINE_VERSION


# (slot index, position, slug, slot_key, notes, suggested load)
Pick = tuple[int, int, str, str, tuple[str, ...], float | None]


class NoTemplate(LookupError):
    """No published template fits the user's goal and location."""


def _location_fits(user: str, template: str) -> bool:
    return user == "both" or template == "both" or user == template


def choose_template(inp: EngineInput, templates: Sequence[Template]) -> tuple[Template, bool]:
    """The template for this user, and whether its level had to be relaxed."""
    fitting = [
        t for t in templates if inp.goal in t.goal and _location_fits(inp.location, t.location)
    ]
    level = user_level(inp)
    by_level: list[Template] = []
    relaxed = False
    for wanted in range(level, -1, -1):
        by_level = [t for t in fitting if EXERCISE_LEVELS[t.level] == wanted]
        if by_level:
            relaxed = wanted != level
            break
    if not by_level:
        raise NoTemplate(f"no template for {inp.goal} at {inp.location}")
    days = inp.training_days_per_week
    # Exact days first; then fewer days (nearest first); then more days (nearest first).
    best = min(
        enumerate(by_level),
        key=lambda it: (
            it[1].days_per_week != days,
            it[1].days_per_week > days,
            abs(it[1].days_per_week - days),
            it[0],
        ),
    )
    return best[1], relaxed


def eligible_templates(
    inp: EngineInput, templates: Sequence[Template], limit: int = 3
) -> list[Template]:
    """The Pro option space's templates (§6): those fitting goal and location, the user's level
    first (then lower levels), exact days first, then the nearest; at most `limit`."""
    fitting = [
        t for t in templates if inp.goal in t.goal and _location_fits(inp.location, t.location)
    ]
    level = user_level(inp)
    days = inp.training_days_per_week

    def key(it: tuple[int, Template]) -> tuple[int, bool, bool, int, int]:
        i, t = it
        return (
            level - EXERCISE_LEVELS[t.level],
            t.days_per_week != days,
            t.days_per_week > days,
            abs(t.days_per_week - days),
            i,
        )

    ranked = sorted(
        (it for it in enumerate(fitting) if EXERCISE_LEVELS[it[1].level] <= level), key=key
    )
    return [t for _, t in ranked[:limit]]


def weekdays_for(inp: EngineInput, sessions_per_week: int) -> tuple[int, ...]:
    if inp.training_weekdays:
        chosen = tuple(sorted(set(inp.training_weekdays)))
        return chosen[:sessions_per_week]
    return DEFAULT_WEEKDAYS[sessions_per_week]


def next_monday(today: date) -> date:
    return today + timedelta(days=7 - today.weekday())


def build_starter_plan(
    inp: EngineInput,
    templates: Sequence[Template],
    catalogue: Mapping[str, Exercise],
    fallbacks: Mapping[str, str],
    *,
    user_key: str,
) -> PlanDraft:
    template, relaxed = choose_template(inp, templates)
    return build_from_template(
        inp, template, catalogue, fallbacks, user_key=user_key, level_relaxed=relaxed
    )


def build_from_template(
    inp: EngineInput,
    template: Template,
    catalogue: Mapping[str, Exercise],
    fallbacks: Mapping[str, str],
    *,
    user_key: str,
    level_relaxed: bool = False,
    starts_on: date | None = None,
    day_offset: int = 0,
    picks: Mapping[tuple[int, int], tuple[str, int]] | None = None,
    weekdays: tuple[int, ...] | None = None,
) -> PlanDraft:
    """The plan from a template. `picks` and `weekdays` are a personalised choice (§6): for
    each (day, slot), the exercise and sets chosen; a slot left out is dropped. The option
    space and the validator decide whether they're allowed (V16), not this function."""
    warnings: list[Warning] = []
    if level_relaxed:
        warnings.append(Warning("level_relaxed", "template", template.level))

    weekdays = weekdays or weekdays_for(inp, template.days_per_week)
    if len(weekdays) < template.days_per_week:
        warnings.append(Warning("fewer_weekdays_than_sessions", "weekdays"))
    starts_on = starts_on or next_monday(inp.today)
    beginner = user_level(inp) == 0

    # Each template day is filled once and reused across weeks, so a slot keeps its exercise
    # for the whole block (progression needs that).
    filled: dict[int, list[Pick]] = {}
    chosen_sets: dict[tuple[int, int], int] = {}
    for d, day in enumerate(template.days):
        used: list[str] = []
        day_picks: list[Pick] = []
        for s, slot in enumerate(day.slots):
            slot_key = f"{template.slug}:{d}:{s}"
            path = f"days[{d}].slots[{s}]"
            if picks is not None:
                if (d, s) not in picks:
                    warnings.append(Warning("slot_dropped", path, slot.pattern))
                    continue
                slug, sets_chosen = picks[(d, s)]
                chosen_sets[(d, s)] = sets_chosen
                mild = sorted(set(catalogue[slug].contraindicated_regions) & mild_regions(inp))
                notes: tuple[str, ...] = tuple(f"mild_injury:{r}" for r in mild)
                used.append(slug)
                load, load_note = _starting_load(inp, catalogue, slug, slot, beginner)
                if load_note:
                    notes = (*notes, load_note)
                day_picks.append((s, len(day_picks) + 1, slug, slot_key, notes, load))
                continue
            choice = choose(
                slot.pattern,
                slot.preferred,
                inp,
                catalogue,
                fallbacks,
                user_key=user_key,
                slot_key=slot_key,
                used_in_session=used,
            )
            if choice is None:
                warnings.append(Warning("slot_dropped", path, slot.pattern))
                continue
            notes = ()
            if choice.is_fallback:
                warnings.append(Warning("fallback_used", path, choice.slug))
            if choice.mild_regions:
                notes = tuple(f"mild_injury:{r}" for r in choice.mild_regions)
                warnings.append(Warning("mild_injury", path, ",".join(choice.mild_regions)))
            used.append(choice.slug)
            load, load_note = _starting_load(inp, catalogue, choice.slug, slot, beginner)
            if load_note:
                notes = (*notes, load_note)
            day_picks.append((s, len(day_picks) + 1, choice.slug, slot_key, notes, load))
        filled[d] = day_picks

    sessions: list[PlannedSession] = []
    per_week = len(weekdays)
    for week in range(1, template.weeks + 1):
        is_deload = template.deload_week == week
        for i, weekday in enumerate(weekdays):
            d = ((week - 1) * per_week + i + day_offset) % len(template.days)
            day = template.days[d]
            exercises = []
            for s, position, slug, slot_key, notes, load in filled[d]:
                slot = day.slots[s]
                low, high = slot.sets
                sets = chosen_sets.get((d, s), low if beginner else (low + high) // 2)
                rir = slot.rir_by_week[week - 1]
                if is_deload:
                    sets, rir = deload_sets(sets), deload_rir(rir)
                exercises.append(
                    PlannedExercise(
                        position=position,
                        slug=slug,
                        pattern=slot.pattern,
                        slot_key=slot_key,
                        sets=sets,
                        rep_min=slot.reps[0],
                        rep_max=slot.reps[1],
                        target_rir=rir,
                        rest_seconds=slot.rest_s,
                        load_kg_suggested=load,
                        notes=notes,
                    )
                )
            sessions.append(
                PlannedSession(
                    week_no=week,
                    day_no=weekday,
                    scheduled_on=starts_on + timedelta(days=(week - 1) * 7 + weekday - 1),
                    title=day.name,
                    template_day=d,
                    is_deload=is_deload,
                    exercises=tuple(exercises),
                )
            )

    return PlanDraft(
        template_slug=template.slug,
        template_version=template.version,
        starts_on=starts_on,
        ends_on=starts_on + timedelta(days=template.weeks * 7 - 1),
        weekdays=weekdays,
        sessions=tuple(sessions),
        warnings=tuple(warnings),
    )


def _starting_load(
    inp: EngineInput,
    catalogue: Mapping[str, Exercise],
    slug: str,
    slot: Slot,
    beginner: bool,
) -> tuple[float | None, str | None]:
    """The first week's suggested load for this exercise, from the user's history only."""
    history = inp.history.sessions
    related = {k: v[0] for k, v in history.items() if v}
    low, high = slot.sets
    result = suggest(
        catalogue[slug],
        sets=low if beginner else (low + high) // 2,
        rep_min=slot.reps[0],
        rep_max=slot.reps[1],
        target_rir=slot.rir_by_week[0],
        history=history.get(slug, ()),
        related=related,
        catalogue=catalogue,
    )
    if result.action == "seed_related":
        return result.load_kg, "starting_suggestion"
    return result.load_kg, None


def block_day_offset(block_no: int, template_days: int) -> int:
    """The A/B rotation (§10): blocks 1–2 start on day A, blocks 3–4 on day B, and so on."""
    return ((block_no - 1) // 2) % max(1, template_days)


def build_next_block(
    inp: EngineInput,
    template: Template,
    catalogue: Mapping[str, Exercise],
    fallbacks: Mapping[str, str],
    *,
    user_key: str,
    starts_on: date,
    block_no: int,
) -> PlanDraft:
    """The free block end (§10): the same template again from `starts_on`, its loads from the
    progression the history carries, rotated A/B every second block (deterministic)."""
    return build_from_template(
        inp,
        template,
        catalogue,
        fallbacks,
        user_key=user_key,
        starts_on=starts_on,
        day_offset=block_day_offset(block_no, len(template.days)),
    )
