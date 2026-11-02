"""
app/db/queries/meals.py
=======================

WHY THIS FILE EXISTS
--------------------
The dashboard reads one `nutrition.daily_summary` row per day (prd/01 §5.5), so that row must
always equal the sum of the day's meals, even when two phones save meals for the same day at
the same moment. These are the database steps of the meal write path (prd/01 §15.1). The
meal service (M3) calls them inside one transaction:

    lock_days -> write the meal and its items -> recompute_meal -> recompute_days

HOW IT WORKS
------------
- **`lock_days`** creates each day's summary row if it's missing, copying the target in force
  that day, then locks it `FOR UPDATE`. A second writer for the same user and day waits here.
  Days are always locked in **ascending date order** (prd/01 §15.5), so moving one meal from
  Monday to Tuesday while another moves from Tuesday to Monday can't deadlock.
- **`recompute_meal`** and **`recompute_days`** rebuild totals from the source rows instead of
  adding deltas. Each one is a new statement under `READ COMMITTED`, so its snapshot is taken
  after the lock was granted and already includes the other writer's committed meal. Totals
  are right by construction, and a bug or a partial retry can't make them drift.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import date

from sqlalchemy import Connection, text

ENSURE_DAY = text("""
    INSERT INTO nutrition.daily_summary (user_id, local_date, target_kcal, target_protein_g,
                                         target_carbs_g, target_fat_g)
    SELECT :user_id, :day, t.kcal, t.protein_g, t.carbs_g, t.fat_g
      FROM (SELECT 1) AS one
      LEFT JOIN LATERAL (SELECT kcal, protein_g, carbs_g, fat_g FROM nutrition.target
                          WHERE user_id = :user_id AND effective_from <= :day
                          ORDER BY effective_from DESC LIMIT 1) AS t ON true
    ON CONFLICT DO NOTHING
    """)

LOCK_DAY = text("""
    SELECT 1 FROM nutrition.daily_summary
     WHERE user_id = :user_id AND local_date = :day
       FOR UPDATE
    """)

RECOMPUTE_MEAL = text("""
    UPDATE nutrition.meal m
       SET (kcal, protein_g, carbs_g, fat_g, fiber_g, item_count) =
           (SELECT coalesce(sum(i.kcal), 0), coalesce(sum(i.protein_g), 0),
                   coalesce(sum(i.carbs_g), 0), coalesce(sum(i.fat_g), 0),
                   coalesce(sum(i.fiber_g), 0), count(*)
              FROM nutrition.meal_item i WHERE i.user_id = m.user_id AND i.meal_id = m.id)
     WHERE m.user_id = :user_id AND m.id = :meal_id
    """)

RECOMPUTE_DAY = text("""
    UPDATE nutrition.daily_summary d
       SET (kcal, protein_g, carbs_g, fat_g, fiber_g, meal_count, updated_at) =
           (SELECT coalesce(sum(m.kcal), 0), coalesce(sum(m.protein_g), 0),
                   coalesce(sum(m.carbs_g), 0), coalesce(sum(m.fat_g), 0),
                   coalesce(sum(m.fiber_g), 0), count(*), now()
              FROM nutrition.meal m WHERE m.user_id = d.user_id AND m.local_date = d.local_date)
     WHERE d.user_id = :user_id AND d.local_date = :day
    """)


def lock_days(conn: Connection, user_id: uuid.UUID, days: Iterable[date]) -> list[date]:
    """Create and lock each day's summary row, in ascending date order; returns that order."""
    ordered = sorted(set(days))
    for day in ordered:
        params = {"user_id": user_id, "day": day}
        conn.execute(ENSURE_DAY, params)
        conn.execute(LOCK_DAY, params)
    return ordered


def recompute_meal(conn: Connection, user_id: uuid.UUID, meal_id: uuid.UUID) -> None:
    """Set a meal's totals and item count from its items."""
    conn.execute(RECOMPUTE_MEAL, {"user_id": user_id, "meal_id": meal_id})


def recompute_days(conn: Connection, user_id: uuid.UUID, days: Iterable[date]) -> None:
    """Set each locked day's totals from its meals. Call `lock_days` first."""
    for day in sorted(set(days)):
        conn.execute(RECOMPUTE_DAY, {"user_id": user_id, "day": day})
