"""
app/media.py
============

WHY THIS FILE EXISTS
--------------------
Body photos are private objects, and every URL the app gets for one is **signed and expires
after 5 minutes**, served with `Cache-Control: private, max-age=300` (prd/02 §5.12, prd/12
§3). An `<Image>` on the phone can't send the bearer token, so the URL itself is the
permission, and a leaked one stops working within minutes.

HOW IT WORKS
------------
- **R2 (staging, production):** a presigned GET from the storage client, with the cache
  header set on the response.
- **Local storage (development, tests):** `GET /v1/media/{token}`, where the token is the
  object key and its expiry, signed with HMAC-SHA256 under a key derived from `SECRET_KEY`
  (`"media-url:"` + secret, so it can't be confused with any other signature). A bad, expired
  or tampered token is a plain 404: it says nothing about whether the object exists.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from app.config import settings

CACHE_CONTROL = "private, max-age=300"


def _key() -> bytes:
    return hashlib.sha256(b"media-url:" + settings.secret_key.encode()).digest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(key: str, ttl_s: int | None = None, now: float | None = None) -> str:
    expires = int((now if now is not None else time.time()) + (ttl_s or settings.media_url_ttl_s))
    body = _b64(json.dumps({"k": key, "e": expires}, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_key(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def read_token(token: str, now: float | None = None) -> str | None:
    """The object key, or None when the token is malformed, tampered with or expired."""
    body, _, sig = token.partition(".")
    if not body or not sig:
        return None
    expected = _b64(hmac.new(_key(), body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        claims: dict[str, Any] = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(claims.get("k"), str) or not isinstance(claims.get("e"), int):
        return None
    if claims["e"] < (now if now is not None else time.time()):
        return None
    return str(claims["k"])


def signed_url(storage: Any, key: str, base_url: str) -> str:
    """A URL for `key` valid for `MEDIA_URL_TTL_S` seconds."""
    presign = getattr(storage, "presign", None)
    if presign is not None:  # pragma: no cover - needs R2 credentials (O6)
        url: str = presign(key, settings.media_url_ttl_s, CACHE_CONTROL)
        return url
    return f"{base_url.rstrip('/')}/v1/media/{make_token(key)}"
