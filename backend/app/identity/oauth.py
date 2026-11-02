"""
app/identity/oauth.py
=====================

WHY THIS FILE EXISTS
--------------------
Sign in with Apple and Google (prd/02 §4.5-§4.6). The phone gets an ID token from the native
SDK; the server must prove it's genuine, meant for Carefity, fresh, and not replayed, before
trusting the `sub` it names.

HOW IT WORKS
------------
- **Verification:** the signature against the provider's published JWKS (cached for an hour,
  refetched once when a token names a key we don't have, because providers rotate), then
  `iss`, `aud` (our bundle or client ids), `exp`, and the **nonce**: the token must carry the
  SHA-256 of the raw nonce the app generated, which stops a token captured elsewhere being
  replayed here.
- **Apple's revocation rule:** at first sign-in the authorization code is exchanged for an
  Apple refresh token, stored only encrypted (AES-256-GCM, `APPLE_TOKEN_KEY`), and used once:
  by the account-deletion job, which must revoke it (prd/01 §11.1).
- The HTTP client is injected, so tests verify real signatures against locally generated keys
  with no network.
"""

from __future__ import annotations

import base64
import hashlib
import os
import time
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
import jwt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import settings
from app.core.problems import ApiError

Provider = Literal["apple", "google"]

ISSUERS: dict[str, tuple[str, ...]] = {
    "apple": ("https://appleid.apple.com",),
    "google": ("https://accounts.google.com", "accounts.google.com"),
}
JWKS_URLS = {
    "apple": "https://appleid.apple.com/auth/keys",
    "google": "https://www.googleapis.com/oauth2/v3/certs",
}
APPLE_TOKEN_URL = "https://appleid.apple.com/auth/token"
APPLE_REVOKE_URL = "https://appleid.apple.com/auth/revoke"
JWKS_TTL_SECONDS = 3600.0


@dataclass(frozen=True)
class Identity:
    provider: Provider
    subject: str
    email: str | None
    email_verified: bool


def audiences(provider: Provider) -> list[str]:
    raw = settings.oauth_apple_audiences if provider == "apple" else settings.oauth_google_audiences
    return [a.strip() for a in raw.split(",") if a.strip()]


def _claims_bool(value: Any) -> bool:
    # Apple sends "true"/"false" strings; Google sends booleans.
    return value is True or (isinstance(value, str) and value.lower() == "true")


@dataclass
class OAuthClient:
    http: httpx.Client
    _jwks: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)

    def _keys(self, provider: Provider, refresh: bool = False) -> dict[str, Any]:
        cached = self._jwks.get(provider)
        if cached and not refresh and cached[0] > time.monotonic():
            return cached[1]
        response = self.http.get(JWKS_URLS[provider], timeout=5.0)
        response.raise_for_status()
        keys = {k["kid"]: k for k in response.json()["keys"]}
        self._jwks[provider] = (time.monotonic() + JWKS_TTL_SECONDS, keys)
        return keys

    def verify(self, provider: Provider, id_token: str, raw_nonce: str) -> Identity:
        """The token's identity, or `401 OAUTH_TOKEN_INVALID`."""
        try:
            kid = jwt.get_unverified_header(id_token).get("kid")
            keys = self._keys(provider)
            if kid not in keys:
                keys = self._keys(provider, refresh=True)
            if kid not in keys:
                raise ApiError("OAUTH_TOKEN_INVALID")
            key = jwt.PyJWK(keys[kid]).key
            claims = jwt.decode(
                id_token,
                key,
                algorithms=["RS256"],
                audience=audiences(provider),
                options={"require": ["sub", "exp"]},
            )
        except ApiError:
            raise
        except (jwt.InvalidTokenError, httpx.HTTPError, KeyError, ValueError):
            raise ApiError("OAUTH_TOKEN_INVALID") from None
        if claims.get("iss") not in ISSUERS[provider]:
            raise ApiError("OAUTH_TOKEN_INVALID")
        expected_nonce = hashlib.sha256(raw_nonce.encode()).hexdigest()
        if claims.get("nonce") != expected_nonce:
            raise ApiError("OAUTH_TOKEN_INVALID", message="Sign-in could not be verified.")
        return Identity(
            provider,
            str(claims["sub"]),
            claims.get("email"),
            _claims_bool(claims.get("email_verified")),
        )

    # ---- Apple only ----

    def _apple_client_secret(self) -> str:
        now = int(time.time())
        claims = {
            "iss": settings.apple_team_id,
            "iat": now,
            "exp": now + 300,
            "aud": "https://appleid.apple.com",
            "sub": audiences("apple")[0],
        }
        return jwt.encode(
            claims,
            settings.apple_private_key,
            algorithm="ES256",
            headers={"kid": settings.apple_key_id},
        )

    def apple_refresh_token(self, authorization_code: str) -> str | None:
        """Exchange the first sign-in's code for the refresh token deletion must revoke."""
        if not (settings.apple_team_id and settings.apple_key_id and settings.apple_private_key):
            return None  # HANDOFF: not configured yet; deletion then has nothing to revoke.
        response = self.http.post(
            APPLE_TOKEN_URL,
            data={
                "client_id": audiences("apple")[0],
                "client_secret": self._apple_client_secret(),
                "code": authorization_code,
                "grant_type": "authorization_code",
            },
            timeout=5.0,
        )
        if response.status_code != 200:
            raise ApiError("OAUTH_TOKEN_INVALID", message="Sign-in could not be completed.")
        token = response.json().get("refresh_token")
        return str(token) if token else None

    def apple_revoke(self, refresh_token: str) -> bool:
        response = self.http.post(
            APPLE_REVOKE_URL,
            data={
                "client_id": audiences("apple")[0],
                "client_secret": self._apple_client_secret(),
                "token": refresh_token,
                "token_type_hint": "refresh_token",
            },
            timeout=5.0,
        )
        return response.status_code == 200


# ---- Apple refresh tokens at rest ----


def _aes() -> AESGCM:
    key = base64.b64decode(settings.apple_token_key)
    if len(key) != 32:
        raise ValueError("APPLE_TOKEN_KEY must be base64 of exactly 32 bytes")
    return AESGCM(key)


def encrypt_token(token: str) -> bytes:
    nonce = os.urandom(12)
    return nonce + _aes().encrypt(nonce, token.encode(), b"apple-refresh-token")


def decrypt_token(blob: bytes) -> str:
    return _aes().decrypt(blob[:12], blob[12:], b"apple-refresh-token").decode()
