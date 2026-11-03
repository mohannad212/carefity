"""
app/api/v1/foods.py
===================

WHY THIS FILE EXISTS
--------------------
The food routes (prd/02 §5.6): finding a food to log, by barcode, by search, from what the
user ate recently, and creating their own. Every number comes from our catalogue
(`nutrition.food`), never from a third-party call made while the user waits, except the one
live Open Food Facts lookup for a barcode we haven't imported yet (prd/03 R7, §7.2).

HOW IT WORKS
------------
- `GET /v1/foods/barcode/{gtin}`: the code is normalised to GTIN-14 first (`422` when it
  isn't a valid barcode), then `app/nutrition/barcode.py` looks it up. A miss is `404
  FOOD_NOT_FOUND` with `details.suggest: "create_custom"`, and a background retry is queued.
- Products from Open Food Facts carry the ODbL attribution the app shows with them.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.api.v1.deps import CurrentUser, current_user, database
from app.core.problems import ERROR_RESPONSES, ApiError
from app.db.queries.foods import InvalidBarcodeError, normalise_gtin
from app.db.session import Database
from app.nutrition import barcode
from app.nutrition.importers.off import ATTRIBUTION

router = APIRouter(prefix="/v1/foods", tags=["foods"], responses=ERROR_RESPONSES)


class Per100g(BaseModel):
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float | None


class FoodOut(BaseModel):
    id: uuid.UUID
    name: str
    brand: str | None
    per_100g: Per100g
    is_liquid: bool
    default_serving_g: float | None
    source: str
    quality: str
    is_custom: bool
    attribution: str | None


def food_out(row: Any) -> FoodOut:
    def num(value: Any) -> float | None:
        return None if value is None else float(value)

    return FoodOut(
        id=row.id,
        name=row.name,
        brand=row.brand,
        per_100g=Per100g(
            kcal=float(row.kcal),
            protein_g=float(row.protein_g),
            carbs_g=float(row.carbs_g),
            fat_g=float(row.fat_g),
            fiber_g=num(row.fiber_g),
        ),
        is_liquid=row.is_liquid,
        default_serving_g=num(row.default_serving_g),
        source=row.source,
        quality=row.quality,
        is_custom=row.source in ("custom", "recipe"),
        attribution=ATTRIBUTION if row.source == "off" else None,
    )


@router.get("/barcode/{gtin}", response_model=FoodOut)
def by_barcode(
    gtin: str,
    request: Request,
    user: CurrentUser = Depends(current_user),
    db: Database = Depends(database),
) -> FoodOut:
    try:
        code = normalise_gtin(gtin)
    except InvalidBarcodeError:
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "gtin", "issue": "not a valid barcode"}]},
        ) from None
    result = barcode.lookup(db, user.id, code, request.app.state.off_client)
    if result.food is None:
        raise ApiError("FOOD_NOT_FOUND", details={"gtin": code, "suggest": "create_custom"})
    return food_out(result.food)
