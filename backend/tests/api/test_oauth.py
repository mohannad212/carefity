"""
Apple and Google sign-in (M2 S3): API-4. prd/02 §4.5-§4.6, prd/14 §4.

The providers are replaced by a mocked HTTP client that serves the public half of a locally
generated RSA key as their JWKS, so real signatures are verified with no network.
"""

import hashlib
import json
import time
import uuid
from datetime import date, timedelta

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.v1.app import create_v1_app
from app.config import settings
from app.core.uuid7 import new_id
from app.identity import oauth
from tests.api.conftest import app_client

NONCE = "raw-nonce-from-the-app-1234"
CONSENTS = {
    "terms": settings.legal_terms,
    "privacy": settings.legal_privacy,
    "health_data": settings.legal_health_data,
}


def _rsa():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(key, kid: str) -> dict:
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return {**public, "kid": kid, "alg": "RS256", "use": "sig"}


class FakeProviders:
    """JWKS for Apple and Google, plus Apple's token and revoke endpoints."""

    def __init__(self) -> None:
        self.key = _rsa()
        self.kid = "key-1"
        self.published = {"apple": [_jwk(self.key, self.kid)], "google": [_jwk(self.key, self.kid)]}
        self.jwks_calls = 0
        self.revoked: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == oauth.JWKS_URLS["apple"]:
            self.jwks_calls += 1
            return httpx.Response(200, json={"keys": self.published["apple"]})
        if url == oauth.JWKS_URLS["google"]:
            self.jwks_calls += 1
            return httpx.Response(200, json={"keys": self.published["google"]})
        if url == oauth.APPLE_TOKEN_URL:
            return httpx.Response(200, json={"refresh_token": "apple-refresh-abc"})
        if url == oauth.APPLE_REVOKE_URL:
            self.revoked.append(request.content.decode())
            return httpx.Response(200)
        return httpx.Response(404)

    def token(
        self,
        provider: str = "google",
        *,
        sub: str = "sub-1",
        email: str | None = "sam@example.com",
        verified: object = True,
        nonce: str = NONCE,
        aud: str | None = None,
        iss: str | None = None,
        expires_in: int = 600,
        key=None,
        kid: str | None = None,
    ) -> str:
        claims = {
            "sub": sub,
            "aud": aud or oauth.audiences(provider)[0],
            "iss": iss or oauth.ISSUERS[provider][0],
            "exp": int(time.time()) + expires_in,
            "iat": int(time.time()),
            "nonce": hashlib.sha256(nonce.encode()).hexdigest(),
        }
        if email is not None:
            claims["email"] = email
            claims["email_verified"] = verified
        return jwt.encode(
            claims, key or self.key, algorithm="RS256", headers={"kid": kid or self.kid}
        )


@pytest.fixture
def providers() -> FakeProviders:
    return FakeProviders()


@pytest.fixture
def oauth_client(api_database, providers) -> TestClient:
    from tests.api.conftest import wipe_users

    wipe_users(api_database)
    client = oauth.OAuthClient(httpx.Client(transport=httpx.MockTransport(providers.handler)))
    return app_client(create_v1_app(api_database, oauth=client))


def _body(id_token: str, **overrides) -> dict:
    body = {
        "id_token": id_token,
        "nonce": NONCE,
        "birth_date": "1994-05-06",
        "timezone": "Asia/Amman",
        "locale": "en-JO",
        "consents": dict(CONSENTS),
        "display_name": "Sam",
        "device": {"id": str(new_id()), "platform": "ios", "app_version": "1.0.0"},
    }
    body.update(overrides)
    return body


def _sign_in(client, provider: str, id_token: str, **overrides):
    ip = {"X-Forwarded-For": f"203.0.113.{uuid.uuid4().int % 250}-{uuid.uuid4().hex[:5]}"}
    return client.post(f"/v1/auth/oauth/{provider}", json=_body(id_token, **overrides), headers=ip)


def _code(response) -> str:
    return response.json()["error"]["code"]


def _one(db, sql: str, **params):
    with db.engine.connect() as conn:
        return conn.execute(text(sql), params).one_or_none()


# ---- valid tokens ----


def test_api4_a_new_google_user_is_created_then_signs_straight_in(
    oauth_client, providers, api_database
):
    created = _sign_in(oauth_client, "google", providers.token())
    assert created.status_code == 201
    user_id = created.json()["user_id"]
    row = _one(
        api_database,
        """SELECT u.email_verified_at IS NOT NULL, u.password_hash,
        a.provider, a.provider_subject FROM identity.app_user u
        JOIN identity.auth_identity a ON a.user_id = u.id WHERE u.id = :u""",
        u=user_id,
    )
    assert tuple(row) == (True, None, "google", "sub-1")
    assert _one(api_database, "SELECT count(*) FROM ops.job").count == 0  # already verified

    again = _sign_in(oauth_client, "google", providers.token(), birth_date=None, consents=None)
    assert (again.status_code, again.json()["user_id"]) == (200, user_id)


