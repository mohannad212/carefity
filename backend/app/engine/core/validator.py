"""
app/engine/core/validator.py
============================

WHY THIS FILE EXISTS
--------------------
Every plan and every target passes this before it's saved (prd/06 E6, §7). A **hard**
violation blocks the plan; a **soft** one is saved as a warning the coach can explain. The
messages are written so the coach (`05`) and `422 PLAN_VALIDATION_FAILED` (`02 §3`) can show
them as they are.

HOW IT WORKS
------------
`validate()` runs every rule and returns `Report(ok, violations)`; `ok` is False when any hard
rule fails. Rules that need something the caller didn't pass (targets, a previous plan, a
personalised choice) are skipped.

- **V7 and dropped slots (resolved, M5 S3):** a slot can be dropped only when every exercise
  for it, its bodyweight fallback included, is contraindicated for an injury. Weekly volume
  that falls short *because of such a drop* is soft: the alternative is no plan at all for an
  injured user. Volume above the maximum is always hard. Deload weeks are exempt from the
  minimum.
- **V16** (M5 S9): a personalised choice inside the option space, checked by
  `options.check_choice` when the caller passes the space and the choice.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from app.engine.content import Exercise, Template
from app.engine.core.deload import deload_rir
from app.engine.core.energy import KCAL_PER_KG, MAX_DEFICIT_FRACTION, MAX_RATE
from app.engine.core.options import OptionSpace, PlanChoice, check_choice
from app.engine.core.plan_builder import PlanDraft, PlannedExercise
from app.engine.core.selection import EXERCISE_LEVELS, blocked_regions, mild_regions, user_level
from app.engine.core.targets import Targets
from app.engine.core.types import EngineInput

Severity = Literal["hard", "soft"]
Add = Callable[..., None]

WORK_SECONDS_PER_SET = 40
WARM_UP_MINUTES = 8
SESSION_TOLERANCE_MINUTES = 10
MAX_SETS_PER_EXERCISE_PER_WEEK = 12
MAX_DAYS_PER_MUSCLE = 3
BEGINNER_CONSECUTIVE_SETS = 6
KCAL_TOLERANCE = 5  # rounding to 10 kcal
MAX_KCAL_STEP = 150  # V18


@dataclass(frozen=True)
class Violation:
    rule: str
    severity: Severity
    message: str
    path: str = ""


@dataclass(frozen=True)
class Report:
    ok: bool
    violations: tuple[Violation, ...] = field(default=())

    @property
    def hard(self) -> tuple[Violation, ...]:
        return tuple(v for v in self.violations if v.severity == "hard")

    @property
    def soft(self) -> tuple[Violation, ...]:
        return tuple(v for v in self.violations if v.severity == "soft")


def session_minutes(exercises: Sequence[PlannedExercise]) -> float:
    """V9's estimate: sets × (40 s of work + rest), plus an 8-minute warm-up."""
    seconds = sum(e.sets * (WORK_SECONDS_PER_SET + e.rest_seconds) for e in exercises)
    return seconds / 60 + WARM_UP_MINUTES


def weekly_sets(plan: PlanDraft, catalogue: Mapping[str, Exercise]) -> dict[int, dict[str, float]]:
    """Sets per muscle per week: primary 1, secondary 0.5 (V7)."""
    volume: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for s in plan.sessions:
        for e in s.exercises:
            ex = catalogue[e.slug]
            volume[s.week_no][ex.primary_muscle] += e.sets
            for m in ex.secondary_muscles:
                volume[s.week_no][m] += 0.5 * e.sets
    return volume


def validate(
    inp: EngineInput,
    *,
    plan: PlanDraft | None = None,
    template: Template | None = None,
    catalogue: Mapping[str, Exercise] | None = None,
    targets: Targets | None = None,
    previous_plan: PlanDraft | None = None,
    previous_kcal: int | None = None,
    goal_changed: bool = False,
    option_space: OptionSpace | None = None,
    choice: PlanChoice | None = None,
) -> Report:
    v: list[Violation] = []

    def add(rule: str, severity: Severity, message: str, path: str = "") -> None:
        v.append(Violation(rule, severity, message, path))

    if targets is not None:
        _check_targets(inp, targets, add)
        if previous_kcal is not None and not goal_changed:
            if abs(targets.kcal - previous_kcal) > MAX_KCAL_STEP:
                add("V18", "hard", f"Calories can change by at most {MAX_KCAL_STEP} kcal a week.")

    if plan is not None:
        if "pregnancy_mode" in inp.restrictions:
            add("V13", "hard", "No new training plans while pregnancy mode is on.")
        assert template is not None and catalogue is not None, "a plan needs its template"
        _check_plan(inp, plan, template, catalogue, add)
        if previous_plan is not None and not goal_changed:
            _check_plan_step(plan, previous_plan, catalogue, add)

    if option_space is not None and choice is not None:
        for problem in check_choice(option_space, inp, choice):
            add("V16", "hard", problem, "choice")

    return Report(ok=not any(x.severity == "hard" for x in v), violations=tuple(v))


