"""
app/identity/tokens.py
======================

WHY THIS FILE EXISTS
--------------------
A session is a short-lived access token plus a long-lived, rotating refresh token (prd/02 §4.1,
fixes F2). This module makes and checks both, and the one-time tokens behind emailed links and
re-authentication.

HOW IT WORKS
------------
- **Access token:** a 15-minute JWT signed with HS256 via PyJWT (replacing python-jose, F22).
  The header carries `kid`, so keys rotate without signing anyone out: `JWT_KEYS` holds
  `{kid: secret}`, new tokens use `JWT_SIGNING_KID`, and every listed key verifies. Claims are
  only `sub` (user id), `sid` (refresh family), `iat`, `exp` and `ver`. No email, no health
  data.
- **Refresh and one-time tokens:** 32 random bytes, base64url. Opaque, and only their SHA-256
  is stored (prd/01 §3.5, §3.6).
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import jwt

from app.config import settings
from app.core.problems import ApiError

ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(days=30)
FAMILY_MAX_AGE = timedelta(days=180)
REAUTH_TTL = timedelta(minutes=10)
VERIFY_EMAIL_TTL = timedelta(hours=24)
RESET_PASSWORD_TTL = timedelta(minutes=30)
TOKEN_VERSION = 1
ALGORITHM = "HS256"


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    family_id: uuid.UUID
    expires_at: datetime


@lru_cache(maxsize=4)
def _keys(raw: str) -> dict[str, str]:
    keys = json.loads(raw)
    if not isinstance(keys, dict) or not keys:
        raise ValueError("JWT_KEYS must be a non-empty JSON object of {kid: secret}")
    return {str(k): str(v) for k, v in keys.items()}


def issue_access_token(
    user_id: uuid.UUID, family_id: uuid.UUID, now: datetime | None = None
) -> tuple[str, datetime]:
    now = now or datetime.now(UTC)
    expires = now + ACCESS_TTL
    kid = settings.jwt_signing_kid
    secret = _keys(settings.jwt_keys)[kid]
    claims = {
        "sub": str(user_id),
        "sid": str(family_id),
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
        "ver": TOKEN_VERSION,
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM, headers={"kid": kid}), expires


def verify_access_token(token: str) -> AccessClaims:
    """The token's claims, or `401 TOKEN_EXPIRED` / `401 UNAUTHORIZED`."""
    try:
        kid = jwt.get_unverified_header(token).get("kid")
        secret = _keys(settings.jwt_keys).get(str(kid))
        if secret is None:
            raise ApiError("UNAUTHORIZED")
        claims = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            options={"require": ["sub", "sid", "exp", "iat", "ver"]},
        )
        if claims["ver"] != TOKEN_VERSION:
            raise ApiError("UNAUTHORIZED")
        return AccessClaims(
            uuid.UUID(claims["sub"]),
            uuid.UUID(claims["sid"]),
            datetime.fromtimestamp(claims["exp"], UTC),
        )
    except jwt.ExpiredSignatureError:
        raise ApiError("TOKEN_EXPIRED") from None
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise ApiError("UNAUTHORIZED") from None


def new_opaque_token() -> tuple[str, bytes]:
    """A fresh random token and the SHA-256 the database stores instead of it."""
    raw = secrets.token_bytes(32)
    token = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    return token, hash_token(token)


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
