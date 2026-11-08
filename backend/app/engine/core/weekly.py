"""
app/engine/core/weekly.py
=========================

WHY THIS FILE EXISTS
--------------------
The Sunday-night numbers and the changes they lead to (prd/06 §8). Everyone gets the metrics
(and the template review built from them, `05 §10`); the adjustment rules are Pro only.

HOW IT WORKS
------------
- **`week_metrics(WeekData)`**, from the last 7 local days: sessions done / planned, complete
  intake days, average intake against the target, the trend weight's change and slope, the
  change in estimated 1RM of each main lift (the first two slots of each session) over 3
  weeks, the RIR shortfall (target − logged, averaged) and the average perceived effort.
- **`adjustments(AdjustInput)`** applies the §8 table in order and returns a list of
  `Change`s:
  1. calories: *losing faster than 1.25 × the target rate* → +100 (+150 above 1.5 ×);
     *losing less than half the target rate, or gaining, on `lose_fat`* → −100 (−150 when
     gaining); *`build_muscle` gaining over 0.5 %/week* → −100; *`build_muscle` with no gain
     over 3 weeks* → +100 (+150 when losing). Each needs its logging adherence (and the
     slow-loss rule an adaptive confidence ≥ 0.5). **When the adaptive estimate already moved
     the target this week, these four are skipped**: it has read the same weight trend, and
     applying both would count it twice (prd/06 Resolved questions, M5 S8). Every calorie
     change stays within ±150 kcal a week and the floor; one under 50 kcal isn't made.
  2. *session adherence < 60 %* → a suggestion to train on fewer days (the coach asks);
  3. *RIR shortfall ≥ 1.5 and effort ≥ 9 for 2 weeks* → the deload comes forward to next week;
  4. *a main lift with no e1RM progress for 3 weeks, adherence ≥ 80 %* → a swap suggestion;
  5. nothing → `on_track`, which the review celebrates.

Pure (E2): the week's data comes in as plain values.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

from app.engine.core.adaptive import MAX_WEEKLY_CHANGE_KCAL, IntakeDay, is_complete, slope
from app.engine.core.trend import daily_means, trend_series
from app.engine.core.types import Goal

WEEK_DAYS = 7
MIN_CHANGE_KCAL = 50
SESSION_ADHERENCE_MIN = 0.60
FATIGUE_RIR_SHORTFALL = 1.5
FATIGUE_EFFORT = 9.0
STALL_WEEKS = 3

ChangeKind = Literal["kcal", "deload_forward", "suggest_fewer_days", "suggest_swap", "on_track"]


@dataclass(frozen=True)
class WeekData:
    """What the job reads for one user and one week (all local dates)."""

    week_end: date  # the last day of the week (the Sunday the job runs)
    sessions_planned: int
    sessions_done: int
    intake: tuple[IntakeDay, ...]  # every logged day of the last 21 days
    weigh_ins: tuple[tuple[date, float], ...]  # the week plus the trend seed (app/body/trend.py)
    # main lift slug → the best e1RM of each session it was done in, oldest first
    main_lifts: Mapping[str, tuple[tuple[date, float], ...]] = field(default_factory=dict)
    rir_gaps: tuple[float, ...] = ()  # target RIR − logged RIR, per working set this week
    efforts: tuple[int, ...] = ()  # perceived effort of each finished workout this week


@dataclass(frozen=True)
class WeekMetrics:
    week_start: date
    sessions_planned: int
    sessions_done: int
    session_adherence: float | None
    complete_intake_days: int
    intake_adherence: float  # complete days / 7
    avg_intake_kcal: float | None
    avg_target_kcal: float | None
    intake_vs_target: float | None  # avg intake / avg target
    trend_weight_kg: float | None
    trend_change_kg: float | None  # over the week
    slope_kg_per_week: float | None  # a straight line through the week's weigh-ins
    main_lift_e1rm_change: dict[str, float | None]  # over 3 weeks, kg
    rir_shortfall: float | None
    avg_effort: float | None

    def as_json(self) -> dict[str, Any]:
        out = asdict(self)
        out["week_start"] = self.week_start.isoformat()
        return out


def _between(d: date, start: date, end: date) -> bool:
    return start <= d <= end


def _trend_at(series: Sequence[tuple[date, float]], day: date) -> float | None:
    before = [kg for d, kg in series if d <= day]
    return before[-1] if before else None


def week_metrics(data: WeekData) -> WeekMetrics:
    end = data.week_end
    start = end - timedelta(days=WEEK_DAYS - 1)
    days = [d for d in data.intake if _between(d.local_date, start, end)]
    complete = [d for d in days if is_complete(d)]
    targets = [d.target_kcal for d in days if d.target_kcal]
    avg_intake = sum(d.kcal for d in complete) / len(complete) if complete else None
    avg_target = sum(targets) / len(targets) if targets else None

    series = trend_series(data.weigh_ins)
    now, before = _trend_at(series, end), _trend_at(series, start - timedelta(days=1))
    week_points = [(d, kg) for d, kg in _means(data.weigh_ins) if _between(d, start, end)]

    lifts: dict[str, float | None] = {}
    stall_start = end - timedelta(days=STALL_WEEKS * WEEK_DAYS)
    for slug, sessions in data.main_lifts.items():
        old = [e for d, e in sessions if d <= stall_start]
        recent = [e for d, e in sessions if d > stall_start]
        lifts[slug] = (max(recent) - old[-1]) if old and recent else None

    return WeekMetrics(
        week_start=start,
        sessions_planned=data.sessions_planned,
        sessions_done=data.sessions_done,
        session_adherence=(
            min(1.0, data.sessions_done / data.sessions_planned) if data.sessions_planned else None
        ),
        complete_intake_days=len(complete),
        intake_adherence=len(complete) / WEEK_DAYS,
        avg_intake_kcal=round(avg_intake, 1) if avg_intake is not None else None,
        avg_target_kcal=round(avg_target, 1) if avg_target is not None else None,
        intake_vs_target=(
            round(avg_intake / avg_target, 3) if avg_intake is not None and avg_target else None
        ),
        trend_weight_kg=round(now, 2) if now is not None else None,
        trend_change_kg=round(now - before, 2) if now is not None and before is not None else None,
        slope_kg_per_week=round(slope(week_points) * 7, 3) if len(week_points) >= 3 else None,
        main_lift_e1rm_change={k: round(v, 1) if v is not None else None for k, v in lifts.items()},
        rir_shortfall=round(sum(data.rir_gaps) / len(data.rir_gaps), 2) if data.rir_gaps else None,
        avg_effort=round(sum(data.efforts) / len(data.efforts), 1) if data.efforts else None,
    )


def _means(weigh_ins: Sequence[tuple[date, float]]) -> list[tuple[date, float]]:
    return daily_means(weigh_ins)


@dataclass(frozen=True)
class Change:
    kind: ChangeKind
    rule: str  # which row of the §8 table
    kcal_delta: int = 0
    detail: str = ""  # the lift slug for a swap

    def as_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AdjustInput:
    """The two weeks the table reads, and where the user stands."""

    goal: Goal
    weight_kg: float
    target_rate_per_week: float | None  # lose_fat: the planned loss, fraction of body weight
    this_week: WeekMetrics
    last_week: WeekMetrics | None
    weigh_ins: tuple[tuple[date, float], ...]
    intake: tuple[IntakeDay, ...]
    today: date
    adaptive_confidence: float
    adaptive_applied: bool  # the adaptive estimate already moved the target this week
    current_kcal: float
    floor_kcal: float
    deload_possible: bool  # a next week exists in the block and isn't a deload already
    pro: bool


def _window_slope(weigh_ins: Sequence[tuple[date, float]], today: date, days: int) -> float | None:
    start = today - timedelta(days=days - 1)
    points = [(d, kg) for d, kg in _means(weigh_ins) if _between(d, start, today)]
    if len(points) < 4 or (points[-1][0] - points[0][0]).days < days // 2:
        return None
    return slope(points)  # kg/day


def _logging(intake: Sequence[IntakeDay], today: date, days: int) -> float:
    start = today - timedelta(days=days - 1)
    return sum(1 for d in intake if _between(d.local_date, start, today) and is_complete(d)) / days


def _kcal_rule(a: AdjustInput) -> Change | None:
    two_weeks = _window_slope(a.weigh_ins, a.today, 14)
    logged_14 = _logging(a.intake, a.today, 14)
    if a.goal == "lose_fat" and a.target_rate_per_week and two_weeks is not None:
        target = a.target_rate_per_week * a.weight_kg  # kg/week
        losing = -two_weeks * 7  # kg/week, positive when losing
        if losing > 1.25 * target and logged_14 >= 0.70:
            return Change("kcal", "losing_too_fast", 150 if losing > 1.5 * target else 100)
        if losing < 0.5 * target and logged_14 >= 0.80 and a.adaptive_confidence >= 0.5:
            return Change("kcal", "losing_too_slowly", -150 if losing < 0 else -100)
    if a.goal == "build_muscle":
        if two_weeks is not None and two_weeks * 7 > 0.005 * a.weight_kg:
            return Change("kcal", "gaining_too_fast", -100)
        three_weeks = _window_slope(a.weigh_ins, a.today, 21)
        if three_weeks is not None and three_weeks <= 0 and _logging(a.intake, a.today, 21) >= 0.80:
            return Change("kcal", "no_gain_3_weeks", 150 if three_weeks < 0 else 100)
    return None


def _limited(change: Change, a: AdjustInput) -> Change | None:
    """±150 kcal a week, never below the floor, and nothing under 50 kcal (§3.5, §8)."""
    delta = max(-MAX_WEEKLY_CHANGE_KCAL, min(MAX_WEEKLY_CHANGE_KCAL, change.kcal_delta))
    if a.current_kcal + delta < a.floor_kcal:
        delta = int(a.floor_kcal - a.current_kcal)
    if abs(delta) < MIN_CHANGE_KCAL:
        return None
    return Change(change.kind, change.rule, delta, change.detail)


def _fatigued(w: WeekMetrics | None) -> bool:
    return (
        w is not None
        and w.rir_shortfall is not None
        and w.avg_effort is not None
        and w.rir_shortfall >= FATIGUE_RIR_SHORTFALL
        and w.avg_effort >= FATIGUE_EFFORT
    )


def adjustments(a: AdjustInput) -> list[Change]:
    """The §8 table, in order. Free users get no changes (only the metrics and review)."""
    if not a.pro:
        return []
    changes: list[Change] = []
    if not a.adaptive_applied:
        rule = _kcal_rule(a)
        limited = _limited(rule, a) if rule else None
        if limited:
            changes.append(limited)
    w = a.this_week
    if w.session_adherence is not None and w.session_adherence < SESSION_ADHERENCE_MIN:
        changes.append(Change("suggest_fewer_days", "session_adherence_below_60"))
    if a.deload_possible and _fatigued(w) and _fatigued(a.last_week):
        changes.append(Change("deload_forward", "fatigue_2_weeks"))
    if w.session_adherence is not None and w.session_adherence >= 0.80:
        for slug, gain in sorted(w.main_lift_e1rm_change.items()):
            if gain is not None and gain <= 0:
                changes.append(Change("suggest_swap", "main_lift_stalled_3_weeks", detail=slug))
    if not changes:
        changes.append(Change("on_track", "on_track"))
    return changes
