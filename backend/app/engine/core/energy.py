"""
app/engine/core/energy.py
=========================

WHY THIS FILE EXISTS
--------------------
Resting energy, daily expenditure and the goal adjustment (prd/06 §3.1–§3.3), with the hard
safety rules of §3.5 (E9). GP2 had one static formula (F15); this one uses the user's lean mass
when a recent InBody reading gives it (E7).

HOW IT WORKS
------------
1. **BMR:** Katch-McArdle `370 + 21.6 × LBM` with lean mass, else Mifflin-St Jeor
   `10W + 6.25H − 5A + s` (s = +5 male, −161 female, −78 not stated).
2. **TDEE = BMR × PAL.** If the chosen activity level is below what the planned training days
   imply, the implied level is used and a note says so (the consistency rule, §3.2).
3. **The goal.** Weight-loss goals (`lose_fat`, and `recomp`, which is a small deficit) become
   `maintain` when BMI < 18.5, the target weight is below BMI 20, or a restriction forbids it.
   `lose_fat` takes `r` = 0.5 % of body weight a week (0.75 % at BMI ≥ 30 or high body fat),
   slower if the deadline allows, never above 1 %; the deficit is capped at 25 % of TDEE.
   A deadline never raises the rate: it only produces `realistic_target_date`.
4. **The floor:** `max(1500 male / 1200 female / 1350 not stated, round(BMR))`.

Every value here is unrounded; `targets.py` rounds and records them (§3.4).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.engine.core.types import ActivityLevel, EngineInput, Goal, Sex

KCAL_PER_KG = 7700.0  # the conventional energy of fat-dominant loss (§3.3)
DEFAULT_RATE = 0.005  # of body weight per week
HIGHER_RATE = 0.0075  # BMI ≥ 30 or high body fat
MAX_RATE = 0.010
MAX_DEFICIT_FRACTION = 0.25
RECOMP_FACTOR = 0.95

PAL: dict[ActivityLevel, float] = {
    "sedentary": 1.20,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
    "very_active": 1.90,
}
_LEVEL_ORDER: tuple[ActivityLevel, ...] = (
    "sedentary",
    "light",
    "moderate",
    "active",
    "very_active",
)

# build_muscle: (surplus fraction, cap in kcal) by experience; `none` counts as beginner.
SURPLUS: dict[str, tuple[float, float]] = {
    "beginner": (0.10, 350.0),
    "intermediate": (0.07, 250.0),
    "advanced": (0.05, 200.0),
}

KCAL_FLOOR: dict[Sex | None, float] = {"male": 1500.0, "female": 1200.0, None: 1350.0}

# Body fat at or above which the higher loss rate applies (§3.3), and recomp makes sense.
HIGH_BODY_FAT_FOR_RATE: dict[Sex | None, float] = {"male": 30.0, "female": 38.0, None: 34.0}
RECOMP_BODY_FAT: dict[Sex | None, float] = {"male": 25.0, "female": 32.0, None: 28.5}

NO_DEFICIT_RESTRICTIONS = frozenset({"no_weight_loss_targets", "pregnancy_mode"})


@dataclass(frozen=True)
class Energy:
    bmr: float
    bmr_method: str  # 'katch_mcardle' | 'mifflin_st_jeor'
    activity_level_chosen: ActivityLevel
    activity_level_used: ActivityLevel
    pal: float
    tdee: float
    goal_chosen: Goal
    goal_used: Goal
    rate_per_week: float | None  # lose_fat only: fraction of body weight
    kcal: float  # after the goal adjustment and the floor, unrounded
    floor_kcal: float
    realistic_target_date: date | None
    notes: tuple[str, ...] = field(default=())


def bmi(weight_kg: float, height_cm: float) -> float:
    return weight_kg / (height_cm / 100.0) ** 2


def bmr(inp: EngineInput) -> tuple[float, str]:
    """Resting energy in kcal/day and the formula used (E7)."""
    if inp.lean_mass_kg is not None:
        return 370.0 + 21.6 * inp.lean_mass_kg, "katch_mcardle"
    s = {"male": 5.0, "female": -161.0, None: -78.0}[inp.sex]
    return (
        10.0 * inp.weight_kg + 6.25 * inp.height_cm - 5.0 * inp.age_years + s,
        "mifflin_st_jeor",
    )


def implied_activity_level(training_days_per_week: int) -> ActivityLevel:
    """The lowest level the planned training days are consistent with (§3.2).

    Up to 3 days doesn't imply more than the user said (a desk job with 3 sessions can honestly
    be "sedentary"); 4–5 days imply moderate; 6–7 days imply active.
    """
    if training_days_per_week >= 6:
        return "active"
    if training_days_per_week >= 4:
        return "moderate"
    return "sedentary"


def floor_kcal(sex: Sex | None, bmr_kcal: float) -> float:
    return max(KCAL_FLOOR[sex], float(round(bmr_kcal)))


def _weight_loss_blocked(inp: EngineInput) -> str | None:
    """Why a deficit isn't allowed for this user, or None (§3.5)."""
    if inp.restrictions & NO_DEFICIT_RESTRICTIONS:
        return "restriction"
    if bmi(inp.weight_kg, inp.height_cm) < 18.5:
        return "bmi_below_18_5"
    if inp.target_weight_kg is not None and bmi(inp.target_weight_kg, inp.height_cm) < 20.0:
        return "target_below_bmi_20"
    return None


