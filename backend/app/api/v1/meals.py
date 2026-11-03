"""
app/api/v1/meals.py
===================

WHY THIS FILE EXISTS
--------------------
The meal log and the dashboard (prd/02 §5.7): saving, reading and deleting meals, the history
list, and each day's totals against its targets.

HOW IT WORKS
------------
- `PUT /v1/meals/{id}` takes the phone's UUIDv7, so a meal logged offline keeps its id when it
  syncs. `row_version: null` creates (`201`); a number replaces (`200`). Either way the
  response carries the day's new summary, so the dashboard needs no second call. The write
  path is `app/nutrition/meals.py`.
- `GET /v1/meals` pages newest first with an opaque keyset cursor (prd/02 §6, Q4), never an
  offset, so a meal logged meanwhile can't shift the pages.
- `GET /v1/days/{date}` is the dashboard (Q1 + Q3 + Q5); `GET /v1/days` the summaries for a
  chart, at most 92 days (Q2).
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import date, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query, Response
from fastapi.encoders import jsonable_encoder
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy import Connection

from app.api.v1.auth import Strict
from app.api.v1.deps import CurrentUser, current_user, user_conn
from app.api.v1.foods import CookingMethod
from app.api.v1.params import ClientId
from app.core.problems import ERROR_RESPONSES, ApiError
from app.core.uuid7 import InvalidClientIdError, check_client_id
from app.db.queries import meals as q
from app.nutrition import meals

router = APIRouter(prefix="/v1", tags=["meals"], responses=ERROR_RESPONSES)

MAX_CHART_DAYS = 92


class MealItemIn(Strict):
    id: uuid.UUID
    food_id: uuid.UUID
    quantity_g: float = Field(gt=0, le=5000)
    cooking_method: CookingMethod = "none"
    display_name: str = Field(min_length=1, max_length=80)
    recognition_id: uuid.UUID | None = None
    chosen_label: str | None = Field(default=None, max_length=120)
    position: int = Field(default=0, ge=0, le=49)

    @field_validator("id")
    @classmethod
    def _v7(cls, value: uuid.UUID) -> uuid.UUID:
        try:
            check_client_id(value)
        except InvalidClientIdError:
            raise ValueError("not a fresh UUIDv7") from None
        return value


class MealIn(Strict):
    occurred_at: AwareDatetime
    timezone: str = Field(min_length=1, max_length=64)
    meal_type: Literal["breakfast", "lunch", "dinner", "snack"]
    source: Literal["photo", "barcode", "search", "manual", "quick_add", "recipe"]
    note: str | None = Field(default=None, max_length=500)
    row_version: int | None = Field(default=None, ge=1)
    items: list[MealItemIn] = Field(min_length=1, max_length=50)

    @field_validator("timezone")
    @classmethod
    def _iana(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("not an IANA time zone") from None
        return value


class MealItemOut(BaseModel):
    id: uuid.UUID
    food_id: uuid.UUID
    display_name: str
    quantity_g: float
    cooking_method: str
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float | None
    recognition_id: uuid.UUID | None
    position: int


class Totals(BaseModel):
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float


class MealOut(BaseModel):
    id: uuid.UUID
    occurred_at: str
    local_date: str
    meal_type: str
    source: str
    note: str | None
    totals: Totals
    item_count: int
    row_version: int
    items: list[MealItemOut]


class Targets(BaseModel):
    kcal: float | None
    protein_g: float | None
    carbs_g: float | None
    fat_g: float | None


class DaySummary(Totals):
    date: str
    meal_count: int
    targets: Targets


class SavedMealOut(BaseModel):
    meal: MealOut
    day_summary: DaySummary


class MealPage(BaseModel):
    items: list[MealOut]
    next_cursor: str | None


class DayOut(BaseModel):
    date: str
    summary: DaySummary
    meals: list[MealOut]


class DaysOut(BaseModel):
    days: list[DaySummary]


def _meal_error(error: meals.MealError) -> ApiError:
    return ApiError(error.code, details=jsonable_encoder(error.details))


@router.put("/meals/{id}", response_model=SavedMealOut)
def put_meal(
    id: ClientId,  # noqa: A002 - the path's name
    body: MealIn,
    response: Response,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> SavedMealOut:
    meal = meals.MealIn(
        occurred_at=body.occurred_at,
        timezone=body.timezone,
        meal_type=body.meal_type,
        source=body.source,
        note=body.note,
        row_version=body.row_version,
        items=[meals.ItemIn(**i.model_dump()) for i in body.items],
    )
    try:
        saved = meals.put_meal(conn, user.id, id, meal)
    except meals.MealError as error:
        raise _meal_error(error) from None
    response.status_code = 201 if saved.created else 200
    return SavedMealOut(meal=MealOut(**saved.meal), day_summary=DaySummary(**saved.day_summary))


@router.get("/meals/{meal_id}", response_model=MealOut)
def get_meal(
    meal_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> MealOut:
    found = meals.get_meal(conn, user.id, meal_id)
    if found is None:
        raise ApiError("NOT_FOUND", details={"meal_id": str(meal_id)})
    return MealOut(**found)


@router.delete("/meals/{meal_id}", status_code=204)
def delete_meal(
    meal_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    try:
        meals.delete_meal(conn, user.id, meal_id)
    except meals.MealError as error:
        raise _meal_error(error) from None
    return Response(status_code=204)


def _encode(after: tuple[date, datetime, uuid.UUID]) -> str:
    day, at, meal_id = after
    raw = json.dumps({"d": day.isoformat(), "t": at.isoformat(), "id": str(meal_id)})
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode(cursor: str) -> tuple[date, datetime, uuid.UUID]:
    try:
        raw = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        return date.fromisoformat(raw["d"]), datetime.fromisoformat(raw["t"]), uuid.UUID(raw["id"])
    except (ValueError, KeyError, TypeError, binascii.Error):
        raise ApiError(
            "VALIDATION_ERROR", details={"fields": [{"field": "cursor", "issue": "invalid"}]}
        ) from None


@router.get("/meals", response_model=MealPage)
def list_meals(
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> MealPage:
    after = _decode(cursor) if cursor else None
    rows = q.meal_history(conn, user.id, limit + 1, after)
    page, more = rows[:limit], len(rows) > limit
    last = page[-1] if page else None
    next_cursor = _encode((last.local_date, last.occurred_at, last.id)) if more and last else None
    return MealPage(
        items=[MealOut(**m) for m in meals.meals_out(conn, user.id, page)],
        next_cursor=next_cursor,
    )


@router.get("/days/{day}", response_model=DayOut)
def get_day(
    day: date,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> DayOut:
    summary = meals.day_summary(conn, user.id, day)
    day_meals = meals.meals_out(conn, user.id, q.day_meals(conn, user.id, day))
    return DayOut(
        date=day.isoformat(),
        summary=DaySummary(**summary),
        meals=[MealOut(**m) for m in day_meals],
    )


@router.get("/days", response_model=DaysOut)
def list_days(
    from_: Annotated[date, Query(alias="from")],
    to: date,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> DaysOut:
    if to < from_ or to - from_ >= timedelta(days=MAX_CHART_DAYS):
        raise ApiError(
            "VALIDATION_ERROR",
            details={
                "fields": [{"field": "to", "issue": f"from..to spans 1 to {MAX_CHART_DAYS} days"}]
            },
        )
    rows = q.week(conn, user.id, from_, to)
    return DaysOut(days=[DaySummary(**meals.summary_dict(r.local_date, r)) for r in rows])
