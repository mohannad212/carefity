"""
app/api/v1/checkins.py
======================
Body check-ins (prd/02 §5.12, prd/07 §4). The pipeline lives in `app/body/checkins/service.py`;
these are its HTTP shapes. Every photo URL is signed and lasts 5 minutes (`app/media.py`).

- `POST /v1/checkins` `{id, taken_at, timezone}` → `201` (`200` for an id that exists).
- `PUT /v1/checkins/{id}/photos/{view}` (multipart `image`, `capture_meta`) → the check-in.
- `POST /v1/checkins/{id}/complete`; `GET /v1/checkins?before=`; `GET /v1/checkins/{id}`.
- `DELETE /v1/checkins/{id}` and `DELETE /v1/checkins/{id}/photos/{view}`.
- `GET /v1/media/{token}`: a signed photo URL in local storage (R2 serves its own).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy import Connection

from app import media
from app.api.v1.deps import CurrentUser, current_user, database, user_conn
from app.body.checkins import service
from app.core.problems import ERROR_RESPONSES, ApiError
from app.db.session import Database
from app.storage import InvalidKey

router = APIRouter(prefix="/v1", tags=["checkins"], responses=ERROR_RESPONSES)
ViewName = Literal["front", "side", "back"]


class CheckinCreate(BaseModel):
    id: uuid.UUID
    taken_at: AwareDatetime
    timezone: str

    @field_validator("timezone")
    @classmethod
    def _iana(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("not an IANA time zone") from None
        return value


class PhotoWarning(BaseModel):
    check: str  # a prd/07 §4.2 advice check, e.g. "whole_body", "light"


class CheckinPhoto(BaseModel):
    id: uuid.UUID
    view: ViewName
    url: str | None  # full size: on GET /checkins/{id} and after an upload
    thumb_url: str
    width: int
    height: int
    face_redacted: bool
    landmarks: list[list[float]] | None  # the server's, normalised: the ghost overlay
    warnings: list[PhotoWarning]  # advice the photo was kept with (prd/07 §4.2); [] when clean
    created_at: datetime


class Checkin(BaseModel):
    id: uuid.UUID
    sequence_no: int
    taken_at: datetime
    local_date: date
    status: Literal["capturing", "complete", "rejected"]
    photos: dict[ViewName, CheckinPhoto | None]
    missing_views: list[ViewName]


class CheckinPage(BaseModel):
    items: list[Checkin]
    next_before: int | None


def _signed(request: Request, out: dict[str, Any]) -> dict[str, Any]:
    storage, base = request.app.state.storage, str(request.base_url)
    photos: dict[str, dict[str, Any] | None] = {}
    for view, p in out["photos"].items():
        if p is None:
            photos[view] = None
            continue
        key, thumb = p.pop("object_key"), p.pop("thumb_object_key")
        p["url"] = media.signed_url(storage, key, base) if key else None
        p["thumb_url"] = media.signed_url(storage, thumb, base)
        photos[view] = p
    return {**out, "photos": photos}


@router.post("/checkins", response_model=Checkin, status_code=201)
def create_checkin(
    body: CheckinCreate,
    request: Request,
    response: Response,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Any:
    out, created = service.create(
        conn, user.id, body.id, body.taken_at, body.timezone, datetime.now(UTC)
    )
    if not created:
        response.status_code = 200
    return _signed(request, out)


@router.put("/checkins/{checkin_id}/photos/{view}", response_model=Checkin)
async def put_checkin_photo(
    checkin_id: uuid.UUID,
    view: ViewName,
    request: Request,
    image: UploadFile = File(...),
    capture_meta: str | None = Form(default=None),
    user: CurrentUser = Depends(current_user),
    db: Database = Depends(database),
) -> Any:
    from starlette.concurrency import run_in_threadpool

    raw = await image.read()
    out = await run_in_threadpool(
        service.put_photo, db, request.app.state.storage, request.app.state.body_analyzer,
        user.id, checkin_id, view, raw, capture_meta, datetime.now(UTC),
    )  # fmt: skip
    return _signed(request, out)


@router.post("/checkins/{checkin_id}/complete", response_model=Checkin)
def complete_checkin(
    checkin_id: uuid.UUID,
    request: Request,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Any:
    return _signed(request, service.complete(conn, user.id, checkin_id))


@router.get("/checkins", response_model=CheckinPage)
def list_checkins(
    request: Request,
    before: int | None = Query(default=None, ge=1),
    limit: int = Query(default=20, ge=1, le=50),
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Any:
    items, next_before = service.page(conn, user.id, before, limit)
    return {"items": [_signed(request, i) for i in items], "next_before": next_before}


class Crop(BaseModel):
    box: list[float]  # x0, y0, x1, y1, normalised to the photo; may reach past its edges
    padded: bool  # the box reaches past the photo: the app fills the margin


class ViewAlignment(BaseModel):
    aspect: float  # width / height of both crops
    from_: Crop = Field(alias="from")
    to: Crop

    model_config = {"populate_by_name": True}


class Comparison(BaseModel):
    from_: Checkin = Field(alias="from")
    to: Checkin
    alignment: dict[ViewName, ViewAlignment | None]

    model_config = {"populate_by_name": True}


@router.get("/checkins/compare", response_model=Comparison, response_model_by_alias=True)
def compare_checkins(
    request: Request,
    from_id: uuid.UUID = Query(alias="from"),
    to_id: uuid.UUID = Query(alias="to"),
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Any:
    """Two complete check-ins, earlier first; free: first vs latest only (prd/07 §4.7)."""
    out = service.compare(conn, user.id, user.tier, from_id, to_id)
    return {"from": _signed(request, out["from"]), "to": _signed(request, out["to"]),
            "alignment": out["alignment"]}  # fmt: skip


@router.get("/checkins/{checkin_id}", response_model=Checkin)
def get_checkin(
    checkin_id: uuid.UUID,
    request: Request,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Any:
    return _signed(request, service.get(conn, user.id, checkin_id))


@router.delete("/checkins/{checkin_id}", status_code=204)
def delete_checkin(
    checkin_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    service.delete_checkin(conn, user.id, checkin_id)
    return Response(status_code=204)


@router.delete("/checkins/{checkin_id}/photos/{view}", status_code=204)
def delete_checkin_photo(
    checkin_id: uuid.UUID,
    view: ViewName,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    service.delete_photo(conn, user.id, checkin_id, view)
    return Response(status_code=204)


@router.get("/media/{token}", include_in_schema=False)
def get_media(token: str, request: Request) -> Response:
    """A signed URL's bytes. The token is the permission (an `<Image>` sends no header)."""
    key = media.read_token(token)
    if key is None:
        raise ApiError("NOT_FOUND")
    try:
        data = request.app.state.storage.get(key)
    except (FileNotFoundError, KeyError, InvalidKey):
        raise ApiError("NOT_FOUND") from None
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": media.CACHE_CONTROL})
