"""
app/api/v1/reviews.py
=====================

WHY THIS FILE EXISTS
--------------------
The weekly review the Sunday-night job writes (prd/02 §5.9, prd/05 §10, prd/06 §8):

- **`GET /v1/coach/weekly-reviews?limit=12`**: newest first;
- **`GET /v1/coach/weekly-reviews/{week_start}`**: one week;
- **`POST /v1/coach/weekly-reviews/{week_start}/undo`**: takes back that week's changes (a new
  calorie target, a deload brought forward) within 7 days. `409 UNDO_NOT_AVAILABLE` when
  there's nothing to undo, it was undone already, or the 7 days are over.

Each review is `{week_start, kind, metrics, body_text, changes, undone_at, undo_until}`;
`undo_until` is null when there's nothing left to undo.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import Connection

from app.api.v1.deps import CurrentUser, current_user, user_conn
from app.core.problems import ERROR_RESPONSES, ApiError
from app.engine import weekly_job

router = APIRouter(prefix="/v1", tags=["coach"], responses=ERROR_RESPONSES)


class ReviewOut(BaseModel):
    week_start: date
    kind: str
    metrics: dict[str, Any]
    body_text: str
    changes: list[dict[str, Any]]
    undone_at: str | None
    undo_until: str | None
    created_at: str


class ReviewsOut(BaseModel):
    reviews: list[ReviewOut]


@router.get("/coach/weekly-reviews", response_model=ReviewsOut)
def list_reviews(
    limit: Annotated[int, Query(ge=1, le=52)] = 12,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> ReviewsOut:
    rows = weekly_job.list_reviews(conn, user.id, limit)
    return ReviewsOut(reviews=[ReviewOut(**r) for r in rows])


@router.get("/coach/weekly-reviews/{week_start}", response_model=ReviewOut)
def get_review(
    week_start: date,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> ReviewOut:
    review = weekly_job.get_review(conn, user.id, week_start)
    if review is None:
        raise ApiError("NOT_FOUND", details={"week_start": week_start.isoformat()})
    return ReviewOut(**review)


@router.post("/coach/weekly-reviews/{week_start}/undo", response_model=ReviewOut)
def undo_review(
    week_start: date,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> ReviewOut:
    return ReviewOut(**weekly_job.undo_review(conn, user.id, week_start))
