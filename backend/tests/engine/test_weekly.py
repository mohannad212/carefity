"""
Weekly metrics and the adjustment table (prd/06 §8, FR-T5).

Each rule fires on its signal and only then, in the table's order, within ±150 kcal and the
floor, never for less than 50 kcal, and never for free users. A 6-week simulated user gets
exactly the table's changes, week by week. The undo is tested against Postgres
(`tests/api/test_weekly_review.py`).
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.engine.core.adaptive import IntakeDay
from app.engine.core.weekly import (
    AdjustInput,
    WeekData,
    WeekMetrics,
    adjustments,
    week_metrics,
)

SUNDAY = date(2026, 11, 1)


def days_back(n: int, end: date = SUNDAY) -> list[date]:
    return [end - timedelta(days=n - 1 - i) for i in range(n)]


def intake(
    n: int = 28, meals: int = 3, kcal: float = 2000.0, end: date = SUNDAY
) -> tuple[IntakeDay, ...]:
    return tuple(IntakeDay(d, kcal, meals, 2000.0) for d in days_back(n, end))


def weights(per_week_kg: float, n: int = 28, start: float = 80.0, end: date = SUNDAY):  # type: ignore[no-untyped-def]
    return tuple((d, start + per_week_kg * i / 7) for i, d in enumerate(days_back(n, end)))


def week(**kw: object) -> WeekMetrics:
    base = dict(
        week_start=SUNDAY - timedelta(days=6),
        sessions_planned=3,
        sessions_done=3,
        session_adherence=1.0,
        complete_intake_days=7,
        intake_adherence=1.0,
        avg_intake_kcal=2000.0,
        avg_target_kcal=2000.0,
        intake_vs_target=1.0,
        trend_weight_kg=80.0,
        trend_change_kg=0.0,
        slope_kg_per_week=0.0,
        main_lift_e1rm_change={},
        rir_shortfall=0.0,
        avg_effort=7.0,
    )
    base.update(kw)
    return WeekMetrics(**base)  # type: ignore[arg-type]


def adjust(**kw: object) -> AdjustInput:
    base = dict(
        goal="lose_fat",
        weight_kg=80.0,
        target_rate_per_week=0.005,
        this_week=week(),
        last_week=week(),
        weigh_ins=weights(-0.4),
        intake=intake(),
        today=SUNDAY,
        adaptive_confidence=1.0,
        adaptive_applied=False,
        current_kcal=2000.0,
        floor_kcal=1500.0,
        deload_possible=True,
        pro=True,
    )
    base.update(kw)
    return AdjustInput(**base)  # type: ignore[arg-type]


def kinds(a: AdjustInput) -> list[tuple[str, str, int]]:
    return [(c.kind, c.rule, c.kcal_delta) for c in adjustments(a)]


# ---- metrics ----


def test_week_metrics() -> None:
    data = WeekData(
        week_end=SUNDAY,
        sessions_planned=3,
        sessions_done=2,
        intake=(*intake(21), IntakeDay(SUNDAY - timedelta(days=30), 500, 1, 2000)),
        weigh_ins=weights(-0.5, 35),
        main_lifts={
            "goblet-squat": (
                (SUNDAY - timedelta(days=25), 40.0),
                (SUNDAY - timedelta(days=2), 46.0),
            )
        },
        rir_gaps=(1.0, 2.0, 0.0),
        efforts=(7, 8),
    )
    m = week_metrics(data)
    assert m.week_start == date(2026, 10, 26)  # Monday
    assert (m.sessions_done, m.session_adherence) == (2, pytest.approx(2 / 3))
    assert (m.complete_intake_days, m.avg_intake_kcal, m.intake_vs_target) == (7, 2000.0, 1.0)
    assert m.slope_kg_per_week == pytest.approx(-0.5, abs=1e-6)
    assert m.trend_change_kg is not None and m.trend_change_kg < 0
    assert m.main_lift_e1rm_change == {"goblet-squat": 6.0}
    assert (m.rir_shortfall, m.avg_effort) == (1.0, 7.5)
    assert m.as_json()["week_start"] == "2026-10-26"


def test_an_empty_week() -> None:
    m = week_metrics(WeekData(SUNDAY, 0, 0, (), ()))
    assert m.session_adherence is None and m.avg_intake_kcal is None and m.trend_weight_kg is None
    assert adjustments(adjust(this_week=m, last_week=None, weigh_ins=(), intake=())) == [
        adjustments(adjust())[0].__class__("on_track", "on_track")
    ]


# ---- the table, rule by rule ----


def test_free_users_get_no_changes() -> None:
    assert adjustments(adjust(pro=False, weigh_ins=weights(-1.5))) == []


def test_on_track() -> None:
    assert kinds(adjust()) == [("on_track", "on_track", 0)]  # 0.4 kg/week, target 0.4


@pytest.mark.parametrize(("per_week", "delta"), [(-0.55, 100), (-0.7, 150)])
def test_losing_too_fast_raises_calories(per_week, delta) -> None:  # type: ignore[no-untyped-def]
    # Target 0.5 % of 80 kg = 0.4 kg/week; 1.25 × = 0.5; 1.5 × = 0.6.
    assert kinds(adjust(weigh_ins=weights(per_week))) == [("kcal", "losing_too_fast", delta)]


def test_losing_too_fast_needs_70_percent_logging() -> None:
    sparse = tuple(
        d if i % 2 else IntakeDay(d.local_date, 300, 1, 2000) for i, d in enumerate(intake())
    )
    assert kinds(adjust(weigh_ins=weights(-0.7), intake=sparse)) == [("on_track", "on_track", 0)]


@pytest.mark.parametrize(("per_week", "delta"), [(-0.1, -100), (0.2, -150)])
def test_losing_too_slowly_lowers_calories(per_week, delta) -> None:  # type: ignore[no-untyped-def]
    assert kinds(adjust(weigh_ins=weights(per_week))) == [("kcal", "losing_too_slowly", delta)]


def test_losing_too_slowly_needs_confidence_and_stays_above_the_floor() -> None:
    assert kinds(adjust(weigh_ins=weights(0.0), adaptive_confidence=0.4)) == [
        ("on_track", "on_track", 0)
    ]
    assert kinds(adjust(weigh_ins=weights(0.0), current_kcal=1570)) == [
        ("kcal", "losing_too_slowly", -70)
    ]
    # At the floor already: a change under 50 kcal isn't made.
    assert kinds(adjust(weigh_ins=weights(0.0), current_kcal=1530)) == [("on_track", "on_track", 0)]


def test_build_muscle() -> None:
    gaining = adjust(goal="build_muscle", target_rate_per_week=None, weigh_ins=weights(0.5))
    assert kinds(gaining) == [("kcal", "gaining_too_fast", -100)]  # 0.5 %/week of 80 = 0.4
    flat = adjust(goal="build_muscle", target_rate_per_week=None, weigh_ins=weights(0.0))
    assert kinds(flat) == [("kcal", "no_gain_3_weeks", 100)]
    losing = adjust(goal="build_muscle", target_rate_per_week=None, weigh_ins=weights(-0.2))
    assert kinds(losing) == [("kcal", "no_gain_3_weeks", 150)]
    ok = adjust(goal="build_muscle", target_rate_per_week=None, weigh_ins=weights(0.2))
    assert kinds(ok) == [("on_track", "on_track", 0)]


def test_the_adaptive_estimate_replaces_the_calorie_rules() -> None:
    assert kinds(adjust(weigh_ins=weights(-0.7), adaptive_applied=True)) == [
        ("on_track", "on_track", 0)
    ]


def test_low_session_adherence_suggests_fewer_days() -> None:
    low = week(sessions_done=1, session_adherence=1 / 3)
    assert kinds(adjust(this_week=low)) == [("suggest_fewer_days", "session_adherence_below_60", 0)]


def test_two_hard_weeks_bring_the_deload_forward() -> None:
    hard = week(rir_shortfall=1.6, avg_effort=9.2)
    assert kinds(adjust(this_week=hard, last_week=hard)) == [
        ("deload_forward", "fatigue_2_weeks", 0)
    ]
    assert kinds(adjust(this_week=hard, last_week=week())) == [
        ("on_track", "on_track", 0)
    ]  # one week
    assert kinds(adjust(this_week=hard, last_week=hard, deload_possible=False)) == [
        ("on_track", "on_track", 0)
    ]


def test_a_stalled_main_lift_suggests_a_swap() -> None:
    stalled = week(main_lift_e1rm_change={"goblet-squat": 0.0, "push-up": 3.5, "row": None})
    changes = adjustments(adjust(this_week=stalled))
    assert [(c.kind, c.detail) for c in changes] == [("suggest_swap", "goblet-squat")]
    # Not when adherence is under 80 %: the lift can't stall if it isn't trained.
    patchy = week(
        sessions_done=2, session_adherence=2 / 3, main_lift_e1rm_change={"goblet-squat": 0.0}
    )
    assert kinds(adjust(this_week=patchy)) == [("on_track", "on_track", 0)]


def test_the_rules_apply_in_the_tables_order() -> None:
    hard = week(sessions_done=1, session_adherence=1 / 3, rir_shortfall=2.0, avg_effort=9.5)
    assert [
        c.kind for c in adjustments(adjust(this_week=hard, last_week=hard, weigh_ins=weights(-0.7)))
    ] == [
        "kcal",
        "suggest_fewer_days",
        "deload_forward",
    ]


# ---- FR-T5: a 6-week simulated user ----


def test_six_weeks_get_exactly_the_tables_changes() -> None:
    """A Pro user on lose_fat (80 kg, target 0.5 % = 0.4 kg/week), followed for 6 Sundays.
    Each week states the weight trend of its last 2 weeks and how it was logged and trained:

    1. on plan, −0.4 kg/week                              → on track
    2. losing fast, −0.7 kg/week                          → +150 kcal
    3. stalled, 0 kg/week, logging every day              → −100 kcal
    4. still stalled, but food logged on 3 of 7 days      → nothing (logging < 80 %)
    5. on plan, two weeks of grinding sets (RIR −2, RPE 9.5) → the deload comes forward
    6. on plan, 2 of 3 sessions, the squat stuck           → no swap (adherence < 80 %): on track
    """
    weeks = [
        dict(rate=-0.4, logged=7),
        dict(rate=-0.7, logged=7),
        dict(rate=0.0, logged=7),
        dict(rate=0.0, logged=3),
        dict(rate=-0.4, logged=7, fatigue=True),
        dict(rate=-0.4, logged=7, done=2, stalled=True),
    ]
    kcal = 2000.0
    got = []
    previous: WeekMetrics | None = None
    for n, spec in enumerate(weeks):
        end = SUNDAY + timedelta(days=7 * n)
        logs = [*intake(21, end=end - timedelta(days=7))]
        logs += [
            IntakeDay(d, kcal, 3 if i < int(spec["logged"]) else 1, None)  # type: ignore[call-overload]
            for i, d in enumerate(days_back(7, end))
        ]
        done = int(spec.get("done", 3))  # type: ignore[call-overload]
        fatigue = bool(spec.get("fatigue"))
        this = week(
            week_start=end - timedelta(days=6),
            sessions_done=done,
            session_adherence=done / 3,
            rir_shortfall=2.0 if fatigue else 0.5,
            avg_effort=9.5 if fatigue else 7.0,
            main_lift_e1rm_change={"goblet-squat": 0.0 if spec.get("stalled") else 2.0},
        )
        last = this if fatigue else previous  # week 5's fatigue spans two weeks
        changes = adjustments(
            adjust(
                this_week=this,
                last_week=last,
                weigh_ins=weights(float(spec["rate"]), end=end),  # type: ignore[arg-type]
                intake=tuple(logs),
                today=end,
                current_kcal=kcal,
            )
        )
        got.append([(c.kind, c.kcal_delta) for c in changes])
        kcal += sum(c.kcal_delta for c in changes)
        previous = this

    assert got == [
        [("on_track", 0)],
        [("kcal", 150)],
        [("kcal", -100)],
        [("on_track", 0)],
        [("deload_forward", 0)],
        [("on_track", 0)],
    ]
    assert kcal == 2050.0
