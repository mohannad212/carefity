"""
Golden targets (prd/06 §14.1, FR-N9): 12 fixed people, every expected value worked out by hand
in the comments from the formulas in §3, never by calling the engine.

Rounding: kcal to 10, macros to 5 g (half up); carbohydrates from the rounded kcal, protein and
fat; fibre 14 g per 1,000 rounded kcal.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.engine.core.targets import compute_targets
from app.engine.core.types import EngineInput

TODAY = date(2026, 11, 4)


def person(**kw: object) -> EngineInput:
    base = EngineInput(
        today=TODAY,
        sex="male",
        age_years=30,
        height_cm=178.0,
        weight_kg=82.0,
        lean_mass_kg=None,
        percent_body_fat=None,
        activity_level="moderate",
        goal="maintain",
        target_weight_kg=None,
        target_date=None,
        experience="beginner",
        training_days_per_week=3,
        training_weekdays=None,
        session_minutes=60,
        location="gym",
    )
    return replace(base, **kw)  # type: ignore[arg-type]


CASES = [
    # 1. The spec's worked man: BMR 820 + 1112.5 − 150 + 5 = 1787.5; × 1.55 = 2770.6 → 2770.
    #    BMI 25.9 → ref 82. Protein 1.6 × 82 = 131.2 → 130. Fat max(49.2, 0.2 × 2770.6 / 9 = 61.6)
    #    → 60. Carbs (2770 − 520 − 540) / 4 = 427.5 → 430. Fibre 38.8 → 39.
    ("man_maintain", person(), (2770, 130, 430, 60, 39), "mifflin_st_jeor"),
    # 2. The same man with an InBody lean mass of 66 kg: 370 + 21.6 × 66 = 1795.6; × 1.55 = 2783.2
    #    → 2780. Fat 0.2 × 2783.2 / 9 = 61.8 → 60. Carbs (2780 − 520 − 540) / 4 = 430.
    ("man_inbody", person(lean_mass_kg=66.0), (2780, 130, 430, 60, 39), "katch_mcardle"),
    # 3. Woman 35, 165 cm, 70 kg, light, lose_fat: BMR 700 + 1031.25 − 175 − 161 = 1395.25;
    #    × 1.375 = 1918.5. BMI 25.7 → r 0.5 %: 0.005 × 70 × 1100 = 385 (< 25 % = 479.6).
    #    1533.5 → 1530 (floor 1395). Protein 2.0 × 70 = 140. Fat max(42, 34.1) = 42 → 40.
    #    Carbs (1530 − 560 − 360) / 4 = 152.5 → 155. Fibre 21.4 → 21.
    (
        "woman_lose_fat",
        person(
            sex="female",
            age_years=35,
            height_cm=165.0,
            weight_kg=70.0,
            activity_level="light",
            goal="lose_fat",
        ),
        (1530, 140, 155, 40, 21),
        "mifflin_st_jeor",
    ),
    # 4. Man 45, 180 cm, 110 kg, "sedentary" with 4 training days → moderate (1.55).
    #    BMR 1100 + 1125 − 225 + 5 = 2005; × 1.55 = 3107.75. BMI 34 → r 0.75 %: 907.5, capped at
    #    25 % = 776.9 → 2330.8 → 2330. Ref weight 27 × 1.8² = 87.48: protein 175.
    #    Fat max(66, 51.8) = 66 → 65. Carbs (2330 − 700 − 585) / 4 = 261.25 → 260. Fibre 32.6 → 33.
    (
        "man_obese_capped",
        person(
            age_years=45,
            height_cm=180.0,
            weight_kg=110.0,
            activity_level="sedentary",
            goal="lose_fat",
            training_days_per_week=4,
        ),
        (2330, 175, 260, 65, 33),
        "mifflin_st_jeor",
    ),
    # 5. Woman 28, 160 cm, 47 kg (BMI 18.4) asks for lose_fat → maintain. Light, 2 days:
    #    BMR 470 + 1000 − 140 − 161 = 1169; × 1.375 = 1607.4 → 1610. Protein 1.6 × 47 = 75.2 → 75.
    #    Fat max(28.2, 35.7) → 35. Carbs (1610 − 300 − 315) / 4 = 248.75 → 250. Fibre 22.5 → 23.
    (
        "underweight_no_deficit",
        person(
            sex="female",
            age_years=28,
            height_cm=160.0,
            weight_kg=47.0,
            activity_level="light",
            goal="lose_fat",
            training_days_per_week=2,
        ),
        (1610, 75, 250, 35, 23),
        "mifflin_st_jeor",
    ),
    # 6. Sex not stated, 40, 170 cm, 75 kg, moderate, build_muscle beginner:
    #    BMR 750 + 1062.5 − 200 − 78 = 1534.5; × 1.55 = 2378.5; +10 % (237.8 < 350) = 2616.3 → 2620.
    #    Protein 1.8 × 75 = 135. Fat 0.2 × 2616.3 / 9 = 58.1 → 60.
    #    Carbs (2620 − 540 − 540) / 4 = 385. Fibre 36.7 → 37.
    (
        "unstated_build",
        person(sex=None, age_years=40, height_cm=170.0, weight_kg=75.0, goal="build_muscle"),
        (2620, 135, 385, 60, 37),
        "mifflin_st_jeor",
    ),
    # 7. Man 25, 185 cm, 75 kg, very active, build_muscle intermediate, 5 days:
    #    BMR 750 + 1156.25 − 125 + 5 = 1786.25; × 1.9 = 3393.9; +7 % (237.6 < 250) = 3631.4 → 3630.
    #    Protein 135. Fat 0.2 × 3631.4 / 9 = 80.7 → 80. Carbs (3630 − 540 − 720) / 4 = 592.5 → 595.
    #    Fibre 50.8 → 51.
    (
        "lean_man_build",
        person(
            age_years=25,
            height_cm=185.0,
            weight_kg=75.0,
            activity_level="very_active",
            goal="build_muscle",
            experience="intermediate",
            training_days_per_week=5,
        ),
        (3630, 135, 595, 80, 51),
        "mifflin_st_jeor",
    ),
    # 8. Man 30, 175 cm, 90 kg (BMI 29.4), active, 6 days, build_muscle advanced:
    #    BMR 900 + 1093.75 − 150 + 5 = 1848.75; × 1.725 = 3189.1; +5 % (159.5 < 200)
    #    = 3348.5 → 3350. Ref 27 × 1.75² = 82.69: protein 1.8 × 82.69 = 148.8 → 150.
    #    Fat 0.2 × 3348.5 / 9 = 74.4 → 75. Carbs (3350 − 600 − 675) / 4 = 518.75 → 520.
    #    Fibre 46.9 → 47.
    (
        "advanced_build",
        person(
            height_cm=175.0,
            weight_kg=90.0,
            activity_level="active",
            goal="build_muscle",
            experience="advanced",
            training_days_per_week=6,
        ),
        (3350, 150, 520, 75, 47),
        "mifflin_st_jeor",
    ),
    # 9. Woman 32, 168 cm, 68 kg, moderate, recomp, intermediate, 30 % body fat:
    #    BMR 680 + 1050 − 160 − 161 = 1409; × 1.55 = 2184.0; × 0.95 = 2074.8 → 2070.
    #    Protein 2.0 × 68 = 136 → 135. Fat max(40.8, 46.1) → 45. Carbs (2070 − 540 − 405) / 4 =
    #    281.25 → 280. Fibre 29.0 → 29. (Recomp isn't recommended here: a note suggests
    #    build_muscle.)
    (
        "recomp_intermediate",
        person(
            sex="female",
            age_years=32,
            height_cm=168.0,
            weight_kg=68.0,
            goal="recomp",
            experience="intermediate",
            percent_body_fat=30.0,
            training_days_per_week=4,
        ),
        (2070, 135, 280, 45, 29),
        "mifflin_st_jeor",
    ),
    # 10. Woman 30, 165 cm, 80 kg, light, lose_fat to 70 kg in 10 weeks (1.25 %/week asked):
    #    allowed r 0.5 % (BMI 29.4). BMR 800 + 1031.25 − 150 − 161 = 1520.25; × 1.375 = 2090.3;
    #    − 0.005 × 80 × 1100 = 440 → 1650.3 → 1650. Ref 27 × 1.65² = 73.51: protein 147.0 → 145.
    #    Fat max(48, 36.7) = 48 → 50. Carbs (1650 − 580 − 450) / 4 = 155. Fibre 23.1 → 23.
    (
        "deadline_too_soon",
        person(
            sex="female",
            height_cm=165.0,
            weight_kg=80.0,
            activity_level="light",
            goal="lose_fat",
            target_weight_kg=70.0,
            target_date=TODAY + timedelta(days=70),
        ),
        (1650, 145, 155, 50, 23),
        "mifflin_st_jeor",
    ),
    # 11. Woman 29, 170 cm, 65 kg, lose_fat under pregnancy_mode → maintain:
    #    BMR 650 + 1062.5 − 145 − 161 = 1406.5; × 1.55 = 2180.1 → 2180. Protein 104 → 105.
    #    Fat 0.2 × 2180.1 / 9 = 48.4 → 50. Carbs (2180 − 420 − 450) / 4 = 327.5 → 330.
    #    Fibre 30.5 → 31.
    (
        "pregnancy_no_deficit",
        person(
            sex="female",
            age_years=29,
            height_cm=170.0,
            weight_kg=65.0,
            goal="lose_fat",
            restrictions=frozenset({"pregnancy_mode"}),
        ),
        (2180, 105, 330, 50, 31),
        "mifflin_st_jeor",
    ),
    # 12. Woman 70, 152 cm, 52 kg, sedentary, lose_fat, 2 days: BMR 520 + 950 − 350 − 161 = 959;
    #    × 1.2 = 1150.8; − 286 = 864.8 → raised to the 1,200 floor. Protein 104 → 105.
    #    Fat max(31.2, 26.7) = 31.2 → 30. Carbs (1200 − 420 − 270) / 4 = 127.5 → 130.
    #    Fibre 16.8 → 17.
    (
        "floor_woman",
        person(
            sex="female",
            age_years=70,
            height_cm=152.0,
            weight_kg=52.0,
            activity_level="sedentary",
            goal="lose_fat",
            training_days_per_week=2,
        ),
        (1200, 105, 130, 30, 17),
        "mifflin_st_jeor",
    ),
]


@pytest.mark.parametrize(("name", "inp", "expected", "method"), CASES, ids=[c[0] for c in CASES])
def test_golden(name: str, inp: EngineInput, expected: tuple[int, ...], method: str) -> None:
    t = compute_targets(inp)
    assert (t.kcal, t.protein_g, t.carbs_g, t.fat_g, t.fibre_g) == expected
    assert t.method == method


def test_notes_explain_the_adjustments() -> None:
    by_name = {name: compute_targets(inp) for name, inp, _, _ in CASES}
    assert "activity_level_raised_for_training_days" in by_name["man_obese_capped"].notes
    assert "deficit_capped_at_25_percent" in by_name["man_obese_capped"].notes
    assert by_name["underweight_no_deficit"].goal_used == "maintain"
    assert "weight_loss_not_allowed:bmi_below_18_5" in by_name["underweight_no_deficit"].notes
    assert "weight_loss_not_allowed:restriction" in by_name["pregnancy_no_deficit"].notes
    assert "recomp_not_recommended:suggest_build_muscle" in by_name["recomp_intermediate"].notes
    assert "raised_to_floor" in by_name["floor_woman"].notes


def test_a_deadline_never_raises_the_rate() -> None:
    # 10 kg at 0.5 % of 80 kg = 0.4 kg/week → 25 weeks = 175 days from today.
    t = compute_targets(CASES[9][1])
    assert t.inputs["rate_per_week"] == pytest.approx(0.005)
    assert t.realistic_target_date == TODAY + timedelta(days=175)
    assert "target_date_too_soon" in t.notes


def test_a_slower_deadline_slows_the_rate() -> None:
    # 5 kg in 25 weeks from 80 kg = 0.25 %/week, slower than the allowed 0.5 %.
    inp = replace(CASES[9][1], target_weight_kg=75.0, target_date=TODAY + timedelta(days=175))
    t = compute_targets(inp)
    assert t.inputs["rate_per_week"] == pytest.approx(5 / 25 / 80)
    assert t.realistic_target_date is None


def test_a_target_below_bmi_20_blocks_the_deficit() -> None:
    # 165 cm: BMI 20 is 54.45 kg.
    inp = replace(CASES[2][1], target_weight_kg=54.0)
    t = compute_targets(inp)
    assert t.goal_used == "maintain"
    assert "weight_loss_not_allowed:target_below_bmi_20" in t.notes


def test_the_explanation_names_the_formula_and_inputs() -> None:
    """F15: the stored inputs answer "why is my target X?"."""
    t = compute_targets(CASES[1][1])
    assert t.inputs["formula"] == "katch_mcardle"
    assert t.inputs["lean_mass_kg"] == 66.0
    assert t.inputs["bmr_kcal"] == pytest.approx(1795.6)
    assert t.inputs["pal"] == 1.55
    assert t.inputs["engine_version"]
