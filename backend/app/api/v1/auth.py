"""
app/api/v1/auth.py
==================

WHY THIS FILE EXISTS
--------------------
The sign-up, sign-in and session routes (prd/02 §4.4, §4.7). Each route parses the request,
calls `app.identity.service`, and shapes the response; the rules live in the service.

HOW IT WORKS
------------
- Request models forbid unknown fields and bound every string and number like the database's
  `CHECK`s do (prd/02 §12.2), so `{"tier": "pro"}` is refused, not ignored.
- `/auth/*` routes take no `Idempotency-Key` (the user may not be signed in yet). A retried
  register gets `409 EMAIL_TAKEN`, and the app then logs in with the same credentials.
- Sensitive actions (`logout-all` here; email, password and account deletion later) need a
  fresh `X-Reauth-Token` from `POST /auth/reauth`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.api.v1.deps import CurrentUser, client_ip, current_user, database
from app.core.problems import ERROR_RESPONSES
from app.db.session import Database
from app.identity import service
from app.identity.oauth import OAuthClient

router = APIRouter(prefix="/v1/auth", tags=["auth"], responses=ERROR_RESPONSES)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DeviceIn(Strict):
    id: uuid.UUID
    platform: Literal["ios", "android", "web"]
    app_version: str = Field(min_length=1, max_length=32)
    model: str | None = Field(default=None, max_length=64)
    os_version: str | None = Field(default=None, max_length=32)
    has_lidar: bool = False
    has_arcore_depth: bool = False

    def info(self) -> service.DeviceInfo:
        return service.DeviceInfo(**self.model_dump())


class RegisterIn(Strict):
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=1, max_length=256)
    display_name: str = Field(min_length=1, max_length=60)
    birth_date: date
    timezone: str = Field(min_length=1, max_length=64)
    locale: str = Field(min_length=2, max_length=35)
    consents: dict[str, str]
    device: DeviceIn


class LoginIn(Strict):
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=1, max_length=256)
    device: DeviceIn


class RefreshIn(Strict):
    refresh_token: str = Field(min_length=1, max_length=128)
    device_id: uuid.UUID | None = None


class EmailIn(Strict):
    email: EmailStr = Field(max_length=254)


class ResetIn(Strict):
    token: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=256)


class TokenIn(Strict):
    token: str = Field(min_length=1, max_length=128)


class ReauthIn(Strict):
    password: str = Field(min_length=1, max_length=256)


class SessionOut(BaseModel):
    access_token: str
    access_expires_at: datetime
    refresh_token: str
    user_id: uuid.UUID


class ReauthOut(BaseModel):
    reauth_token: str
    expires_at: datetime


def _session(s: service.Session) -> SessionOut:
    return SessionOut(
        access_token=s.access_token,
        access_expires_at=s.access_expires_at,
        refresh_token=s.refresh_token,
        user_id=s.user_id,
    )


@router.post("/register", status_code=201, response_model=SessionOut)
def register(body: RegisterIn, request: Request, db: Database = Depends(database)) -> SessionOut:
    return _session(
        service.register(
            db,
            email=body.email,
            password=body.password,
            display_name=body.display_name,
            birth_date=body.birth_date,
            timezone=body.timezone,
            locale=body.locale,
            consents=body.consents,
            device=body.device.info(),
            ip=client_ip(request),
        )
    )


@router.post("/login", response_model=SessionOut)
def login(body: LoginIn, request: Request, db: Database = Depends(database)) -> SessionOut:
    return _session(
        service.login(
            db,
            email=body.email,
            password=body.password,
            device=body.device.info(),
            ip=client_ip(request),
        )
    )


@router.post("/refresh", response_model=SessionOut)
def refresh(body: RefreshIn, db: Database = Depends(database)) -> SessionOut:
    return _session(service.refresh(db, refresh_token=body.refresh_token, device_id=body.device_id))


@router.post("/logout", status_code=204)
def logout(user: CurrentUser = Depends(current_user), db: Database = Depends(database)) -> Response:
    service.logout(db, user.id, user.family_id)
    return Response(status_code=204)


@router.post("/logout-all", status_code=204)
def logout_all(
    user: CurrentUser = Depends(current_user),
    db: Database = Depends(database),
    x_reauth_token: str | None = Header(default=None),
) -> Response:
    with db.transaction(user.id) as conn:
        service.consume_reauth(conn, user.id, x_reauth_token)
    service.logout_all(db, user.id)
    return Response(status_code=204)


@router.post("/password/forgot", status_code=202)
def forgot_password(body: EmailIn, db: Database = Depends(database)) -> Response:
    service.forgot_password(db, body.email)
    return Response(status_code=202)


@router.post("/password/reset", status_code=204)
def reset_password(body: ResetIn, db: Database = Depends(database)) -> Response:
    service.reset_password(db, body.token, body.new_password)
    return Response(status_code=204)


@router.post("/email/verify", status_code=204)
def verify_email(body: TokenIn, db: Database = Depends(database)) -> Response:
    service.verify_email(db, body.token)
    return Response(status_code=204)


@router.post("/email/resend", status_code=202)
def resend_verification(
    user: CurrentUser = Depends(current_user), db: Database = Depends(database)
) -> Response:
    service.resend_verification(db, user.id)
    return Response(status_code=202)


@router.post("/reauth", response_model=ReauthOut)
def reauth(
    body: ReauthIn, user: CurrentUser = Depends(current_user), db: Database = Depends(database)
) -> ReauthOut:
    token, expires = service.reauth_with_password(db, user.id, body.password)
    return ReauthOut(reauth_token=token, expires_at=expires)


class OAuthIn(Strict):
    id_token: str = Field(min_length=1, max_length=8192)
    nonce: str = Field(min_length=16, max_length=128)
    authorization_code: str | None = Field(default=None, max_length=512)
    display_name: str | None = Field(default=None, min_length=1, max_length=60)
    birth_date: date | None = None
    timezone: str = Field(min_length=1, max_length=64)
    locale: str = Field(min_length=2, max_length=35)
    consents: dict[str, str] | None = None
    device: DeviceIn


def oauth_client(request: Request) -> OAuthClient:
    client: OAuthClient = request.app.state.oauth
    return client


@router.post(
    "/oauth/{provider}",
    response_model=SessionOut,
    responses={201: {"model": SessionOut, "description": "Account created"}},
)
def oauth_sign_in(
    provider: Literal["apple", "google"],
    body: OAuthIn,
    request: Request,
    response: Response,
    db: Database = Depends(database),
    client: OAuthClient = Depends(oauth_client),
) -> SessionOut:
    session, created = service.oauth_sign_in(
        db,
        client,
        provider=provider,
        id_token=body.id_token,
        nonce=body.nonce,
        authorization_code=body.authorization_code,
        display_name=body.display_name,
        birth_date=body.birth_date,
        timezone=body.timezone,
        locale=body.locale,
        consents=body.consents,
        device=body.device.info(),
        ip=client_ip(request),
    )
    response.status_code = 201 if created else 200
    return _session(session)
