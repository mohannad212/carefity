"""
app/api/v1/body.py
==================

The InBody routes (prd/02 §5.11, prd/07 §2). The flow lives in `app/body/inbody/service.py`;
these are its HTTP shapes.

- `POST /v1/inbody` (multipart: `file`, `measured_at`, `timezone`) → `202 {job_id, inbody_id}`;
  the app follows the job with `GET /v1/jobs/{id}`.
- `GET /v1/inbody/{id}`: the values, what the model read, the flags, `fields_needing_review`,
  `weight_mismatch` (I9's "Is this your report?") and the readout's explanations.
- `PATCH /v1/inbody/{id}` `{row_version, values}`: corrections before confirming.
- `POST /v1/inbody/{id}/confirm` `{row_version, reviewed_fields, keep_source}`.
- `GET /v1/inbody?cursor=` (newest first) and `DELETE /v1/inbody/{id}`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import Connection

from app.api.v1.auth import Strict
from app.api.v1.deps import CurrentUser, current_user, database, user_conn
from app.api.v1.sync import decode_cursor, encode_cursor
from app.body.inbody import service
from app.body.inbody.schema import FIELD_COLUMNS
from app.core.problems import ERROR_RESPONSES, ApiError
from app.db.session import Database

router = APIRouter(prefix="/v1", tags=["body"], responses=ERROR_RESPONSES)


class InBodyStarted(BaseModel):
    job_id: uuid.UUID
    inbody_id: uuid.UUID


class Extracted(BaseModel):
    value: float
    unit: str | None
    confidence: str | None


class InBodyReading(BaseModel):
    id: uuid.UUID
    measured_at: datetime
    local_date: date
    source: str
    device_model: str | None
    values: dict[str, float | None]
    segmental: dict[str, dict[str, float]] | None
    extracted: dict[str, Extracted]
    corrected_fields: list[str]
    validation_flags: list[str]
    fields_needing_review: list[str]
    weight_mismatch: bool
    notes: list[str]
    confirmed: bool
    confirmed_at: datetime | None
    keep_source: bool
    row_version: int
    explainers: dict[str, str] | None = None


class InBodyPage(BaseModel):
    items: list[InBodyReading]
    next_cursor: str | None


class TargetChange(BaseModel):
    effective_from: date
    kcal: int
    method: str


class InBodyConfirmed(BaseModel):
    reading: InBodyReading
    targets: TargetChange | None


class InBodyPatch(Strict):
    row_version: int = Field(ge=1)
    values: dict[str, float | None] = Field(default_factory=dict)
    measured_at: AwareDatetime | None = None  # the test date, when the printed one was unclear

    @model_validator(mode="after")
    def _something(self) -> InBodyPatch:
        if not self.values and self.measured_at is None:
            raise ValueError("send values, measured_at or both")
        return self

    @field_validator("values")
    @classmethod
    def _known(cls, values: dict[str, float | None]) -> dict[str, float | None]:
        unknown = sorted(set(values) - set(FIELD_COLUMNS))
        if unknown:
            raise ValueError(f"unknown fields: {', '.join(unknown)}")
        return values


class InBodyConfirm(Strict):
    row_version: int = Field(ge=1)
    reviewed_fields: list[str] = Field(default_factory=list, max_length=20)
    keep_source: bool = False


class _When(Strict):
    measured_at: AwareDatetime
    timezone: str = Field(min_length=1, max_length=64)

    @field_validator("timezone")
    @classmethod
    def _iana(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("not an IANA time zone") from None
        return value


@router.post("/inbody", response_model=InBodyStarted, status_code=202)
async def upload_inbody(
    request: Request,
    file: UploadFile = File(...),
    measured_at: str = Form(...),
    timezone: str = Form(...),
    user: CurrentUser = Depends(current_user),
    db: Database = Depends(database),
) -> Any:
    from starlette.concurrency import run_in_threadpool

    try:
        when = _When.model_validate({"measured_at": measured_at, "timezone": timezone})
    except ValidationError as e:
        fields = [{"field": str(err["loc"][0]), "issue": err["msg"]} for err in e.errors()]
        raise ApiError("VALIDATION_ERROR", details={"fields": fields}) from None
    raw = await file.read()
    job_id, inbody_id = await run_in_threadpool(
        service.start, db, request.app.state.storage, user.id, user.tier, raw,
        when.measured_at, when.timezone,
    )  # fmt: skip
    return InBodyStarted(job_id=job_id, inbody_id=inbody_id)


@router.get("/inbody/{inbody_id}", response_model=InBodyReading)
def get_inbody(
    inbody_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Any:
    return service.get(conn, user.id, inbody_id)


@router.patch("/inbody/{inbody_id}", response_model=InBodyReading)
def patch_inbody(
    inbody_id: uuid.UUID,
    body: InBodyPatch,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Any:
    return service.correct(
        conn, user.id, inbody_id, body.row_version, body.values, measured_at=body.measured_at
    )


@router.post("/inbody/{inbody_id}/confirm", response_model=InBodyConfirmed)
def confirm_inbody(
    inbody_id: uuid.UUID,
    body: InBodyConfirm,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Any:
    return service.confirm(
        conn, user.id, inbody_id, body.row_version, body.reviewed_fields, body.keep_source
    )


@router.get("/inbody", response_model=InBodyPage)
def list_inbody(
    cursor: str | None = None,
    limit: int = Query(default=20, ge=1, le=50),
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Any:
    before = None
    if cursor is not None:
        t, after = decode_cursor(cursor)
        if after is None:
            raise ApiError(
                "VALIDATION_ERROR", details={"fields": [{"field": "cursor", "issue": "invalid"}]}
            )
        before = (t, after)
    items, nxt = service.page(conn, user.id, before, limit)
    return InBodyPage(
        items=items,  # type: ignore[arg-type]
        next_cursor=encode_cursor(nxt[0], nxt[1]) if nxt else None,
    )


@router.delete("/inbody/{inbody_id}", status_code=204)
def delete_inbody(
    inbody_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    service.delete(conn, user.id, inbody_id)
    return Response(status_code=204)