def test_api4_the_jwks_is_cached_and_refetched_only_for_an_unknown_key(oauth_client, providers):
    _sign_in(oauth_client, "google", providers.token(sub="a", email="a@example.com"))
    _sign_in(oauth_client, "google", providers.token(sub="b", email="b@example.com"))
    assert providers.jwks_calls == 1
    rotated = _rsa()
    providers.published["google"].append(_jwk(rotated, "key-2"))
    response = _sign_in(
        oauth_client,
        "google",
        providers.token(sub="c", email="c@example.com", key=rotated, kid="key-2"),
    )
    assert response.status_code == 201
    assert providers.jwks_calls == 2


def test_api4_a_new_account_still_needs_birth_date_consents_and_adulthood(
    oauth_client, providers, api_database
):
    missing = _sign_in(oauth_client, "google", providers.token(), birth_date=None, consents=None)
    assert _code(missing) == "VALIDATION_ERROR"
    fields = {f["field"] for f in missing.json()["error"]["details"]["fields"]}
    assert fields == {"birth_date", "consents.terms", "consents.privacy", "consents.health_data"}
    young = (date.today() - timedelta(days=17 * 365)).isoformat()
    assert (
        _code(_sign_in(oauth_client, "google", providers.token(), birth_date=young))
        == "AGE_RESTRICTED"
    )
    assert _one(api_database, "SELECT count(*) FROM identity.app_user").count == 0


# ---- invalid tokens ----


@pytest.mark.parametrize(
    "bad",
    [
        {"key": "other"},
        {"aud": "someone-else"},
        {"iss": "https://evil.example"},
        {"expires_in": -60},
        {"nonce": "a-different-nonce-entirely"},
        {"kid": "unknown-kid"},
    ],
    ids=["signature", "audience", "issuer", "expired", "nonce-mismatch", "unknown-kid"],
)
def test_api4_an_invalid_token_is_refused(oauth_client, providers, api_database, bad):
    if bad.get("key") == "other":
        bad = {"key": _rsa()}
    response = _sign_in(oauth_client, "google", providers.token(**bad))
    assert (response.status_code, _code(response)) == (401, "OAUTH_TOKEN_INVALID")
    assert _one(api_database, "SELECT count(*) FROM identity.app_user").count == 0


def test_api4_a_google_token_is_not_accepted_as_apple(oauth_client, providers):
    assert (
        _code(_sign_in(oauth_client, "apple", providers.token("google"))) == "OAUTH_TOKEN_INVALID"
    )


# ---- account linking (prd/02 §4.6) ----


def _password_account(client, email: str = "sam@example.com") -> str:
    from tests.api.test_auth import _register

    return _register(client, email).json()["user_id"]


def _verify(db, user_id: str) -> None:
    with db.engine.begin() as conn:
        conn.execute(
            text("UPDATE identity.app_user SET email_verified_at = now() WHERE id = :u"),
            {"u": user_id},
        )


@pytest.mark.parametrize(
    ("account_verified", "provider_verified", "outcome"),
    [
        (True, True, 200),
        (False, True, 409),
        (True, False, 409),
        (False, "false", 409),
    ],
)
def test_api4_linking_needs_both_emails_verified(
    oauth_client, providers, api_database, account_verified, provider_verified, outcome
):
    user_id = _password_account(oauth_client)
    if account_verified:
        _verify(api_database, user_id)
    response = _sign_in(oauth_client, "google", providers.token(verified=provider_verified))
    assert response.status_code == outcome
    links = _one(
        api_database, "SELECT count(*) FROM identity.auth_identity WHERE user_id = :u", u=user_id
    ).count
    if outcome == 200:
        assert response.json()["user_id"] == user_id and links == 1
    else:
        assert _code(response) == "ACCOUNT_LINK_REQUIRED" and links == 0


# ---- Apple ----


@pytest.fixture
def apple_configured(monkeypatch):
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    monkeypatch.setattr(settings, "apple_team_id", "TEAM123456")
    monkeypatch.setattr(settings, "apple_key_id", "KEY1234567")
    monkeypatch.setattr(settings, "apple_private_key", pem)


def test_api4_apple_stores_its_refresh_token_encrypted(
    oauth_client, providers, api_database, apple_configured
):
    response = _sign_in(
        oauth_client,
        "apple",
        providers.token("apple", verified="true"),
        authorization_code="code-from-apple",
    )
    assert response.status_code == 201
    stored = _one(api_database, "SELECT provider_refresh_token_enc FROM identity.auth_identity")[0]
    assert b"apple-refresh-abc" not in bytes(stored)
    assert oauth.decrypt_token(bytes(stored)) == "apple-refresh-abc"


def test_api4_an_account_being_deleted_cannot_sign_in(oauth_client, providers, api_database):
    _sign_in(oauth_client, "google", providers.token())
    with api_database.engine.begin() as conn:
        conn.execute(text("UPDATE identity.app_user SET status = 'deletion_pending'"))
    assert _code(_sign_in(oauth_client, "google", providers.token())) == "ACCOUNT_DELETION_PENDING"
