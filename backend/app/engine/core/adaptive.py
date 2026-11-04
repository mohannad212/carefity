"""
app/engine/core/adaptive.py
===========================

WHY THIS FILE EXISTS
--------------------
The adaptive expenditure estimate (prd/06 §3.6, E8, Pro only): what the user really burns,
worked out from what they logged and what their weight did, so a target that was too high or
too low corrects itself. It runs once a week (`weekly.py`, the Sunday-night job).

HOW IT WORKS
------------
1. **Enough data**, in the 21 days ending today, all of: at least 14 *complete* intake days
   (2+ meals, or kcal ≥ 60 % of that day's target) and at least 8 weigh-ins spanning 14 days.
   Without it the previous estimate stands (`flag: not_enough_data`).
2. **Slope** `s` (kg/day): a least-squares line through the daily weigh-in means in the window.
   The spec says "of the trend weight"; the EWMA (α = 0.10) lags a steady loss by ~10 days, so
   its slope over a user's first weeks is ~40 % short and the estimate misses by more than the
   ±7 % §14.4 allows. A straight line through the raw means is unbiased and already smooths
   the day-to-day noise (prd/06 Resolved questions, M5 S8).
3. `TDEE_obs = mean(kcal on complete days) − s × 7700`;
   `conf = min(1, complete/21) × min(1, weigh_ins/12)`;
   `TDEE_est = conf × TDEE_obs + (1 − conf) × TDEE_prev` (the formula TDEE the first time).
4. **Plausible?** `TDEE_est` must lie in `[0.75, 1.35] × TDEE_formula`; otherwise the previous
   estimate is kept and `flag: check_logging` asks the review to check for missed logs.
5. **The target** (`adaptive_targets`): the goal adjustment and every floor of §3.5 applied to
   `TDEE_est`, then limited to ±150 kcal from the current target (`targets.py` does the macros).

Pure: dates and data come in as arguments (E2).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

from app.engine.core.energy import KCAL_PER_KG
from app.engine.core.targets import Targets, compute_targets
from app.engine.core.trend import daily_means
from app.engine.core.types import EngineInput

WINDOW_DAYS = 21
MIN_COMPLETE_DAYS = 14
MIN_WEIGH_INS = 8
MIN_SPAN_DAYS = 14
FULL_WEIGH_INS = 12
COMPLETE_MEALS = 2
COMPLETE_FRACTION = 0.60
PLAUSIBLE = (0.75, 1.35)
MAX_WEEKLY_CHANGE_KCAL = 150


@dataclass(frozen=True)
class IntakeDay:
    local_date: date
    kcal: float
    meals: int
    target_kcal: float | None


@dataclass(frozen=True)
class Estimate:
    tdee_kcal: float  # the estimate to use from now on (the previous one if this week failed)
    confidence: float
    applied: bool  # a new estimate was made this week and passed the plausibility check
    flag: str | None  # 'not_enough_data' | 'check_logging' | None
    complete_days: int
    weigh_ins: int
    slope_kg_per_day: float | None
    tdee_observed_kcal: float | None


def is_complete(day: IntakeDay) -> bool:
    """A day the user logged properly (§3.6): 2+ meals, or ≥ 60 % of that day's target."""
    if day.meals >= COMPLETE_MEALS:
        return True
    return (
        day.target_kcal is not None
        and day.target_kcal > 0
        and day.kcal >= (COMPLETE_FRACTION * day.target_kcal)
    )


def slope(points: Sequence[tuple[date, float]]) -> float:
    """Least-squares slope in kg/day."""
    origin = points[0][0]
    xs = [float((d - origin).days) for d, _ in points]
    ys = [kg for _, kg in points]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx if sxx else 0.0


def estimate(
    today: date,
    intake: Sequence[IntakeDay],
    weigh_ins: Sequence[tuple[date, float]],
    tdee_formula: float,
    tdee_previous: float | None,
) -> Estimate:
    start = today - timedelta(days=WINDOW_DAYS - 1)
    previous = tdee_previous if tdee_previous is not None else tdee_formula
    days = [d for d in intake if start <= d.local_date <= today and is_complete(d)]
    weights = [(d, kg) for d, kg in daily_means(weigh_ins) if start <= d <= today]
    raw_count = sum(1 for d, _ in weigh_ins if start <= d <= today)
    span = (weights[-1][0] - weights[0][0]).days if weights else 0

    if len(days) < MIN_COMPLETE_DAYS or raw_count < MIN_WEIGH_INS or span < MIN_SPAN_DAYS:
        return Estimate(previous, 0.0, False, "not_enough_data", len(days), raw_count, None, None)

    s = slope(weights)
    observed = sum(d.kcal for d in days) / len(days) - s * KCAL_PER_KG
    conf = min(1.0, len(days) / WINDOW_DAYS) * min(1.0, raw_count / FULL_WEIGH_INS)
    est = conf * observed + (1.0 - conf) * previous
    low, high = PLAUSIBLE[0] * tdee_formula, PLAUSIBLE[1] * tdee_formula
    if not low <= est <= high:
        return Estimate(previous, conf, False, "check_logging", len(days), raw_count, s, observed)
    return Estimate(est, conf, True, None, len(days), raw_count, s, observed)


def limit_change(new_kcal: float, current_kcal: float, floor: float) -> float:
    """At most ±150 kcal from the current target in one week, never below the floor (§3.5)."""
    low = current_kcal - MAX_WEEKLY_CHANGE_KCAL
    high = current_kcal + MAX_WEEKLY_CHANGE_KCAL
    return max(floor, min(high, max(low, new_kcal)))


def adaptive_targets(inp: EngineInput, est: Estimate, current_kcal: float) -> Targets:
    """The target from the estimate: the goal adjustment on `TDEE_est`, limited to ±150 kcal."""
    goal_based = compute_targets(inp, tdee_override=est.tdee_kcal)
    floor = float(goal_based.inputs["floor_kcal"])
    kcal = limit_change(float(goal_based.kcal), current_kcal, floor)
    targets = compute_targets(inp, tdee_override=est.tdee_kcal, kcal_override=kcal)
    inputs = {
        **targets.inputs,
        "adaptive": {
            "tdee_estimate_kcal": round(est.tdee_kcal, 1),
            "tdee_observed_kcal": (
                round(est.tdee_observed_kcal, 1) if est.tdee_observed_kcal is not None else None
            ),
            "confidence": round(est.confidence, 3),
            "slope_kg_per_day": est.slope_kg_per_day,
            "complete_days": est.complete_days,
            "weigh_ins": est.weigh_ins,
            "goal_based_kcal": goal_based.kcal,
            "current_kcal": current_kcal,
            "limited": kcal != goal_based.kcal,
        },
    }
    return replace(targets, method="adaptive", inputs=inputs)
