"""
app/api/v1/me.py
================

WHY THIS FILE EXISTS
--------------------
The account routes (prd/02 §5.2): the bootstrap `GET /me`, profile edits, the phone's device
record and consents. Account deletion (`DELETE /me`) is here too; the work it starts runs in
the `delete_account` job.

HOW IT WORKS
------------
Each route runs in the request's transaction, already scoped to the signed-in user
(`user_conn`). `birth_date` and `email` aren't editable here: the age gate would mean nothing
if `birth_date` could change, and email changes need re-authentication.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Header, Response
from pydantic import Field, field_validator
from sqlalchemy import Connection

from app.api.v1.auth import Strict
from app.api.v1.deps import CurrentUser, current_user, forget_cached_status, user_conn
from app.identity import account, deletion
from app.identity.service import consume_reauth

router = APIRouter(prefix="/v1/me", tags=["me"])


class PatchMeIn(Strict):
    row_version: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=60)
    height_cm: float | None = Field(default=None, ge=100, le=250)
    sex: Literal["female", "male"] | None = None
    unit_system: Literal["metric", "imperial"] | None = None
    locale: str | None = Field(default=None, min_length=2, max_length=35)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("timezone")
    @classmethod
    def _iana(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError("not an IANA time zone") from None
        return value


class DeviceIn(Strict):
    platform: Literal["ios", "android", "web"]
    app_version: str = Field(min_length=1, max_length=32)
    model: str | None = Field(default=None, max_length=64)
    os_version: str | None = Field(default=None, max_length=32)
    push_token: str | None = Field(default=None, min_length=1, max_length=256)
    has_lidar: bool = False
    has_arcore_depth: bool = False


class ConsentIn(Strict):
    granted: bool
    document_version: str = Field(min_length=1, max_length=64)
    confirm_delete: bool = False


@router.get("")
def get_me(
    user: CurrentUser = Depends(current_user), conn: Connection = Depends(user_conn)
) -> dict[str, Any]:
    return account.me(conn, user.id)


@router.patch("")
def patch_me(
    body: PatchMeIn,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True, exclude={"row_version"})
    account.patch_me(conn, user.id, changes, body.row_version)
    return account.me(conn, user.id)


@router.put("/devices/{device_id}", status_code=204)
def put_device(
    device_id: uuid.UUID,
    body: DeviceIn,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    account.put_device(conn, user.id, device_id, body.model_dump())
    return Response(status_code=204)


@router.get("/consents")
def get_consents(
    user: CurrentUser = Depends(current_user), conn: Connection = Depends(user_conn)
) -> dict[str, Any]:
    return account.consents_detail(conn, user.id)


@router.put("/consents/{purpose}")
def put_consent(
    purpose: str,
    body: ConsentIn,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> dict[str, Any]:
    account.put_consent(
        conn, user.id, purpose, body.granted, body.document_version, body.confirm_delete
    )
    return account.consents_detail(conn, user.id)


@router.delete("", status_code=202)
def delete_me(
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
    x_reauth_token: str | None = Header(default=None),
) -> dict[str, Any]:
    consume_reauth(conn, user.id, x_reauth_token)
    body = deletion.request_deletion(conn, user.id)
    forget_cached_status(user.id)
    return body
