"""
app/body/trend.py
=================

WHY THIS FILE EXISTS
--------------------
"The trend" has one definition everywhere (prd/07 B3): the EWMA with α = 0.10 a day in
`app/engine/core/trend.py`. The formula was shared already, but each reader loaded its own
history window (the engine and the weekly job 60 days, the coach and `GET /weights` just the
range asked for). An EWMA started cold on the first weigh-in of a short window disagrees with
one that has seen the history: a week's chart could be kilograms off the engine's number. This
module is the one way the server *loads* a trend, so every reader gets the same value for a day.

HOW IT WORKS
------------
- **The seed.** A trend for days `[start, end]` reads weigh-ins from `SEED_DAYS` (90) before
  `start`. A weigh-in's pull on the trend `d` days later is at most 0.9^d (the gaps multiply out
  to the same total), so anything older than 90 days moves it by under 0.9^90 ≈ 7.6e-5 of the
  weight difference: under 0.01 kg for any swing up to 100 kg. `tests/body/test_trend.py`
  checks this against the full history.
- **Days without a weigh-in** carry the last trend forward (the EWMA only moves on a weigh-in).
- **The nightly job** (`fill_trend_daily`, cron `body-trend`) writes yesterday's row in
  `body.trend_daily` for every user with a weigh-in in the seed window, in their own time zone,
  and rewrites the trend on the last `REWRITE_DAYS` rows, so a late or edited weigh-in is
  reflected. It only sets `trend_weight_kg` and `intake_days`. `tdee_*` belong to the weekly
  job (`app/engine/weekly_job.py`), so this job never overwrites them.
"""

from __future__ import annotations

import uuid
from bisect import bisect_right
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.engine.core.adaptive import IntakeDay, is_complete
from app.engine.core.trend import trend_series

SEED_DAYS = 90
REWRITE_DAYS = 30
INTAKE_WINDOW_DAYS = 21  # the same window the weekly job counts complete intake days over

WEIGHTS = text("""
    SELECT local_date, weight_kg FROM body.weight_entry
     WHERE user_id = :u AND local_date > :seed AND local_date <= :end
     ORDER BY local_date, measured_at
    """)


def seed_start(start: date) -> date:
    """The first day (exclusive) a trend over `[start, …]` must read weigh-ins from."""
    return start - timedelta(days=SEED_DAYS)


def load_weigh_ins(
    conn: Connection, user_id: uuid.UUID, start: date, end: date
) -> list[tuple[date, float]]:
    """The weigh-ins a trend over `[start, end]` needs: from the seed window through `end`."""
    rows = conn.execute(WEIGHTS, {"u": user_id, "seed": seed_start(start), "end": end})
    return [(r.local_date, float(r.weight_kg)) for r in rows]


def points_in(
    weigh_ins: Sequence[tuple[date, float]], start: date, end: date
) -> list[tuple[date, float]]:
    """The trend on each weigh-in day in `[start, end]`, computed over everything passed."""
    return [(d, kg) for d, kg in trend_series(weigh_ins) if start <= d <= end]


def trend_on(weigh_ins: Sequence[tuple[date, float]], day: date) -> float | None:
    """The trend on `day`: the last weigh-in day's trend on or before it, or None."""
    series = trend_series([w for w in weigh_ins if w[0] <= day])
    return series[-1][1] if series else None


def trend_points(
    conn: Connection, user_id: uuid.UUID, start: date, end: date
) -> list[tuple[date, float]]:
    return points_in(load_weigh_ins(conn, user_id, start, end), start, end)


def trend_at(conn: Connection, user_id: uuid.UUID, day: date) -> float | None:
    return trend_on(load_weigh_ins(conn, user_id, day, day), day)


# ---- the nightly job ----

DUE = text("""
    SELECT DISTINCT u.id, u.timezone
      FROM body.weight_entry w JOIN identity.app_user u ON u.id = w.user_id
     WHERE u.status = 'active' AND w.local_date > :since
     ORDER BY u.id
    """)
EXISTING_DAYS = text("""
    SELECT local_date FROM body.trend_daily
     WHERE user_id = :u AND local_date >= :start AND local_date < :yesterday
    """)
INTAKE = text("""
    SELECT local_date, kcal, meal_count, target_kcal FROM nutrition.daily_summary
     WHERE user_id = :u AND local_date BETWEEN :start AND :end
    """)
UPSERT = text("""
    INSERT INTO body.trend_daily (user_id, local_date, trend_weight_kg, intake_days)
    VALUES (:u, :day, :trend, :days)
    ON CONFLICT (user_id, local_date) DO UPDATE SET
        trend_weight_kg = EXCLUDED.trend_weight_kg, intake_days = EXCLUDED.intake_days
    """)


def _complete_days(
    complete: Sequence[date], day: date
) -> int:  # complete is sorted; days in (day − 21, day]
    lo = bisect_right(complete, day - timedelta(days=INTAKE_WINDOW_DAYS))
    return bisect_right(complete, day) - lo


def fill_user(conn: Connection, user_id: uuid.UUID, yesterday: date) -> int:
    """Write yesterday's row and rewrite the recent ones for one user; returns rows written."""
    first = yesterday - timedelta(days=REWRITE_DAYS)
    days = sorted(
        {r.local_date for r in conn.execute(
            EXISTING_DAYS, {"u": user_id, "start": first, "yesterday": yesterday})}
        | {yesterday}
    )  # fmt: skip
    weigh_ins = load_weigh_ins(conn, user_id, days[0], yesterday)
    complete = sorted(
        r.local_date
        for r in conn.execute(
            INTAKE,
            {
                "u": user_id,
                "start": days[0] - timedelta(days=INTAKE_WINDOW_DAYS - 1),
                "end": yesterday,
            },
        )
        if is_complete(
            IntakeDay(
                r.local_date,
                float(r.kcal),
                int(r.meal_count),
                float(r.target_kcal) if r.target_kcal is not None else None,
            )
        )
    )
    written = 0
    for day in days:
        trend = trend_on(weigh_ins, day)
        if trend is None:
            continue
        conn.execute(
            UPSERT,
            {"u": user_id, "day": day, "trend": round(trend, 2),
             "days": _complete_days(complete, day)},
        )  # fmt: skip
        written += 1
    return written


def fill_trend_daily(conn: Connection, now: datetime) -> dict[str, Any]:
    """The nightly `body-trend` cron: one pass over every user weighed in the seed window."""
    since = now.date() - timedelta(days=SEED_DAYS + 1)
    users = rows = 0
    for u in conn.execute(DUE, {"since": since}).all():
        yesterday = now.astimezone(ZoneInfo(u.timezone)).date() - timedelta(days=1)
        rows += fill_user(conn, u.id, yesterday)
        users += 1
    return {"users": users, "rows": rows}
