"""
Session-to-session progression (prd/06 §9, FR-T3/T4): the double-progression rules, the
increments by equipment, bodyweight progressions, the reduction after two hard sessions,
Epley with RIR, related-exercise seeding, and 10 scripted sessions end to end.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from app.engine.content import EQUIPMENT, load_content
from app.engine.core.plan_builder import build_starter_plan
from app.engine.core.progression import best_e1rm, e1rm, equipment_class, increment, suggest
from app.engine.core.types import EngineInput, SetLog, TrainingHistory

CONTENT = load_content()
EX = CONTENT.exercises


def sets(*reps: int, load: float | None = 60.0, rir: int | None = 2) -> tuple[SetLog, ...]:
    return tuple(SetLog(reps=r, load_kg=load, rir=rir) for r in reps)


def run(slug: str, history, *, n: int = 3, rep_min: int = 8, rep_max: int = 10, rir: int = 2):  # type: ignore[no-untyped-def]
    return suggest(
        EX[slug],
        sets=n,
        rep_min=rep_min,
        rep_max=rep_max,
        target_rir=rir,
        history=history,
        catalogue=EX,
    )


def test_the_spec_example_holds_the_load_and_adds_a_rep() -> None:
    """'Last time 60 kg × 10, 10, 9 → today 60 kg, aim for 10, 10, 10' (§9.2)."""
    s = run("barbell_bench_press", [sets(10, 10, 9)])
    assert (s.action, s.load_kg, s.target_reps) == ("hold", 60.0, (10, 10, 10))
    assert s.last == sets(10, 10, 9)


@pytest.mark.parametrize(
    ("slug", "expected"),
    [
        ("back_squat", 65.0),  # barbell, lower body: +5
        ("romanian_deadlift", 65.0),  # barbell, hinge: +5
        ("barbell_bench_press", 62.5),  # barbell, upper body: +2.5
        ("dumbbell_bench_press", 62.0),  # dumbbells: the next pair, +2 per dumbbell
        ("kettlebell_deadlift", 64.0),  # kettlebells: the next bell, +4
        ("leg_press", 65.0),  # machines: the next stack step
        ("lat_pulldown", 65.0),  # cables count as a stack
    ],
)
def test_every_set_at_the_top_of_the_range_raises_the_load(slug: str, expected: float) -> None:
    s = run(slug, [sets(10, 10, 10, rir=2)])
    assert (s.action, s.load_kg, s.target_reps) == ("increase", expected, (8, 8, 8))


def test_the_top_of_the_range_with_too_little_effort_left_still_counts() -> None:
    # RIR above the target (3 > 2) means the sets were easier than prescribed: still hold.
    assert run("back_squat", [sets(10, 10, 10, rir=3)]).action == "hold"
    # No RIR logged: reps alone decide.
    assert run("back_squat", [sets(10, 10, 10, rir=None)]).action == "increase"


def test_two_hard_sessions_in_a_row_reduce_the_load() -> None:
    hard = sets(6, 6, 5, load=100.0, rir=0)
    s = run("back_squat", [hard, hard])
    assert (s.action, s.load_kg, s.target_reps) == ("reduce", 90.0, (8, 8, 8))
    # One hard session alone isn't enough.
    assert run("back_squat", [hard, sets(9, 9, 8, load=100.0)]).action == "hold"
    # A small load still drops by at least one step.
    light = sets(5, 5, 5, load=20.0, rir=0)
    assert run("barbell_bench_press", [light, light]).load_kg == 17.5


def test_bodyweight_progresses_reps_then_the_harder_exercise() -> None:
    s = run("push_up", [sets(10, 9, 8, load=None)], rep_max=10)
    assert (s.action, s.load_kg, s.target_reps) == ("progress_reps", None, (11, 10, 9))
    # Up to rep_max + 4 = 14; at 14, 14, 14 the catalogue's next exercise is suggested.
    s = run("incline_push_up", [sets(14, 14, 14, load=None)], rep_max=10)
    assert (s.action, s.progression_next) == ("progress_exercise", "push_up")
    # Nothing harder in the catalogue: stay at the cap.
    s = run("decline_push_up", [sets(14, 14, 14, load=None)], rep_max=10)
    assert (s.action, s.target_reps) == ("progress_reps", (14, 14, 14))


def test_no_load_is_ever_invented() -> None:
    s = run("back_squat", [])
    assert (s.action, s.load_kg, s.last) == ("no_history", None, None)


def test_a_related_exercise_seeds_a_starting_suggestion_at_80_percent() -> None:
    related = {"dumbbell_floor_press": sets(10, 10, load=20.0)}
    s = suggest(
        EX["dumbbell_bench_press"],
        sets=3,
        rep_min=8,
        rep_max=12,
        target_rir=2,
        history=[],
        related=related,
        catalogue=EX,
    )
    assert (s.action, s.load_kg, s.seeded_from) == ("seed_related", 16.0, "dumbbell_floor_press")
    # A different equipment class doesn't count as related.
    other = {"machine_chest_press": sets(10, 10, load=50.0)}
    s = suggest(
        EX["dumbbell_bench_press"],
        sets=3,
        rep_min=8,
        rep_max=12,
        target_rir=2,
        history=[],
        related=other,
        catalogue=EX,
    )
    assert s.action == "no_history"


def test_epley_with_rir() -> None:
    assert e1rm(100.0, 5, 2) == pytest.approx(100 * (1 + 7 / 30))
    assert e1rm(100.0, 10, 2) == pytest.approx(140.0)
    assert e1rm(100.0, 10, 3) is None  # reps + rir > 12
    assert e1rm(100.0, 8, None) == pytest.approx(100 * (1 + 8 / 30))
    assert best_e1rm(sets(10, 5, load=100.0, rir=1)) == pytest.approx(100 * (1 + 11 / 30))


def test_equipment_classes() -> None:
    assert equipment_class(EX["pull_up"]) == "bodyweight"
    assert equipment_class(EX["band_row"]) == "bodyweight"
    assert equipment_class(EX["seated_cable_row"]) == "machine"
    assert increment(EX["push_up"]) == 0.0


def test_fr_t3_t4_ten_scripted_sessions() -> None:
    """A user's barbell back squat over 10 sessions, range 8–10, target RIR 2."""
    script = [
        # (what they logged, expected action, expected load for the next session)
        (sets(8, 8, 8, load=60.0), "hold", 60.0),
        (sets(9, 9, 8, load=60.0), "hold", 60.0),
        (sets(10, 10, 9, load=60.0), "hold", 60.0),
        (sets(10, 10, 10, load=60.0), "increase", 65.0),
        (sets(8, 8, 7, load=65.0), "hold", 65.0),
        (sets(10, 10, 10, load=65.0), "increase", 70.0),
        (sets(7, 6, 6, load=70.0, rir=0), "hold", 70.0),  # one hard session: hold
        # Two in a row: −10 % is 63 kg, rounded to the 5 kg step: 65 (−7 %, inside §9.1's 5–10 %).
        (sets(6, 6, 5, load=70.0, rir=0), "reduce", 65.0),
        (sets(9, 9, 9, load=65.0), "hold", 65.0),
        (sets(10, 10, 10, load=65.0), "increase", 70.0),
    ]
    history: list[tuple[SetLog, ...]] = []
    for logged, action, load in script:
        history.insert(0, logged)
        s = run("back_squat", history)
        assert (s.action, s.load_kg) == (action, load), logged


