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
- `GET /v1/foods/search` ranks with `app/nutrition/catalogue.py` (prd/03 §8); `/recent` is
  the user's 30 most recent foods (Q23).
- `POST /v1/foods` creates a custom food (`per_100g`) or a recipe (`ingredients`) under an id
  from the phone; a retry with the same id returns the same food. `PATCH` edits it, and
  meals already logged keep their snapshot (D18). `DELETE` archives it.
- `POST /v1/nutrition/preview` computes a portion's nutrients without writing anything; it
  drives the live numbers under the portion slider.
- `GET /v1/meta/food-labels` is the classifier's vocabulary with each label's cooking
  methods, served with an `ETag` (prd/02 §14).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Connection, text

from app.api.v1.auth import Strict
from app.api.v1.deps import CurrentUser, current_user, database, user_conn
from app.core.problems import ERROR_RESPONSES, ApiError
from app.core.uuid7 import InvalidClientIdError, check_client_id
from app.db.queries import foods as food_queries
from app.db.queries.foods import InvalidBarcodeError, normalise_gtin
from app.db.session import Database
from app.nutrition import barcode, catalogue
from app.nutrition.importers.off import ATTRIBUTION

router = APIRouter(prefix="/v1/foods", tags=["foods"], responses=ERROR_RESPONSES)
nutrition_router = APIRouter(prefix="/v1/nutrition", tags=["foods"], responses=ERROR_RESPONSES)
meta_router = APIRouter(prefix="/v1/meta", tags=["meta"], responses=ERROR_RESPONSES)

CookingMethod = Literal[
    "none", "raw", "grilled", "fried", "baked", "boiled", "steamed", "roasted", "sauteed"
]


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


class IngredientOut(BaseModel):
    food_id: uuid.UUID
    quantity_g: float


class FoodDetailOut(FoodOut):
    archived: bool
    ingredients: list[IngredientOut] | None


class SearchItem(BaseModel):
    id: uuid.UUID
    name: str
    brand: str | None
    kcal_per_100g: float
    quality: str
    source: str
    is_custom: bool
    recent: bool


class SearchOut(BaseModel):
    items: list[SearchItem]


class RecentItem(SearchItem):
    last_quantity_g: float | None


class RecentOut(BaseModel):
    items: list[RecentItem]


class Per100gIn(Strict):
    kcal: float = Field(ge=0, le=910)
    protein_g: float = Field(ge=0, le=100)
    carbs_g: float = Field(ge=0, le=100)
    fat_g: float = Field(ge=0, le=100)
    fiber_g: float | None = Field(default=None, ge=0, le=100)
    sugar_g: float | None = Field(default=None, ge=0, le=100)
    sat_fat_g: float | None = Field(default=None, ge=0, le=100)
    sodium_mg: float | None = Field(default=None, ge=0, le=40_000)


class IngredientIn(Strict):
    food_id: uuid.UUID
    quantity_g: float = Field(gt=0, le=5000)


class FoodIn(Strict):
    """A custom food (`per_100g`) or a recipe (`ingredients`), exactly one of the two."""

    id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    brand: str | None = Field(default=None, max_length=100)
    per_100g: Per100gIn | None = None
    ingredients: list[IngredientIn] | None = Field(default=None, min_length=1, max_length=50)
    is_liquid: bool = False
    default_serving_g: float | None = Field(default=None, gt=0, le=5000)

    @field_validator("id")
    @classmethod
    def _v7(cls, value: uuid.UUID) -> uuid.UUID:
        try:
            check_client_id(value)
        except InvalidClientIdError:
            raise ValueError("not a fresh UUIDv7") from None
        return value


class FoodPatch(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    brand: str | None = Field(default=None, max_length=100)
    per_100g: Per100gIn | None = None
    ingredients: list[IngredientIn] | None = Field(default=None, min_length=1, max_length=50)
    is_liquid: bool | None = None
    default_serving_g: float | None = Field(default=None, gt=0, le=5000)


class PreviewItemIn(Strict):
    food_id: uuid.UUID
    quantity_g: float = Field(gt=0, le=5000)
    cooking_method: CookingMethod = "none"


class PreviewIn(Strict):
    items: list[PreviewItemIn] = Field(min_length=1, max_length=50)


class Nutrients(BaseModel):
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float | None


class PreviewItemOut(Nutrients):
    food_id: uuid.UUID


class PreviewOut(BaseModel):
    items: list[PreviewItemOut]
    totals: Nutrients


class FoodLabel(BaseModel):
    key: str
    display_name: str
    taxonomy: str
    cooking_methods: list[str]


class FoodLabelsOut(BaseModel):
    labels: list[FoodLabel]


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


def _search_item(row: Any, recent: bool) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "brand": row.brand,
        "kcal_per_100g": float(row.kcal),
        "quality": row.quality,
        "source": row.source,
        "is_custom": row.source in ("custom", "recipe"),
        "recent": recent,
    }


def _catalogue_error(error: catalogue.CatalogueError) -> ApiError:
    return ApiError(error.code, details=error.details)


@router.get("/search", response_model=SearchOut)
def search(
    q: Annotated[str, Query(min_length=1, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=50)] = 25,
    branded: bool = False,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> SearchOut:
    try:
        found = catalogue.search(conn, user.id, q, branded=branded, limit=limit)
    except catalogue.InvalidQuery:
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "q", "issue": "2 to 60 characters"}]},
        ) from None
    return SearchOut(items=[SearchItem(**_search_item(s.row, s.recent)) for s in found])


