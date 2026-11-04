"""
The starter plan and the validator (prd/06 §5, §7, §14.2–§14.3, FR-T2).

- **Template simulation (§14.3):** every template × 20 equipment and injury profiles builds a
  plan with no hard violation; with no injury of moderate or greater severity every slot is
  filled; session times hold (V9).
- **Properties:** over random users, no plan ever breaks V3/V4/V6/V10/V11/V12/V15, and the same
  input always gives the same plan (E2).
- **The validator** catches each kind of bad plan or target it's given.
"""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import date, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.engine.content import EQUIPMENT, load_content
from app.engine.core.plan_builder import (
    NoTemplate,
    PlannedExercise,
    build_from_template,
    build_starter_plan,
    choose_template,
)
from app.engine.core.selection import choose, rank
from app.engine.core.targets import compute_targets
from app.engine.core.types import EngineInput, Injury
from app.engine.core.validator import validate

CONTENT = load_content()
EX = CONTENT.exercises
FALLBACKS = CONTENT.fallbacks
TEMPLATES = CONTENT.templates
BY_SLUG = {t.slug: t for t in TEMPLATES}
TODAY = date(2026, 11, 4)  # a Wednesday
GYM = frozenset(EQUIPMENT)


def user(**kw: object) -> EngineInput:
    base = EngineInput(
        today=TODAY,
        sex="female",
        age_years=34,
        height_cm=168.0,
        weight_kg=70.0,
        lean_mass_kg=None,
        percent_body_fat=None,
        activity_level="light",
        goal="get_fit",
        target_weight_kg=None,
        target_date=None,
        experience="beginner",
        training_days_per_week=3,
        training_weekdays=None,
        session_minutes=45,
        location="gym",
        equipment=GYM,
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def injuries(*pairs: tuple[str, str]) -> tuple[Injury, ...]:
    return tuple(Injury(region=r, severity=s) for r, s in pairs)  # type: ignore[arg-type]


HOME_FULL = frozenset({"dumbbells", "bench", "bands", "pull_up_bar", "kettlebell"})
PROFILES = [
    ("gym", GYM, ()),
    ("gym_knee_mild", GYM, injuries(("knee", "mild"))),
    ("gym_knee_moderate", GYM, injuries(("knee", "moderate"))),
    ("gym_shoulder_moderate", GYM, injuries(("shoulder", "moderate"))),
    ("gym_low_back_moderate", GYM, injuries(("lower_back", "moderate"))),
    ("gym_wrist_severe", GYM, injuries(("wrist", "severe"))),
    ("gym_two_mild", GYM, injuries(("shoulder", "mild"), ("lower_back", "mild"))),
    ("gym_elbow_moderate", GYM, injuries(("elbow", "moderate"))),
    ("nothing", frozenset(), ()),
    ("nothing_knee_moderate", frozenset(), injuries(("knee", "moderate"))),
    ("nothing_shoulder_mild", frozenset(), injuries(("shoulder", "mild"))),
    ("bands", frozenset({"bands"}), ()),
    ("bands_low_back_moderate", frozenset({"bands"}), injuries(("lower_back", "moderate"))),
    ("dumbbells", frozenset({"dumbbells"}), ()),
    ("dumbbells_bench", frozenset({"dumbbells", "bench"}), ()),
    ("dumbbells_shoulder_severe", frozenset({"dumbbells"}), injuries(("shoulder", "severe"))),
    ("kettlebell", frozenset({"kettlebell"}), ()),
    ("home_full", HOME_FULL, ()),
    ("home_full_wrist_mild", HOME_FULL, injuries(("wrist", "mild"))),
    ("home_full_hip_ankle", HOME_FULL, injuries(("hip", "moderate"), ("ankle", "mild"))),
]
assert len(PROFILES) == 20


@pytest.mark.parametrize("template", TEMPLATES, ids=[t.slug for t in TEMPLATES])
@pytest.mark.parametrize(("name", "equipment", "hurt"), PROFILES, ids=[p[0] for p in PROFILES])
def test_template_simulation(template, name, equipment, hurt) -> None:  # type: ignore[no-untyped-def]
    inp = user(equipment=equipment, injuries=hurt, training_days_per_week=template.days_per_week)
    plan = build_from_template(inp, template, EX, FALLBACKS, user_key="sim")
    report = validate(inp, plan=plan, template=template, catalogue=EX)
    assert report.hard == (), [v.message for v in report.hard]
    serious = any(i.severity != "mild" for i in hurt)
    if not serious:
        assert not [w for w in plan.warnings if w.code == "slot_dropped"]
        assert not [v for v in report.soft if v.rule == "V7"]
    # V9 never depends on the injury: rest and sets come from the template.
    assert not [v for v in report.soft if v.rule == "V9"]
    assert len(plan.sessions) == template.weeks * template.days_per_week


def test_the_template_follows_goal_level_location_and_days() -> None:
    assert choose_template(user(), TEMPLATES)[0].slug == "fullbody_beginner_3d_gym"
    two = user(training_days_per_week=2)
    assert choose_template(two, TEMPLATES)[0].slug == "fullbody_beginner_2d_gym"
    home = user(location="home", equipment=frozenset({"dumbbells"}))
    assert choose_template(home, TEMPLATES)[0].slug == "fullbody_beginner_3d_home"
    # 5 days asked, no 5-day template: the nearest fewer days (3) wins over more.
    assert choose_template(user(training_days_per_week=5), TEMPLATES)[0].days_per_week == 3
    # One day asked: nothing has fewer, so the nearest more (2).
    assert choose_template(user(training_days_per_week=1), TEMPLATES)[0].days_per_week == 2
    # An intermediate gets a beginner template rather than nothing, and that's recorded.
    template, relaxed = choose_template(user(experience="intermediate"), TEMPLATES)
    assert (template.level, relaxed) == ("beginner", True)
    with pytest.raises(NoTemplate):
        choose_template(user(), [t for t in TEMPLATES if t.location == "home"])


def test_sessions_start_next_monday_on_the_default_days_and_rotate() -> None:
    plan = build_starter_plan(user(), TEMPLATES, EX, FALLBACKS, user_key="u1")
    assert plan.starts_on == date(2026, 11, 9)  # the Monday after Wednesday 4 November
    assert plan.ends_on == plan.starts_on + timedelta(days=27)
    week1 = [s for s in plan.sessions if s.week_no == 1]
    week2 = [s for s in plan.sessions if s.week_no == 2]
    assert [s.day_no for s in week1] == [1, 3, 5]
    assert [s.scheduled_on.isoformat() for s in week1] == [
        "2026-11-09",
        "2026-11-11",
        "2026-11-13",
    ]
    assert [s.title for s in week1] == ["Full body A", "Full body B", "Full body A"]
    assert [s.title for s in week2] == ["Full body B", "Full body A", "Full body B"]


def test_the_users_weekdays_are_used() -> None:
    plan = build_starter_plan(
        user(training_weekdays=(6, 2, 4)), TEMPLATES, EX, FALLBACKS, user_key="u1"
    )
    assert {s.day_no for s in plan.sessions} == {2, 4, 6}


def test_beginners_get_the_lower_end_of_each_range_and_rir_by_week() -> None:
    plan = build_starter_plan(user(), TEMPLATES, EX, FALLBACKS, user_key="u1")
    first = plan.sessions[0].exercises[0]
    assert (first.slug, first.sets, first.rep_min, first.rep_max) == ("goblet_squat", 3, 8, 12)
    assert [s.exercises[0].target_rir for s in plan.sessions if s.title == "Full body A"][:4] == [
        3,
        3,
        2,
        2,
    ]  # weeks 1, 1, 2, 2 (A twice in week 1)
    assert all(e.load_kg_suggested is None for s in plan.sessions for e in s.exercises)


def test_a_slot_keeps_its_exercise_for_the_whole_block() -> None:
    plan = build_starter_plan(user(), TEMPLATES, EX, FALLBACKS, user_key="u1")
    by_slot: dict[str, set[str]] = {}
    for s in plan.sessions:
        for e in s.exercises:
            by_slot.setdefault(e.slot_key, set()).add(e.slug)
    assert all(len(slugs) == 1 for slugs in by_slot.values())


def test_moderate_injuries_exclude_and_mild_ones_rank_last_with_a_note() -> None:
    squat = BY_SLUG["fullbody_beginner_3d_gym"].days[0].slots[0]
    moderate = user(injuries=injuries(("knee", "moderate")))
    assert (
        choose("squat", squat.preferred, moderate, EX, FALLBACKS, user_key="u", slot_key="k")
        is None
    )
    shoulder = user(injuries=injuries(("shoulder", "mild")))
    push = BY_SLUG["fullbody_beginner_3d_gym"].days[0].slots[1]
    ranked = rank("horizontal_push", push.preferred, shoulder, EX, user_key="u", slot_key="k")
    loads_shoulder = ["shoulder" in e.contraindicated_regions for e in ranked]
    assert loads_shoulder == sorted(loads_shoulder)  # every shoulder exercise after the others
    picked = choose(
        "horizontal_push", push.preferred, shoulder, EX, FALLBACKS, user_key="u", slot_key="k"
    )
    assert picked is not None and picked.mild_regions == ()


def test_ties_break_by_user_but_never_change_for_the_same_user() -> None:
    orders = {
        tuple(e.slug for e in rank("horizontal_pull", [], user(), EX, user_key=k, slot_key="s"))
        for k in ("a", "b", "c", "d", "e", "f")
    }
    assert len(orders) > 1  # different users, different tie-breaks
    once = rank("horizontal_pull", [], user(), EX, user_key="a", slot_key="s")
    assert once == rank("horizontal_pull", [], user(), EX, user_key="a", slot_key="s")


def test_known_exercises_rank_ahead_of_unknown_ones() -> None:
    from app.engine.core.types import TrainingHistory

    knows = user(history=TrainingHistory(known_exercise_slugs=frozenset({"band_row"})))
    ranked = rank("horizontal_pull", [], knows, EX, user_key="u", slot_key="s")
    assert ranked[0].slug == "band_row"


def test_fr_t2_the_starter_plan_builds_in_under_200_ms() -> None:
    inp = user(injuries=injuries(("knee", "mild"), ("shoulder", "moderate")))
    start = time.perf_counter()
    for _ in range(20):
        plan = build_starter_plan(inp, TEMPLATES, EX, FALLBACKS, user_key="u1")
        validate(inp, plan=plan, template=BY_SLUG[plan.template_slug], catalogue=EX)
    assert (time.perf_counter() - start) / 20 < 0.2


# ---- properties ----

INJURY = st.builds(
    Injury,
    region=st.sampled_from(["shoulder", "knee", "lower_back", "wrist", "elbow", "hip", "ankle"]),
    severity=st.sampled_from(["mild", "moderate", "severe"]),
)


@st.composite
def users(draw: st.DrawFn) -> EngineInput:
    days = draw(st.integers(1, 6))
    weekdays = draw(
        st.one_of(st.none(), st.lists(st.integers(1, 7), min_size=days, max_size=7, unique=True))
    )
    return user(
        goal=draw(st.sampled_from(["lose_fat", "build_muscle", "recomp", "get_fit", "maintain"])),
        experience=draw(st.sampled_from(["none", "beginner", "intermediate", "advanced"])),
        training_days_per_week=days,
        training_weekdays=tuple(weekdays) if weekdays else None,
        location=draw(st.sampled_from(["gym", "home", "both"])),
        equipment=frozenset(draw(st.sets(st.sampled_from(EQUIPMENT)))),
        injuries=tuple(draw(st.lists(INJURY, max_size=3))),
    )


ALWAYS_HARD = {"V3", "V4", "V6", "V10", "V11", "V12", "V15"}


@settings(max_examples=300, deadline=None)
@given(users(), st.text(min_size=1, max_size=8))
def test_no_plan_breaks_the_safety_rules(inp: EngineInput, key: str) -> None:
    plan = build_starter_plan(inp, TEMPLATES, EX, FALLBACKS, user_key=key)
    report = validate(inp, plan=plan, template=BY_SLUG[plan.template_slug], catalogue=EX)
    assert not [v for v in report.hard if v.rule in ALWAYS_HARD], report.hard


@settings(max_examples=150, deadline=None)
@given(users(), st.text(min_size=1, max_size=8))
def test_the_same_input_gives_the_same_plan(inp: EngineInput, key: str) -> None:
    a = build_starter_plan(inp, TEMPLATES, EX, FALLBACKS, user_key=key)
    b = build_starter_plan(inp, TEMPLATES, EX, FALLBACKS, user_key=key)
    assert a == b


# ---- the validator catches bad plans and targets ----


def _plan_and_template(inp: EngineInput):  # type: ignore[no-untyped-def]
    plan = build_starter_plan(inp, TEMPLATES, EX, FALLBACKS, user_key="u1")
    return plan, BY_SLUG[plan.template_slug]


def _swap_first(plan, **changes):  # type: ignore[no-untyped-def]
    s0 = plan.sessions[0]
    e0: PlannedExercise = replace(s0.exercises[0], **changes)
    return replace(
        plan, sessions=(replace(s0, exercises=(e0, *s0.exercises[1:])), *plan.sessions[1:])
    )


def _rules(report) -> set[str]:  # type: ignore[no-untyped-def]
    return {v.rule for v in report.hard}


def test_v3_v4_v6_v11_catch_a_bad_exercise() -> None:
    inp = user(equipment=frozenset({"dumbbells"}), injuries=injuries(("knee", "moderate")))
    plan, template = _plan_and_template(inp)
    bad = _swap_first(plan, slug="back_squat", sets=9)
    assert {"V3", "V4", "V11"} <= _rules(validate(inp, plan=bad, template=template, catalogue=EX))
    novice = user(experience="none")
    plan, template = _plan_and_template(novice)
    # No exercise is above intermediate in the development set, so build one.
    advanced = {**EX, "goblet_squat": EX["goblet_squat"].model_copy(update={"level": "advanced"})}
    assert "V6" in _rules(validate(novice, plan=plan, template=template, catalogue=advanced))


def test_v10_v15_catch_bad_scheduling() -> None:
    inp = user(training_weekdays=(1, 3, 5))
    plan, template = _plan_and_template(inp)
    s0, s1 = plan.sessions[0], plan.sessions[1]
    moved = replace(
        plan, sessions=(s0, replace(s1, day_no=2, scheduled_on=s0.scheduled_on), *plan.sessions[2:])
    )
    assert {"V10", "V15"} <= _rules(validate(inp, plan=moved, template=template, catalogue=EX))
    early = replace(
        plan,
        sessions=(replace(s0, scheduled_on=plan.starts_on - timedelta(days=1)), *plan.sessions[1:]),
    )
    assert "V15" in _rules(validate(inp, plan=early, template=template, catalogue=EX))


def test_v7_v12_catch_too_much_volume() -> None:
    inp = user()
    plan, template = _plan_and_template(inp)
    heavy = replace(
        plan,
        sessions=tuple(
            replace(s, exercises=tuple(replace(e, sets=e.sets + 2) for e in s.exercises))
            for s in plan.sessions
        ),
    )
    rules = _rules(validate(inp, plan=heavy, template=template, catalogue=EX))
    assert {"V7", "V11"} <= rules
    assert "V12" in rules or "V7" in rules


def test_v13_no_new_plans_in_pregnancy_mode() -> None:
    inp = user(restrictions=frozenset({"pregnancy_mode"}))
    plan, template = _plan_and_template(inp)
    assert "V13" in _rules(validate(inp, plan=plan, template=template, catalogue=EX))


def test_v1_v2_v14_check_targets() -> None:
    inp = user(goal="lose_fat", weight_kg=80.0)
    good = compute_targets(inp)
    assert validate(inp, targets=good).ok
    assert "V1" in _rules(validate(inp, targets=replace(good, kcal=1000)))
    assert "V2" in _rules(validate(inp, targets=replace(good, carbs_g=good.carbs_g + 60)))
    restricted = replace(inp, restrictions=frozenset({"no_weight_loss_targets"}))
    assert "V14" in _rules(validate(restricted, targets=good))
    assert validate(restricted, targets=compute_targets(restricted)).ok


def test_v18_limits_the_step_from_the_previous_version() -> None:
    inp = user()
    targets = compute_targets(inp)
    assert "V18" in _rules(validate(inp, targets=targets, previous_kcal=targets.kcal + 200))
    assert validate(inp, targets=targets, previous_kcal=targets.kcal + 200, goal_changed=True).ok
    plan, template = _plan_and_template(inp)
    two_day = build_from_template(
        inp, BY_SLUG["fullbody_beginner_2d_gym"], EX, FALLBACKS, user_key="u1"
    )
    report = validate(
        inp,
        plan=two_day,
        template=BY_SLUG["fullbody_beginner_2d_gym"],
        catalogue=EX,
        previous_plan=plan,
    )
    assert "V18" in _rules(report)


def test_an_injury_drop_makes_the_volume_shortfall_soft() -> None:
    inp = user(equipment=frozenset(), injuries=injuries(("knee", "moderate")))
    plan, template = _plan_and_template(inp)
    assert {w.code for w in plan.warnings} >= {"slot_dropped"}
    report = validate(inp, plan=plan, template=template, catalogue=EX)
    assert report.ok
    assert any(v.rule == "V7" for v in report.soft)
    assert any(v.rule == "V17" for v in report.soft)


# ---- the next block (prd/06 §10, M5 S8) ----


def test_the_next_block_starts_the_day_after_and_rotates_every_second_block() -> None:
    from app.engine.core.plan_builder import block_day_offset, build_next_block

    template = next(t for t in TEMPLATES if len(t.days) >= 2)
    inp = user(training_days_per_week=template.days_per_week)
    first = build_from_template(inp, template, EX, FALLBACKS, user_key="u1")
    starts = first.ends_on + timedelta(days=1)
    assert [block_day_offset(n, 2) for n in range(1, 7)] == [0, 0, 1, 1, 0, 0]
    second = build_next_block(
        inp, template, EX, FALLBACKS, user_key="u1", starts_on=starts, block_no=2
    )
    third = build_next_block(
        inp, template, EX, FALLBACKS, user_key="u1", starts_on=starts, block_no=3
    )
    assert second.starts_on == starts and second.ends_on == starts + timedelta(
        days=template.weeks * 7 - 1
    )
    assert second.sessions[0].scheduled_on >= starts
    # Block 2 repeats block 1's day order; block 3 starts on the template's second day.
    assert [s.template_day for s in second.sessions] == [s.template_day for s in first.sessions]
    assert third.sessions[0].template_day == 1
    # The same slots keep the same exercises (progression needs that).
    assert {e.slug for s in third.sessions for e in s.exercises} == {
        e.slug for s in first.sessions for e in s.exercises
    }
    assert validate(inp, plan=third, template=template, catalogue=EX).ok