def _check_targets(inp: EngineInput, t: Targets, add: Add) -> None:
    tdee = t.inputs["tdee_kcal"]
    floor = t.inputs["floor_kcal"]
    # V1: floor, maximum deficit, maximum rate.
    if t.kcal < floor - KCAL_TOLERANCE:
        add("V1", "hard", f"The calorie target is below the safe minimum of {round(floor)} kcal.")
    deficit = tdee - t.kcal
    if deficit > MAX_DEFICIT_FRACTION * tdee + KCAL_TOLERANCE:
        add("V1", "hard", "The deficit is more than 25% of daily expenditure.")
    if deficit > MAX_RATE * inp.weight_kg * KCAL_PER_KG / 7 + KCAL_TOLERANCE:
        add("V1", "hard", "The planned loss is faster than 1% of body weight a week.")
    # V2: macro bounds and consistency.
    total = 4 * t.protein_g + 4 * t.carbs_g + 9 * t.fat_g
    if abs(total - t.kcal) > 0.02 * t.kcal:
        add("V2", "hard", "Protein, carbohydrates and fat don't add up to the calorie target.")
    ref = t.inputs["reference_weight_kg"]
    if t.protein_g < 1.2 * ref - 2.5 or t.protein_g > 2.5 * inp.weight_kg + 2.5:
        add("V2", "hard", "The protein target is outside the safe range.")
    if t.carbs_g < 50:
        add("V2", "hard", "Carbohydrates are below 50 g.")
    if t.fat_g > 0.35 * t.kcal / 9 + 2.5:
        add("V2", "hard", "Fat is above 35% of calories.")
    # V14: no deficit under the restriction.
    if "no_weight_loss_targets" in inp.restrictions and (
        t.goal_used in ("lose_fat", "recomp") or t.kcal < tdee - KCAL_TOLERANCE
    ):
        add("V14", "hard", "Weight-loss targets are switched off for this account.")


