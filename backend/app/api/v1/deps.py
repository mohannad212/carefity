"""
app/api/v1/deps.py
==================

WHY THIS FILE EXISTS
--------------------
Every authenticated `/v1` request goes through the same steps before its handler runs
(prd/02 §4.8): verify the access token, check the account isn't being deleted, load the
entitlement, then open the request's transaction scoped to that user. These dependencies are
those steps, so a handler can't skip one.

HOW IT WORKS
------------
- `current_user` reads `Authorization: Bearer`, verifies the JWT (`401 TOKEN_EXPIRED` tells the
  app to refresh and retry, not to log out), then loads the account status and entitlement
  in one primary-key query. The result is cached in the process for 30 seconds per user,
  because every request needs it.
- `user_conn` yields the request's connection inside `Database.transaction(user_id)`, so
  row-level security is already scoped when the handler starts.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Header, Request
from sqlalchemy import Connection, text

from app.core.problems import ApiError
from app.db.session import Database
from app.identity.tokens import verify_access_token

STATUS_CACHE_SECONDS = 30.0
EXPIRY_SLACK = timedelta(hours=1)

STATUS_AND_ENTITLEMENT = text("""
    SELECT u.status, e.tier, e.status AS entitlement_status, e.expires_at
      FROM identity.app_user u LEFT JOIN billing.entitlement e ON e.user_id = u.id
     WHERE u.id = :u
    """)


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    family_id: uuid.UUID
    tier: str


_status_cache: dict[uuid.UUID, tuple[float, str, str]] = {}


def forget_cached_status(user_id: uuid.UUID) -> None:
    """Drop a user's cached status, after it changes (deletion, a purchase)."""
    _status_cache.pop(user_id, None)


def _tier(tier: str | None, expires_at: datetime | None) -> str:
    """Pro only until an hour past `expires_at`: the backstop for a missed expiry webhook
    (prd/01 §9.2, Q6). The nightly reconciliation is the real fix."""
    if tier != "pro":
        return "free"
    if expires_at is not None and expires_at <= datetime.now(UTC) - EXPIRY_SLACK:
        return "free"
    return "pro"


def database(request: Request) -> Database:
    db: Database = request.app.state.database
    return db


def bearer_token(authorization: str | None = Header(default=None)) -> str:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ApiError("UNAUTHORIZED")
    return token.strip()


def current_user(
    token: str = Depends(bearer_token), db: Database = Depends(database)
) -> CurrentUser:
    claims = verify_access_token(token)
    cached = _status_cache.get(claims.user_id)
    if cached and cached[0] > time.monotonic():
        _, status, tier = cached
    else:
        with db.transaction(claims.user_id) as conn:
            row = conn.execute(STATUS_AND_ENTITLEMENT, {"u": claims.user_id}).one_or_none()
        if row is None:
            raise ApiError("UNAUTHORIZED")
        status, tier = row.status, _tier(row.tier, row.expires_at)
        _status_cache[claims.user_id] = (time.monotonic() + STATUS_CACHE_SECONDS, status, tier)
    if status == "deletion_pending":
        raise ApiError("ACCOUNT_DELETION_PENDING")
    return CurrentUser(claims.user_id, claims.family_id, tier)


def user_conn(
    user: CurrentUser = Depends(current_user), db: Database = Depends(database)
) -> Iterator[Connection]:
    with db.transaction(user.id) as conn:
        yield conn


def client_ip(request: Request) -> str:
    # Behind Cloudflare and Render the client is the first X-Forwarded-For hop; locally,
    # the socket peer.
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