@router.get("/recent", response_model=RecentOut)
def recent(
    user: CurrentUser = Depends(current_user), conn: Connection = Depends(user_conn)
) -> RecentOut:
    rows = food_queries.recent(conn, user.id, limit=30)
    items = [
        RecentItem(
            **_search_item(r, True),
            last_quantity_g=None if r.last_quantity_g is None else float(r.last_quantity_g),
        )
        for r in rows
    ]
    return RecentOut(items=items)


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


def _detail(conn: Connection, row: Any) -> FoodDetailOut:
    ingredients = None
    if row.source == "recipe":
        ingredients = [
            IngredientOut(food_id=i.food_id, quantity_g=float(i.quantity_g))
            for i in catalogue.ingredients_of(conn, row.id)
        ]
    return FoodDetailOut(
        **food_out(row).model_dump(), archived=row.archived_at is not None, ingredients=ingredients
    )


@router.get("/{food_id}", response_model=FoodDetailOut)
def get_food(food_id: uuid.UUID, conn: Connection = Depends(user_conn)) -> FoodDetailOut:
    row = catalogue.food(conn, food_id)
    if row is None:
        raise ApiError("FOOD_NOT_FOUND", details={"food_id": str(food_id)})
    return _detail(conn, row)


def _fields(body: FoodIn | FoodPatch, current: Any = None) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "name": body.name if body.name is not None else current.name,
        "brand": (
            body.brand if "brand" in body.model_fields_set else getattr(current, "brand", None)
        ),
        "is_liquid": body.is_liquid if body.is_liquid is not None else current.is_liquid,
        "default_serving_g": (
            body.default_serving_g
            if "default_serving_g" in body.model_fields_set or current is None
            else current.default_serving_g
        ),
    }
    if body.per_100g is not None:
        fields.update(body.per_100g.model_dump())
    elif current is not None:
        fields.update({k: getattr(current, k) for k in catalogue.PER_100G})
    return fields


def _ingredients(body: FoodIn | FoodPatch) -> list[catalogue.Ingredient] | None:
    if body.ingredients is None:
        return None
    return [catalogue.Ingredient(i.food_id, i.quantity_g) for i in body.ingredients]


@router.post("", response_model=FoodDetailOut, status_code=201)
def create_food(
    body: FoodIn,
    response: Response,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> FoodDetailOut:
    if (body.per_100g is None) == (body.ingredients is None):
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "per_100g", "issue": "give per_100g or ingredients"}]},
        )
    existed = catalogue.food(conn, body.id) is not None
    try:
        row = catalogue.save_food(
            conn, user.id, body.id, _fields(body), _ingredients(body), create=True
        )
    except catalogue.CatalogueError as error:
        raise _catalogue_error(error) from None
    if existed:
        response.status_code = 200
    return _detail(conn, row)


@router.patch("/{food_id}", response_model=FoodDetailOut)
def edit_food(
    food_id: uuid.UUID,
    body: FoodPatch,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> FoodDetailOut:
    current = catalogue.food(conn, food_id)
    if current is None or current.owner_user_id != user.id:
        raise ApiError("FOOD_NOT_FOUND", details={"food_id": str(food_id)})
    if current.source == "custom" and body.ingredients is not None:
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "ingredients", "issue": "not a recipe"}]},
        )
    if current.source == "recipe" and body.per_100g is not None:
        raise ApiError(
            "VALIDATION_ERROR",
            details={
                "fields": [
                    {"field": "per_100g", "issue": "a recipe's values come from its ingredients"}
                ]
            },
        )
    try:
        row = catalogue.save_food(
            conn, user.id, food_id, _fields(body, current), _ingredients(body), create=False
        )
    except catalogue.CatalogueError as error:
        raise _catalogue_error(error) from None
    return _detail(conn, row)


@router.delete("/{food_id}", status_code=204)
def delete_food(
    food_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    try:
        catalogue.archive_food(conn, user.id, food_id)
    except catalogue.CatalogueError as error:
        raise _catalogue_error(error) from None
    return Response(status_code=204)


@nutrition_router.post("/preview", response_model=PreviewOut)
def preview(body: PreviewIn, conn: Connection = Depends(user_conn)) -> PreviewOut:
    found = catalogue.visible_foods(conn, [i.food_id for i in body.items])
    missing = [str(i.food_id) for i in body.items if i.food_id not in found]
    if missing:
        raise ApiError("FOOD_NOT_FOUND", details={"food_ids": missing})
    portions = [catalogue.nutrients_for(found[i.food_id], i.quantity_g) for i in body.items]
    return PreviewOut(
        items=[
            PreviewItemOut(food_id=i.food_id, **p)  # type: ignore[arg-type]
            for i, p in zip(body.items, portions, strict=True)
        ],
        totals=Nutrients(**catalogue.totals(portions)),
    )


FOOD_LABELS = text("""
    SELECT l.key, l.display_name, l.taxonomy,
           coalesce(array_agg(m.cooking_method ORDER BY m.cooking_method <> 'none',
                              m.cooking_method) FILTER (WHERE m.cooking_method IS NOT NULL),
                    '{}') AS cooking_methods
      FROM ml.label l LEFT JOIN nutrition.label_food_map m ON m.label_key = l.key
     WHERE l.is_active
     GROUP BY l.key, l.display_name, l.taxonomy
     ORDER BY l.key
    """)


@meta_router.get("/food-labels", response_model=FoodLabelsOut)
def food_labels(
    request: Request, response: Response, conn: Connection = Depends(user_conn)
) -> FoodLabelsOut | Response:
    labels = [
        {
            "key": r.key,
            "display_name": r.display_name,
            "taxonomy": r.taxonomy,
            "cooking_methods": list(r.cooking_methods),
        }
        for r in conn.execute(FOOD_LABELS)
    ]
    body = json.dumps(labels, sort_keys=True).encode()
    etag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return FoodLabelsOut(labels=[FoodLabel(**label) for label in labels])