def test_the_starter_plan_suggests_loads_only_from_history() -> None:
    base = EngineInput(
        today=date(2026, 11, 4),
        sex="male",
        age_years=30,
        height_cm=180.0,
        weight_kg=80.0,
        lean_mass_kg=None,
        percent_body_fat=None,
        activity_level="moderate",
        goal="build_muscle",
        target_weight_kg=None,
        target_date=None,
        experience="beginner",
        training_days_per_week=3,
        training_weekdays=None,
        session_minutes=45,
        location="gym",
        equipment=frozenset(EQUIPMENT),
    )
    history = TrainingHistory(
        known_exercise_slugs=frozenset({"goblet_squat", "dumbbell_floor_press"}),
        sessions={
            "goblet_squat": (sets(12, 12, 12, load=24.0, rir=3),),
            "dumbbell_floor_press": (sets(10, 10, load=20.0),),
        },
    )
    plan = build_starter_plan(
        replace(base, history=history), CONTENT.templates, EX, CONTENT.fallbacks, user_key="u"
    )
    by_slug = {e.slug: e for s in plan.sessions for e in s.exercises}
    # 12 reps at RIR 3 against a 8–12 range and target RIR 3: every set at the top → +2 kg.
    assert by_slug["goblet_squat"].load_kg_suggested == 26.0
    # Never done, but the floor press is related: 80 % of 20 kg, a starting suggestion.
    assert by_slug["dumbbell_bench_press"].load_kg_suggested == 16.0
    assert "starting_suggestion" in by_slug["dumbbell_bench_press"].notes
    # Nothing related for the cable row: no load.
    assert by_slug["seated_cable_row"].load_kg_suggested is None