def _allowed_rate(inp: EngineInput) -> float:
    high_fat = (
        inp.percent_body_fat is not None and inp.percent_body_fat >= HIGH_BODY_FAT_FOR_RATE[inp.sex]
    )
    rate = HIGHER_RATE if bmi(inp.weight_kg, inp.height_cm) >= 30.0 or high_fat else DEFAULT_RATE
    return min(rate, MAX_RATE)


def _deadline(inp: EngineInput, allowed: float) -> tuple[float, date | None, str | None]:
    """The rate to use, the realistic date when the deadline is too fast, and a note."""
    if inp.target_weight_kg is None or inp.target_date is None:
        return allowed, None, None
    to_lose = inp.weight_kg - inp.target_weight_kg
    days = (inp.target_date - inp.today).days
    if to_lose <= 0 or days <= 0:
        return allowed, None, None
    required = to_lose / (days / 7.0) / inp.weight_kg
    if required <= allowed:
        return required, None, "rate_from_target_date"
    weeks_needed = to_lose / (allowed * inp.weight_kg)
    return allowed, inp.today + timedelta(days=math.ceil(weeks_needed * 7)), "target_date_too_soon"


def compute_energy(inp: EngineInput, tdee_override: float | None = None) -> Energy:
    """The energy chain. `tdee_override` is the adaptive estimate (§3.6): the goal adjustment
    and every limit of §3.5 then apply to it instead of to the formula's TDEE."""
    notes: list[str] = []
    resting, method = bmr(inp)

    implied = implied_activity_level(inp.training_days_per_week)
    level = inp.activity_level
    if _LEVEL_ORDER.index(implied) > _LEVEL_ORDER.index(level):
        level = implied
        notes.append("activity_level_raised_for_training_days")
    tdee = resting * PAL[level] if tdee_override is None else tdee_override

    goal: Goal = inp.goal
    if goal in ("lose_fat", "recomp"):
        blocked = _weight_loss_blocked(inp)
        if blocked is not None:
            goal = "maintain"
            notes.append(f"weight_loss_not_allowed:{blocked}")

    rate: float | None = None
    realistic: date | None = None
    if goal == "lose_fat":
        rate, realistic, note = _deadline(inp, _allowed_rate(inp))
        if note:
            notes.append(note)
        deficit = rate * inp.weight_kg * KCAL_PER_KG / 7.0
        if deficit > MAX_DEFICIT_FRACTION * tdee:
            deficit = MAX_DEFICIT_FRACTION * tdee
            notes.append("deficit_capped_at_25_percent")
        kcal = tdee - deficit
    elif goal == "build_muscle":
        level_key = "beginner" if inp.experience in ("none", "beginner") else inp.experience
        fraction, cap = SURPLUS[level_key]
        kcal = tdee + min(tdee * fraction, cap)
    elif goal == "recomp":
        kcal = tdee * RECOMP_FACTOR
        suits = inp.experience in ("none", "beginner") or (
            inp.percent_body_fat is not None and inp.percent_body_fat >= RECOMP_BODY_FAT[inp.sex]
        )
        if not suits:
            better = "lose_fat" if bmi(inp.weight_kg, inp.height_cm) >= 25.0 else "build_muscle"
            notes.append(f"recomp_not_recommended:suggest_{better}")
    else:
        kcal = tdee

    floor = floor_kcal(inp.sex, resting)
    if kcal < floor:
        kcal = floor
        notes.append("raised_to_floor")

    return Energy(
        bmr=resting,
        bmr_method=method,
        activity_level_chosen=inp.activity_level,
        activity_level_used=level,
        pal=PAL[level],
        tdee=tdee,
        goal_chosen=inp.goal,
        goal_used=goal,
        rate_per_week=rate,
        kcal=kcal,
        floor_kcal=floor,
        realistic_target_date=realistic,
        notes=tuple(notes),
    )
