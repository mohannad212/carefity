"""
The adaptive expenditure estimate (prd/06 §3.6, §14.4, E8).

Synthetic users with a known true TDEE eat a known amount, log it with ±10 % daily noise and
15 % systematic under-logging, and weigh in every morning with σ = 0.2 kg of scatter. After 21
days the estimate lands within ±7 % of the *effective* TDEE (what their logged intake would be
at maintenance) for at least 93 % of 300 users per scenario, with a median error under 3 %.
It is a statistical claim: 21 noisy weigh-ins leave a slope error of ~45 kcal/day at that
scatter, so a few users always land outside (prd/06 Resolved questions, M5 S8). The target
it sets never moves more than 150 kcal in a week.
"""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.engine.core.adaptive import (
    MAX_WEEKLY_CHANGE_KCAL,
    IntakeDay,
    adaptive_targets,
    estimate,
    is_complete,
    limit_change,
)
from app.engine.core.energy import KCAL_PER_KG
from app.engine.core.targets import compute_targets
from app.engine.core.types import EngineInput

TODAY = date(2026, 11, 1)  # a Sunday


def person(**kw: object) -> EngineInput:
    base = EngineInput(
        today=TODAY,
        sex="male",
        age_years=35,
        height_cm=180.0,
        weight_kg=90.0,
        lean_mass_kg=None,
        percent_body_fat=None,
        activity_level="moderate",
        goal="lose_fat",
        target_weight_kg=None,
        target_date=None,
        experience="beginner",
        training_days_per_week=3,
        training_weekdays=None,
        session_minutes=45,
        location="gym",
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def simulate(
    true_tdee: float,
    eats: float,
    days: int,
    seed: int,
    underlog: float = 0.15,
    start_kg: float = 90.0,
    weigh_every: int = 1,
    scatter: float = 0.2,
):  # type: ignore[no-untyped-def]
    """`days` days ending today: the logged intake and the weigh-ins."""
    rng = random.Random(seed)
    intake, weigh_ins = [], []
    kg = start_kg
    for i in range(days):
        day = TODAY - timedelta(days=days - 1 - i)
        true_eaten = eats * (1 + rng.uniform(-0.05, 0.05))
        kg += (true_eaten - true_tdee) / KCAL_PER_KG
        logged = true_eaten * (1 - underlog) * (1 + rng.uniform(-0.10, 0.10))
        intake.append(IntakeDay(day, logged, 3, 2000.0))
        if i % weigh_every == 0:
            weigh_ins.append((day, kg + rng.gauss(0, scatter)))
    return intake, weigh_ins, eats * (1 - underlog)


@pytest.mark.parametrize(
    ("true_tdee", "eats"),
    [(2600, 2100), (2400, 2400), (2300, 2500), (3000, 2400)],  # losing, steady, gaining, fast loss
)
def test_converges_within_7_percent_of_effective_tdee_in_21_days(true_tdee, eats) -> None:  # type: ignore[no-untyped-def]
    errors = []
    for seed in range(300):
        intake, weigh_ins, _ = simulate(true_tdee, eats, 21, seed)
        # What the logs say they'd eat at maintenance: true TDEE minus the under-logged share.
        effective = true_tdee - 0.15 * eats
        est = estimate(TODAY, intake, weigh_ins, tdee_formula=true_tdee, tdee_previous=None)
        errors.append(abs(est.tdee_kcal - effective) / effective)
    errors.sort()
    assert sum(e <= 0.07 for e in errors) / len(errors) >= 0.93
    assert errors[len(errors) // 2] < 0.03


def test_not_enough_data_keeps_the_previous_estimate() -> None:
    intake, weigh_ins, _ = simulate(2500, 2000, 21, 1)
    est = estimate(TODAY, intake[:10], weigh_ins, 2500, tdee_previous=2450)
    assert (est.applied, est.flag, est.tdee_kcal) == (False, "not_enough_data", 2450)
    # 8 weigh-ins are needed, spanning 14 days.
    est = estimate(TODAY, intake, weigh_ins[-7:], 2500, None)
    assert est.flag == "not_enough_data" and est.tdee_kcal == 2500


def test_an_implausible_estimate_is_flagged_and_ignored() -> None:
    intake, weigh_ins, _ = simulate(2500, 2000, 21, 2, underlog=0.6)  # most food unlogged
    est = estimate(TODAY, intake, weigh_ins, tdee_formula=2500, tdee_previous=2480)
    assert (est.applied, est.flag, est.tdee_kcal) == (False, "check_logging", 2480)


def test_confidence_blends_with_the_previous_estimate() -> None:
    intake, weigh_ins, _ = simulate(2500, 2000, 21, 3, weigh_every=2)  # 11 weigh-ins
    full = estimate(TODAY, intake, weigh_ins, 2500, None)
    assert full.confidence == pytest.approx(11 / 12)
    assert full.tdee_kcal == pytest.approx(
        full.confidence * full.tdee_observed_kcal + (1 - full.confidence) * 2500  # type: ignore[operator]
    )


def test_a_complete_day() -> None:
    assert is_complete(IntakeDay(TODAY, 300, 2, None))
    assert is_complete(IntakeDay(TODAY, 1300, 1, 2000))
    assert not is_complete(IntakeDay(TODAY, 1100, 1, 2000))
    assert not is_complete(IntakeDay(TODAY, 1100, 1, None))


@settings(max_examples=200, deadline=None)
@given(new=st.floats(800, 5000), current=st.floats(1200, 4000), floor=st.floats(1200, 1900))
def test_the_target_moves_at_most_150_a_week_and_never_below_the_floor(new, current, floor) -> None:  # type: ignore[no-untyped-def]  # noqa: E501
    limited = limit_change(new, current, floor)
    assert limited >= floor
    # Only the floor may move it further (a current target below today's floor).
    assert abs(limited - current) <= MAX_WEEKLY_CHANGE_KCAL + 1e-9 or limited == floor


@pytest.mark.parametrize("seed", range(6))
def test_weekly_targets_over_6_weeks_move_at_most_150_and_stay_above_the_floor(seed) -> None:  # type: ignore[no-untyped-def]
    inp = person()
    current = float(compute_targets(inp).kcal)
    rng = random.Random(seed)
    true_tdee = rng.uniform(2200, 3200)
    for week in range(6):
        intake, weigh_ins, _ = simulate(true_tdee, current, 21, seed * 10 + week)
        est = estimate(
            TODAY, intake, weigh_ins, float(compute_targets(inp).inputs["tdee_kcal"]), None
        )
        targets = adaptive_targets(inp, est, current)
        assert abs(targets.kcal - current) <= MAX_WEEKLY_CHANGE_KCAL + 10  # rounding to 10 kcal
        assert targets.kcal >= targets.inputs["floor_kcal"]
        assert targets.method == "adaptive" and targets.inputs["tdee_source"] == "adaptive"
        current = float(targets.kcal)


def test_the_goal_adjustment_applies_to_the_estimate() -> None:
    inp = person(goal="lose_fat")
    intake, weigh_ins, _ = simulate(2700, 2700, 21, 5, underlog=0.0)
    est = estimate(TODAY, intake, weigh_ins, 2600, None)
    goal_based = compute_targets(inp, tdee_override=est.tdee_kcal)
    # 0.5 %/week of 90 kg = 0.45 kg/week ≈ 495 kcal/day below the estimate.
    assert goal_based.kcal == pytest.approx(est.tdee_kcal - 0.005 * 90 * KCAL_PER_KG / 7, abs=10)
    limited = adaptive_targets(inp, est, current_kcal=2400)
    assert limited.inputs["adaptive"]["goal_based_kcal"] == goal_based.kcal
