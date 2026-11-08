"""
M7 S1 on Postgres 17: every reader gets the same trend for a day, and the nightly job writes
`body.trend_daily` (prd/07 §3, B3; `app/body/trend.py`).
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import text

from app.body.trend import fill_trend_daily, trend_at
from app.coach.tools.base import ToolUser
from app.coach.tools.registry import CoachToolbox
from app.core.uuid7 import new_id
from app.db.session import WORKER_ROLE, Database
from app.engine.core.trend import trend_series


def _weigh(client, headers, kg, day: date, tz="UTC"):  # type: ignore[no-untyped-def]
    when = datetime(day.year, day.month, day.day, 7, tzinfo=UTC)
    r = client.put(
        f"/v1/weights/{new_id()}",
        headers=headers,
        json={"measured_at": when.isoformat(), "timezone": tz, "weight_kg": kg},
    )
    assert r.status_code == 201, r.text


INSERT_WEIGHT = text("""
    INSERT INTO body.weight_entry (user_id, id, measured_at, local_date, weight_kg, source)
    VALUES (:u, :id, :at, :d, :kg, 'manual')
    """)


def _history(db: Database, user_id, end: date):  # type: ignore[no-untyped-def]
    """A steady 95 → 85 kg loss over 120 days, weighed every other day (written directly: the
    weights route is rate-limited)."""
    days = [end - timedelta(days=k) for k in range(120, -1, -2)]
    weigh_ins = [(d, round(95 - 10 * (i / len(days)), 1)) for i, d in enumerate(days)]
    with db.transaction(user_id) as conn:
        for d, kg in weigh_ins:
            at = datetime(d.year, d.month, d.day, 7, tzinfo=UTC)
            conn.execute(INSERT_WEIGHT, {"u": user_id, "id": new_id(), "at": at, "d": d, "kg": kg})
    return weigh_ins


def test_a_short_window_gets_the_trend_the_history_gives(person) -> None:  # type: ignore[no-untyped-def]
    """The bug S1 fixes: a week's chart used to restart the EWMA on that week's first weigh-in."""
    client, headers, user_id, db = person
    end = date(2026, 10, 31)
    weigh_ins = _history(db, user_id, end)
    full = dict(trend_series(weigh_ins))
    got = client.get(
        "/v1/weights",
        headers=headers,
        params={"from": (end - timedelta(days=6)).isoformat(), "to": end.isoformat()},
    ).json()
    assert len(got["entries"]) == 4  # only the window's entries are listed
    assert [p["local_date"] for p in got["trend"]] == [e["local_date"] for e in got["entries"]]
    for p in got["trend"]:
        assert abs(p["trend_weight_kg"] - full[date.fromisoformat(p["local_date"])]) <= 0.005
    # Started cold on the window's first weigh-in it would be 0.66 kg low (the trend lags a loss).
    first = got["entries"][0]["weight_kg"]
    assert got["trend"][0]["trend_weight_kg"] - first > 0.5

    with db.transaction(user_id) as conn:
        assert abs(trend_at(conn, user_id, end) - full[end]) < 0.005  # type: ignore[operator]


def test_the_coach_reads_the_same_trend(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    today = datetime.now(UTC).date()
    weigh_ins = _history(db, user_id, today)
    out = CoachToolbox().run(
        db, ToolUser(user_id, "free", "metric", "UTC"), "get_trends", {"range_days": 7},
        datetime.now(UTC),
    )  # fmt: skip
    trend = json.loads(out.content)["weight"]["trend"]
    assert abs(trend["kg"] - dict(trend_series(weigh_ins))[today]) <= 0.05


def _rows(db: Database, user_id):  # type: ignore[no-untyped-def]
    with db.transaction(user_id) as conn:
        return {
            r.local_date: r
            for r in conn.execute(
                text("""SELECT local_date, trend_weight_kg, tdee_estimate_kcal, intake_days
                          FROM body.trend_daily WHERE user_id = :u"""),
                {"u": user_id},
            )
        }


def test_the_nightly_job_writes_yesterday_and_keeps_the_weekly_columns(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    worker = Database(db.engine, WORKER_ROLE)
    now = datetime(2026, 11, 8, 12, 40, tzinfo=UTC)
    yesterday = date(2026, 11, 7)
    _weigh(client, headers, 80.0, yesterday - timedelta(days=3))
    _weigh(client, headers, 79.0, yesterday - timedelta(days=1))
    with worker.transaction() as conn:  # a Sunday row the weekly job wrote, with its TDEE
        conn.execute(
            text("""INSERT INTO body.trend_daily (user_id, local_date, trend_weight_kg,
                        tdee_estimate_kcal, tdee_confidence, intake_days)
                    VALUES (:u, :d, 99, 2400, 0.8, 5)"""),
            {"u": user_id, "d": yesterday - timedelta(days=2)},
        )
        first = fill_trend_daily(conn, now)
    assert first["rows"] >= 2 and first["users"] >= 1
    rows = _rows(db, user_id)
    want = 80.0 + (1 - 0.9**2) * (79.0 - 80.0)  # 79.81, carried from the 6th to the 7th
    assert float(rows[yesterday].trend_weight_kg) == round(want, 2)
    sunday = rows[yesterday - timedelta(days=2)]
    assert float(sunday.trend_weight_kg) == 80.0  # the trend rewritten from the weigh-ins
    assert (sunday.tdee_estimate_kcal, sunday.intake_days) == (2400, 0)  # TDEE kept

    with worker.transaction() as conn:  # at-least-once: a second run changes nothing
        fill_trend_daily(conn, now)
    assert {d: tuple(r) for d, r in _rows(db, user_id).items()} == {
        d: tuple(r) for d, r in rows.items()
    }

    _weigh(client, headers, 78.0, yesterday - timedelta(days=2))  # a late weigh-in
    with worker.transaction() as conn:
        fill_trend_daily(conn, now)
    late = _rows(db, user_id)
    assert float(late[yesterday - timedelta(days=2)].trend_weight_kg) == 79.8  # 80 + 0.1 × −2
    assert float(late[yesterday].trend_weight_kg) < float(rows[yesterday].trend_weight_kg)


def test_the_nightly_job_uses_each_users_own_yesterday(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    worker = Database(db.engine, WORKER_ROLE)
    _weigh(client, headers, 70.0, date(2026, 11, 5))
    with worker.transaction() as conn:
        conn.execute(
            text("UPDATE identity.app_user SET timezone = 'Pacific/Kiritimati' WHERE id = :u"),
            {"u": user_id},
        )
        # 12:40 UTC is 02:40 the next day in UTC+14, so its yesterday is the 8th.
        fill_trend_daily(conn, datetime(2026, 11, 8, 12, 40, tzinfo=UTC))
    assert max(_rows(db, user_id)) == date(2026, 11, 8)


def test_nobody_without_a_recent_weigh_in_gets_a_row(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    worker = Database(db.engine, WORKER_ROLE)
    _weigh(client, headers, 70.0, date(2026, 1, 1))
    with worker.transaction() as conn:
        fill_trend_daily(conn, datetime(2026, 11, 8, 12, 40, tzinfo=UTC))
    assert _rows(db, user_id) == {}
