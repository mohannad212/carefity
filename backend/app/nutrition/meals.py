"""
app/nutrition/meals.py
======================

WHY THIS FILE EXISTS
--------------------
Saving a meal is the app's core write (prd/02 §5.7): the phone sends foods and grams, never
calories, and the server computes each item's nutrient snapshot (D18), the meal's totals,
its local date and the day's summary, all in one transaction (prd/01 §15.1). This module is
that write path, plus deletion and the reads the meal and day routes return.

HOW IT WORKS
------------
`put_meal` creates or replaces one meal:

1. **Which days:** the meal's new local date (its `occurred_at` in its `timezone`), plus the
   old one when an existing meal moves to another day.
2. **Lock** both days' summary rows in ascending date order (`lock_days`), so two phones
   saving the same day queue up and two moves in opposite directions can't deadlock.
3. **Version check** under the meal's row lock: `row_version: null` creates, and an existing
   meal is a `409` with the server's copy; a number must equal the stored version.
4. **Write** the meal and its items. Items keep their ids across edits; ids left out are
   deleted. Each snapshot is the food's per-100 g values × grams, the same arithmetic as
   `POST /nutrition/preview`.
5. **Recompute** the meal's totals and each locked day from the source rows, never by adding
   deltas, so a total can't drift.
6. **Side records:** the user's recent foods, and any recognition the meal confirms
   (`chosen_label`, `confirmed_g` on `ml.recognition_event`, prd/03 §9.3). An edit that names
   no label keeps the one confirmed before.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, Row, text

from app.core.uuid7 import id_time
from app.db.queries import meals as q
from app.nutrition import catalogue

MAX_ITEMS = 50


class MealError(ValueError):
    """A write that can't be applied; `code` and `details` become the API error."""

    def __init__(self, code: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = details or {}


@dataclass
class ItemIn:
    id: uuid.UUID
    food_id: uuid.UUID
    quantity_g: float
    display_name: str
    cooking_method: str = "none"
    recognition_id: uuid.UUID | None = None
    chosen_label: str | None = None
    position: int = 0


@dataclass
class MealIn:
    occurred_at: datetime
    timezone: str
    meal_type: str
    source: str
    items: Sequence[ItemIn]
    note: str | None = None
    row_version: int | None = None


@dataclass
class Saved:
    created: bool
    meal: dict[str, Any]
    day_summary: dict[str, Any]
    days: list[date] = field(default_factory=list)


def local_date(occurred_at: datetime, timezone: str) -> date:
    return occurred_at.astimezone(ZoneInfo(timezone)).date()


MEAL_FOR_UPDATE = text(f"""
    SELECT {q.MEAL_COLUMNS} FROM nutrition.meal WHERE user_id = :u AND id = :id FOR UPDATE
    """)
MEAL_BY_ID = text(f"SELECT {q.MEAL_COLUMNS} FROM nutrition.meal WHERE user_id = :u AND id = :id")
INSERT_MEAL = text("""
    INSERT INTO nutrition.meal (user_id, id, occurred_at, local_date, meal_type, source, note)
    VALUES (:u, :id, :occurred_at, :local_date, :meal_type, :source, :note)
    """)
UPDATE_MEAL = text("""
    UPDATE nutrition.meal SET occurred_at = :occurred_at, local_date = :local_date,
           meal_type = :meal_type, source = :source, note = :note,
           row_version = row_version + 1, updated_at = now()
     WHERE user_id = :u AND id = :id
    """)
TOUCH_MEAL = text("UPDATE nutrition.meal SET updated_at = now() WHERE user_id = :u AND id = :id")
DELETE_OTHER_ITEMS = text("""
    DELETE FROM nutrition.meal_item WHERE user_id = :u AND meal_id = :meal AND id <> ALL(:keep)
    """)
ITEMS_ELSEWHERE = text("""
    SELECT id FROM nutrition.meal_item WHERE user_id = :u AND id = ANY(:ids) AND meal_id <> :meal
    """)
UPSERT_ITEM = text("""
    INSERT INTO nutrition.meal_item (user_id, id, meal_id, food_id, display_name, quantity_g,
                                     cooking_method, kcal, protein_g, carbs_g, fat_g, fiber_g,
                                     recognition_id, position)
    VALUES (:u, :id, :meal, :food_id, :display_name, :quantity_g, :cooking_method, :kcal,
            :protein_g, :carbs_g, :fat_g, :fiber_g, :recognition_id, :position)
    ON CONFLICT (user_id, id) DO UPDATE SET
      food_id = EXCLUDED.food_id, display_name = EXCLUDED.display_name,
      quantity_g = EXCLUDED.quantity_g, cooking_method = EXCLUDED.cooking_method,
      kcal = EXCLUDED.kcal, protein_g = EXCLUDED.protein_g, carbs_g = EXCLUDED.carbs_g,
      fat_g = EXCLUDED.fat_g, fiber_g = EXCLUDED.fiber_g,
      recognition_id = EXCLUDED.recognition_id, position = EXCLUDED.position,
      updated_at = now()
    """)
TOUCH_RECENT = text("""
    INSERT INTO nutrition.user_food_recent AS r (user_id, food_id, last_used_at, use_count,
                                                 last_quantity_g)
    VALUES (:u, :food_id, now(), 1, :quantity_g)
    ON CONFLICT (user_id, food_id) DO UPDATE SET last_used_at = now(),
      use_count = r.use_count + 1, last_quantity_g = EXCLUDED.last_quantity_g
    """)
# The event's partition is found from its id's time (a server-made UUIDv7, prd/01 §6.3).
CONFIRM_RECOGNITION = text("""
    UPDATE ml.recognition_event
       SET chosen_label = coalesce(:chosen_label, chosen_label, predicted_label),
           confirmed_g = :quantity_g
     WHERE user_id = :u AND id = :id AND created_at BETWEEN :since AND :until
    """)
FORGET_TOMBSTONE = text("""
    DELETE FROM ops.sync_tombstone WHERE user_id = :u AND entity = 'meal' AND entity_id = :id
    """)
LABEL_EXISTS = text("SELECT key FROM ml.label WHERE key = ANY(:keys)")


def put_meal(conn: Connection, user_id: uuid.UUID, meal_id: uuid.UUID, body: MealIn) -> Saved:
    """Create (`row_version` None) or replace one meal and its day summaries, in `conn`'s
    transaction."""
    if not 1 <= len(body.items) <= MAX_ITEMS:
        raise MealError("VALIDATION_ERROR", {"fields": [{"field": "items", "issue": "1 to 50"}]})
    new_day = local_date(body.occurred_at, body.timezone)
    before = conn.execute(MEAL_BY_ID, {"u": user_id, "id": meal_id}).one_or_none()
    days = q.lock_days(conn, user_id, {new_day} | ({before.local_date} if before else set()))
    current = conn.execute(MEAL_FOR_UPDATE, {"u": user_id, "id": meal_id}).one_or_none()
    if current is not None and before is not None and current.local_date != before.local_date:
        # Another writer moved it after our first read; our version check below fails anyway.
        days = sorted({*days, current.local_date})
    if body.row_version is None and current is not None:
        raise MealError("VERSION_CONFLICT", {"current": meal_out(conn, user_id, current)})
    if body.row_version is not None and (
        current is None or current.row_version != body.row_version
    ):
        details = {"current": meal_out(conn, user_id, current) if current else None}
        raise MealError("VERSION_CONFLICT", details)

    found = catalogue.visible_foods(conn, [i.food_id for i in body.items])
    missing = sorted({str(i.food_id) for i in body.items if i.food_id not in found})
    if missing:
        raise MealError("FOOD_NOT_FOUND", {"food_ids": missing})
    _check_items(conn, user_id, meal_id, body.items)

    params = {
        "u": user_id,
        "id": meal_id,
        "occurred_at": body.occurred_at,
        "local_date": new_day,
        "meal_type": body.meal_type,
        "source": body.source,
        "note": body.note,
    }
    if current is None:
        conn.execute(INSERT_MEAL, params)
        conn.execute(FORGET_TOMBSTONE, {"u": user_id, "id": meal_id})
    else:
        conn.execute(UPDATE_MEAL, params)
    conn.execute(
        DELETE_OTHER_ITEMS, {"u": user_id, "meal": meal_id, "keep": [i.id for i in body.items]}
    )
    for item in body.items:
        snapshot = catalogue.nutrients_for(found[item.food_id], item.quantity_g)
        conn.execute(
            UPSERT_ITEM,
            {
                "u": user_id,
                "id": item.id,
                "meal": meal_id,
                "food_id": item.food_id,
                "display_name": item.display_name,
                "quantity_g": item.quantity_g,
                "cooking_method": item.cooking_method,
                "recognition_id": item.recognition_id,
                "position": item.position,
                **snapshot,
            },
        )
        conn.execute(
            TOUCH_RECENT, {"u": user_id, "food_id": item.food_id, "quantity_g": item.quantity_g}
        )
        if item.recognition_id is not None:
            _confirm(conn, user_id, item)
    q.recompute_meal(conn, user_id, meal_id)
    q.recompute_days(conn, user_id, days)
    meal = conn.execute(MEAL_BY_ID, {"u": user_id, "id": meal_id}).one()
    return Saved(
        created=current is None,
        meal=meal_out(conn, user_id, meal),
        day_summary=day_summary(conn, user_id, new_day),
        days=list(days),
    )


def _check_items(
    conn: Connection, user_id: uuid.UUID, meal_id: uuid.UUID, items: Sequence[ItemIn]
) -> None:
    ids = [i.id for i in items]
    if len(set(ids)) != len(ids):
        raise MealError(
            "VALIDATION_ERROR", {"fields": [{"field": "items", "issue": "duplicate item id"}]}
        )
    elsewhere = (
        conn.execute(ITEMS_ELSEWHERE, {"u": user_id, "ids": ids, "meal": meal_id}).scalars().all()
    )
    if elsewhere:
        issue = "item id belongs to another meal"
        raise MealError("VALIDATION_ERROR", {"fields": [{"field": "items", "issue": issue}]})
    labels = {i.chosen_label for i in items if i.chosen_label}
    if labels:
        known = set(conn.execute(LABEL_EXISTS, {"keys": list(labels)}).scalars())
        if unknown := labels - known:
            issue = f"unknown label {sorted(unknown)[0]}"
            raise MealError(
                "VALIDATION_ERROR", {"fields": [{"field": "chosen_label", "issue": issue}]}
            )


def _confirm(conn: Connection, user_id: uuid.UUID, item: ItemIn) -> None:
    assert item.recognition_id is not None
    made = id_time(item.recognition_id)
    conn.execute(
        CONFIRM_RECOGNITION,
        {
            "u": user_id,
            "id": item.recognition_id,
            "chosen_label": item.chosen_label,
            "quantity_g": item.quantity_g,
            "since": made - timedelta(minutes=5),
            "until": made + timedelta(minutes=5),
        },
    )


DELETE_MEAL = text("DELETE FROM nutrition.meal WHERE user_id = :u AND id = :id")
TOMBSTONE = text("""
    INSERT INTO ops.sync_tombstone (user_id, entity, entity_id) VALUES (:u, 'meal', :id)
    ON CONFLICT (user_id, entity, entity_id) DO UPDATE SET deleted_at = now()
    """)


def delete_meal(conn: Connection, user_id: uuid.UUID, meal_id: uuid.UUID) -> None:
    """Delete a meal, recompute its day, and leave a tombstone for the other phones."""
    meal = conn.execute(MEAL_BY_ID, {"u": user_id, "id": meal_id}).one_or_none()
    if meal is None:
        raise MealError("NOT_FOUND", {"meal_id": str(meal_id)})
    q.lock_days(conn, user_id, [meal.local_date])
    conn.execute(DELETE_MEAL, {"u": user_id, "id": meal_id})
    q.recompute_days(conn, user_id, [meal.local_date])
    conn.execute(TOMBSTONE, {"u": user_id, "id": meal_id})


# ---- reads ----


def _num(value: Any) -> float | None:
    return None if value is None else float(value)


def item_out(row: Row[Any]) -> dict[str, Any]:
    return {
        "id": row.id,
        "food_id": row.food_id,
        "display_name": row.display_name,
        "quantity_g": float(row.quantity_g),
        "cooking_method": row.cooking_method,
        "kcal": float(row.kcal),
        "protein_g": float(row.protein_g),
        "carbs_g": float(row.carbs_g),
        "fat_g": float(row.fat_g),
        "fiber_g": _num(row.fiber_g),
        "recognition_id": row.recognition_id,
        "position": row.position,
    }


def meal_dict(row: Row[Any], items: Sequence[Row[Any]]) -> dict[str, Any]:
    return {
        "id": row.id,
        "occurred_at": row.occurred_at.astimezone(UTC).isoformat(),
        "local_date": row.local_date.isoformat(),
        "meal_type": row.meal_type,
        "source": row.source,
        "note": row.note,
        "totals": {k: float(getattr(row, k)) for k in catalogue.NUTRIENTS},
        "item_count": row.item_count,
        "row_version": row.row_version,
        "items": [item_out(i) for i in items],
    }


def meal_out(conn: Connection, user_id: uuid.UUID, row: Row[Any]) -> dict[str, Any]:
    return meal_dict(row, q.items_for_meals(conn, user_id, [row.id])[row.id])


def meals_out(
    conn: Connection, user_id: uuid.UUID, rows: Sequence[Row[Any]]
) -> list[dict[str, Any]]:
    """Q5: one query for every item of a page of meals."""
    items = q.items_for_meals(conn, user_id, [r.id for r in rows])
    return [meal_dict(r, items[r.id]) for r in rows]


def get_meal(conn: Connection, user_id: uuid.UUID, meal_id: uuid.UUID) -> dict[str, Any] | None:
    row = conn.execute(MEAL_BY_ID, {"u": user_id, "id": meal_id}).one_or_none()
    return None if row is None else meal_out(conn, user_id, row)


TARGET_ON = text("""
    SELECT kcal, protein_g, carbs_g, fat_g FROM nutrition.target
     WHERE user_id = :u AND effective_from <= :day ORDER BY effective_from DESC LIMIT 1
    """)


def summary_dict(day: date, row: Row[Any] | None, target: Row[Any] | None = None) -> dict[str, Any]:
    if row is not None:
        targets = {
            "kcal": _num(row.target_kcal),
            "protein_g": _num(row.target_protein_g),
            "carbs_g": _num(row.target_carbs_g),
            "fat_g": _num(row.target_fat_g),
        }
        totals = {k: float(getattr(row, k)) for k in catalogue.NUTRIENTS}
        count = row.meal_count
    else:
        targets = {
            k: _num(getattr(target, k)) if target else None
            for k in ("kcal", "protein_g", "carbs_g", "fat_g")
        }
        totals, count = dict.fromkeys(catalogue.NUTRIENTS, 0.0), 0
    return {"date": day.isoformat(), **totals, "meal_count": count, "targets": targets}


def day_summary(conn: Connection, user_id: uuid.UUID, day: date) -> dict[str, Any]:
    """Q1: the dashboard row; before anything is logged, zeros and the target in force."""
    row = q.day_totals(conn, user_id, day)
    target = (
        None
        if row is not None
        else conn.execute(TARGET_ON, {"u": user_id, "day": day}).one_or_none()
    )
    return summary_dict(day, row, target)
