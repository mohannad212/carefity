"""
app/engine/core/trend.py
========================

The trend weight (prd/06 §3.6): an exponentially weighted moving average with α = 0.10 a day.
A weigh-in after a gap of `g` days counts with `α_eff = 1 − (1 − α)^g`; days without a weigh-in
don't move the trend. Several weigh-ins on one day count as their mean.

`engine_weight()` is the weight the engine plans with (§2): the trend when there are at least 3
weigh-ins in the last 14 days, otherwise the latest entry.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date, timedelta

ALPHA = 0.10
TREND_MIN_WEIGH_INS = 3
TREND_WINDOW_DAYS = 14


def daily_means(weigh_ins: Sequence[tuple[date, float]]) -> list[tuple[date, float]]:
    by_day: dict[date, list[float]] = defaultdict(list)
    for day, kg in weigh_ins:
        by_day[day].append(kg)
    return [(day, sum(v) / len(v)) for day, v in sorted(by_day.items())]


def trend_series(weigh_ins: Sequence[tuple[date, float]]) -> list[tuple[date, float]]:
    """The trend on each day that had a weigh-in, oldest first."""
    series: list[tuple[date, float]] = []
    for day, kg in daily_means(weigh_ins):
        if not series:
            series.append((day, kg))
            continue
        last_day, last = series[-1]
        gap = (day - last_day).days
        alpha = 1 - (1 - ALPHA) ** gap
        series.append((day, last + alpha * (kg - last)))
    return series


def engine_weight(weigh_ins: Sequence[tuple[date, float]], today: date) -> float | None:
    """The trend weight with ≥ 3 weigh-ins in 14 days, else the latest weigh-in; None if none."""
    if not weigh_ins:
        return None
    recent = [w for w in weigh_ins if today - timedelta(days=TREND_WINDOW_DAYS) < w[0] <= today]
    if len(recent) >= TREND_MIN_WEIGH_INS:
        return trend_series(weigh_ins)[-1][1]
    return max(weigh_ins, key=lambda w: w[0])[1]
