"""
Property tests for the targets (prd/06 §14.2): over random people, the §3.5 safety rules and V2
always hold, and the same input always gives the same result (E2).

The tolerances are the rounding steps only: kcal to 10 (±5), macros to 5 g (±2.5 g).
"""

from __future__ import annotations

from datetime import date, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from app.engine.core.energy import KCAL_FLOOR, bmi, bmr
from app.engine.core.targets import compute_targets
from app.engine.core.types import EngineInput

TODAY = date(2026, 11, 4)


@st.composite
def people(draw: st.DrawFn) -> EngineInput:
    height = draw(st.floats(145.0, 205.0))
    weight = draw(st.floats(40.0, 180.0))
    sex = draw(st.sampled_from(["male", "female", None]))
    has_lean = draw(st.booleans())
    lean = draw(st.floats(0.55, 0.9)) * weight if has_lean else None
    has_target = draw(st.booleans())
    return EngineInput(
        today=TODAY,
        sex=sex,
        age_years=draw(st.integers(18, 85)),
        height_cm=height,
        weight_kg=weight,
        lean_mass_kg=lean,
        percent_body_fat=draw(st.one_of(st.none(), st.floats(6.0, 55.0))),
        activity_level=draw(
            st.sampled_from(["sedentary", "light", "moderate", "active", "very_active"])
        ),
        goal=draw(st.sampled_from(["lose_fat", "build_muscle", "recomp", "get_fit", "maintain"])),
        target_weight_kg=draw(st.floats(40.0, 180.0)) if has_target else None,
        target_date=(TODAY + timedelta(days=draw(st.integers(-30, 400))) if has_target else None),
        experience=draw(st.sampled_from(["none", "beginner", "intermediate", "advanced"])),
        training_days_per_week=draw(st.integers(1, 7)),
        training_weekdays=None,
        session_minutes=60,
        location="gym",
        restrictions=draw(
            st.frozensets(st.sampled_from(["no_weight_loss_targets", "pregnancy_mode"]))
        ),
    )


@settings(max_examples=600, deadline=None)
@given(people())
def test_safety_rules_always_hold(inp: EngineInput) -> None:
    t = compute_targets(inp)
    tdee = t.inputs["tdee_kcal"]

    # Floor: max(sex floor, BMR).
    assert t.kcal >= max(KCAL_FLOOR[inp.sex], round(bmr(inp)[0])) - 0.5
    # A deficit is at most 25 % of TDEE and at most 1 % of body weight a week.
    deficit = tdee - t.kcal
    if deficit > 0:
        assert deficit <= 0.25 * tdee + 5
        assert deficit <= 0.01 * inp.weight_kg * 7700 / 7 + 5
    # No deficit when weight loss isn't allowed.
    blocked = (
        inp.restrictions
        or bmi(inp.weight_kg, inp.height_cm) < 18.5
        or (inp.target_weight_kg is not None and bmi(inp.target_weight_kg, inp.height_cm) < 20)
    )
    if blocked:
        assert t.goal_used not in ("lose_fat", "recomp")
        assert t.kcal >= tdee - 5
    # The surplus never exceeds the build_muscle caps.
    if deficit < 0 and t.kcal > t.inputs["floor_kcal"] + 5:
        assert -deficit <= 350 + 5


@settings(max_examples=600, deadline=None)
@given(people())
def test_macros_are_consistent(inp: EngineInput) -> None:
    t = compute_targets(inp)
    # V2: 4p + 4c + 9f within ±2 % of kcal.
    total = 4 * t.protein_g + 4 * t.carbs_g + 9 * t.fat_g
    assert abs(total - t.kcal) <= 0.02 * t.kcal
    assert t.carbs_g >= 50
    # Protein bounds: ≥ 1.2 g/kg of the reference weight, ≤ 2.5 g/kg of body weight.
    ref = t.inputs["reference_weight_kg"]
    assert t.protein_g >= 1.2 * ref - 2.5
    assert t.protein_g <= 2.5 * inp.weight_kg + 2.5
    # Fat never above 35 % of kcal.
    assert t.fat_g <= 0.35 * t.kcal / 9 + 2.5
    # Everything is rounded the way §3.4 says.
    assert t.kcal % 10 == 0
    assert t.protein_g % 5 == t.carbs_g % 5 == t.fat_g % 5 == 0


@settings(max_examples=200, deadline=None)
@given(people())
def test_the_same_input_gives_the_same_targets(inp: EngineInput) -> None:
    assert compute_targets(inp) == compute_targets(inp)


@settings(max_examples=300, deadline=None)
@given(people())
def test_the_formula_follows_lean_mass(inp: EngineInput) -> None:
    """E7: Katch-McArdle exactly when lean mass is known."""
    expected = "katch_mcardle" if inp.lean_mass_kg is not None else "mifflin_st_jeor"
    assert compute_targets(inp).method == expected
