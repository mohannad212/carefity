"""
M7 S1, the weight trend without a database (prd/07 §3, B3; prd/14 §6 "shared test vectors").

`tests/vectors/trend_v1.json` is read here and by the phone's Jest suite
(`mobile/tests/progress/trend.test.ts`), so the chart and the engine agree.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from app.body.trend import SEED_DAYS, _complete_days, points_in, seed_start, trend_on
from app.coach.context import weight_rate
from app.engine.core.trend import trend_series

VECTORS = json.loads((Path(__file__).parents[1] / "vectors" / "trend_v1.json").read_text())


def _weigh_ins(case: dict) -> list[tuple[date, float]]:  # type: ignore[type-arg]
    return [(date.fromisoformat(d), kg) for d, kg in case["weigh_ins"]]


def test_the_vectors_cover_the_cases_the_spec_names() -> None:
    names = {c["name"] for c in VECTORS["cases"]}
    assert {
        "next day",
        "a 3-day gap",
        "two in a day",
        "out of order",
        "150 days, a window",
    } <= names
    assert VECTORS["version"] == 1


def test_the_server_matches_the_shared_vectors() -> None:
    tol = VECTORS["tolerance_kg"]
    for case in VECTORS["cases"]:
        w = _weigh_ins(case)
        if "window" in case:
            start, end = (date.fromisoformat(d) for d in case["window"])
            got = points_in(w, start, end)
        else:
            got = trend_series(w)
        want = [(date.fromisoformat(d), kg) for d, kg in case["trend"]]
        assert [d for d, _ in got] == [d for d, _ in want], case["name"]
        for (_, g), (_, e) in zip(got, want, strict=True):
            assert abs(g - e) <= tol, case["name"]
        rate = weight_rate(w)
        if case["weekly_rate_kg"] is None:
            assert rate is None, case["name"]
        else:
            assert rate is not None and abs(rate - case["weekly_rate_kg"]) <= tol, case["name"]


def test_hand_worked_values() -> None:
    d0 = date(2026, 3, 2)
    w = [(d0, 80.0), (d0 + timedelta(days=1), 79.0), (d0 + timedelta(days=4), 78.0)]
    series = trend_series(w)
    assert round(series[1][1], 4) == 79.9  # 80 + 0.10 × (79 − 80)
    assert round(series[2][1], 4) == 79.3851  # α = 1 − 0.9³ = 0.271
    assert trend_on(w, d0 + timedelta(days=3)) == series[1][1]  # no weigh-in: carried forward
    assert trend_on(w, d0 - timedelta(days=1)) is None


@settings(max_examples=200, deadline=None)
@given(
    st.lists(
        st.tuples(st.integers(0, 400), st.floats(40, 140, allow_nan=False)),
        min_size=1,
        max_size=120,
    ),
    st.integers(0, 400),
)
def test_the_90_day_seed_matches_the_full_history_within_a_hundredth(raw, start_offset) -> None:  # type: ignore[no-untyped-def]
    """Why `SEED_DAYS` is enough: the server reads 90 days before the window, not everything."""
    base = date(2025, 1, 1)
    full = [(base + timedelta(days=o), kg) for o, kg in raw]
    start = base + timedelta(days=start_offset)
    end = start + timedelta(days=60)
    seeded = [w for w in full if seed_start(start) < w[0] <= end]
    exact = dict(points_in(full, start, end))
    approx = dict(points_in(seeded, start, end))
    assert exact.keys() == approx.keys()
    for day, kg in exact.items():
        assert abs(kg - approx[day]) < 0.01, (day, kg, approx[day])
    assert SEED_DAYS == 90


def test_complete_intake_days_counts_the_21_days_through_the_day() -> None:
    d = date(2026, 3, 31)
    complete = sorted([d - timedelta(days=k) for k in (0, 5, 20, 21, 30)])
    assert _complete_days(complete, d) == 3  # 0, 5 and 20 days back; 21 is outside
    assert _complete_days(complete, d - timedelta(days=1)) == 3  # 5, 20, 21 back from the 30th