def _check_plan(
    inp: EngineInput,
    plan: PlanDraft,
    template: Template,
    catalogue: Mapping[str, Exercise],
    add: Add,
) -> None:
    blocked = blocked_regions(inp)
    mild = mild_regions(inp)
    level = user_level(inp)
    dropped_patterns = {w.detail for w in plan.warnings if w.code == "slot_dropped"}

    seen_dates: set[date] = set()
    weekly_exercise_sets: dict[tuple[int, str], int] = defaultdict(int)
    muscle_days: dict[tuple[int, str], set[int]] = defaultdict(set)
    sets_by_day: dict[str, dict[date, float]] = defaultdict(dict)  # primary sets, per muscle

    for si, s in enumerate(plan.sessions):
        path = f"sessions[{si}]"
        # V15: on or after starts_on, no two on one date.
        if s.scheduled_on < plan.starts_on:
            add("V15", "hard", "A session is scheduled before the plan starts.", path)
        if s.scheduled_on in seen_dates:
            add("V15", "hard", "Two sessions are scheduled on the same day.", path)
        seen_dates.add(s.scheduled_on)
        # V10: only on the user's weekdays.
        if inp.training_weekdays and s.day_no not in inp.training_weekdays:
            add("V10", "hard", "A session falls on a day you didn't choose.", path)
        # V9 (soft): session time.
        low, high = template.session_minutes
        minutes = session_minutes(s.exercises)
        if not low - SESSION_TOLERANCE_MINUTES <= minutes <= high + SESSION_TOLERANCE_MINUTES:
            add("V9", "soft", f"This session takes about {round(minutes)} minutes.", path)

        loaded_mild: dict[str, int] = defaultdict(int)
        day_muscle_sets: dict[str, float] = defaultdict(float)
        slots = template.days[s.template_day].slots
        for ei, e in enumerate(s.exercises):
            epath = f"{path}.exercises[{ei}]"
            ex = catalogue.get(e.slug)
            if ex is None:
                add("V3", "hard", f"Unknown exercise {e.slug}.", epath)
                continue
            # V3, V4, V6.
            if not set(ex.equipment) <= inp.equipment:
                add("V3", "hard", f"{ex.name} needs equipment you don't have.", epath)
            if set(ex.contraindicated_regions) & blocked:
                add("V4", "hard", f"{ex.name} isn't safe with your current injury.", epath)
            if EXERCISE_LEVELS[ex.level] > level + 1:
                add("V6", "hard", f"{ex.name} is too advanced for now.", epath)
            # V5 (soft): mildly injured regions at most once per session, with a note.
            for loaded in sorted(set(ex.contraindicated_regions) & mild):
                loaded_mild[loaded] += 1
                if f"mild_injury:{loaded}" not in e.notes:
                    add("V5", "soft", f"{ex.name} loads your {loaded}; it needs a note.", epath)
            # V11: sets, reps and RIR inside the template's ranges.
            slot = slots[int(e.slot_key.rsplit(":", 1)[1])]
            set_low = 1 if s.is_deload else slot.sets[0]
            rir = slot.rir_by_week[s.week_no - 1]
            if s.is_deload:
                rir = deload_rir(rir)
            if (
                not set_low <= e.sets <= slot.sets[1]
                or (e.rep_min, e.rep_max) != (slot.reps[0], slot.reps[1])
                or e.target_rir != rir
            ):
                add("V11", "hard", f"{ex.name}: sets, reps or effort outside the template.", epath)
            weekly_exercise_sets[(s.week_no, e.slug)] += e.sets
            day_muscle_sets[ex.primary_muscle] += e.sets
            muscle_days[(s.week_no, ex.primary_muscle)].add(s.day_no)
        for region, count in loaded_mild.items():
            if count > 1:
                add(
                    "V5",
                    "soft",
                    f"More than one exercise in this session loads your {region}.",
                    path,
                )
        for muscle, sets in day_muscle_sets.items():
            sets_by_day[muscle][s.scheduled_on] = sets

    # V8: each muscle on at most 3 days a week; beginners never on consecutive days with ≥ 6
    # sets each.
    for (week, muscle), days in muscle_days.items():
        if len(days) > MAX_DAYS_PER_MUSCLE:
            add("V8", "hard", f"{muscle} is trained on {len(days)} days in week {week}.")
    if level == 0:
        for muscle, by_date in sets_by_day.items():
            for day, sets in by_date.items():
                nxt = by_date.get(day + timedelta(days=1), 0.0)
                if sets >= BEGINNER_CONSECUTIVE_SETS and nxt >= BEGINNER_CONSECUTIVE_SETS:
                    add("V8", "hard", f"{muscle} is trained hard on two days in a row.")

    # V12: no more than 12 working sets of one exercise a week.
    for (week, slug), sets in weekly_exercise_sets.items():
        if sets > MAX_SETS_PER_EXERCISE_PER_WEEK:
            add("V12", "hard", f"{catalogue[slug].name} has {sets} sets in week {week}.")

    # V7: weekly volume per muscle.
    deload_weeks = {s.week_no for s in plan.sessions if s.is_deload}
    volume = weekly_sets(plan, catalogue)
    # The muscles a dropped pattern would have trained.
    dropped_muscles = {
        e.primary_muscle for e in catalogue.values() if e.pattern in dropped_patterns
    }
    for week in sorted({s.week_no for s in plan.sessions}):
        for muscle, (low, high) in template.weekly_volume_targets.items():
            sets = volume[week].get(muscle, 0.0)
            if sets > high:
                add("V7", "hard", f"{muscle}: {sets:g} sets in week {week}, above {high}.")
            elif sets < low and week not in deload_weeks:
                severity: Severity = "soft" if muscle in dropped_muscles else "hard"
                add("V7", severity, f"{muscle}: {sets:g} sets in week {week}, below {low}.")

    # V17 (soft): a required pattern missing for a whole week.
    required = {slot.pattern for day in template.days for slot in day.slots if slot.required}
    for week in sorted({s.week_no for s in plan.sessions}):
        present = {e.pattern for s in plan.sessions if s.week_no == week for e in s.exercises}
        for pattern in sorted(required - present):
            add("V17", "soft", f"No {pattern.replace('_', ' ')} exercise in week {week}.")


def _check_plan_step(
    plan: PlanDraft, previous: PlanDraft, catalogue: Mapping[str, Exercise], add: Add
) -> None:
    """V18: sets per muscle within ±20 % of the previous plan version (first week)."""
    new = weekly_sets(plan, catalogue).get(1, {})
    old = weekly_sets(previous, catalogue).get(1, {})
    for muscle in sorted(set(new) | set(old)):
        before, after = old.get(muscle, 0.0), new.get(muscle, 0.0)
        if before and abs(after - before) > 0.2 * before:
            add("V18", "hard", f"{muscle}: weekly sets change from {before:g} to {after:g}.")
