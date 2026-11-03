"""
Email and password authentication (M2 S2): API-2 (the session lifecycle), API-3 (the lockout
and equal timing) and API-14 (rate limits shared across instances). prd/02 §4, §8; prd/14 §4.
"""

import time
import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import jwt
import pytest
from sqlalchemy import text

from app.api.v1.app import create_v1_app
from app.config import settings
from app.core.uuid7 import new_id
from app.identity import service, tokens
from app.identity.tokens import issue_access_token
from tests.api.conftest import app_client

PASSWORD = "correct horse battery staple"
CONSENTS = {
    "terms": settings.legal_terms,
    "privacy": settings.legal_privacy,
    "health_data": settings.legal_health_data,
}


def _device() -> dict:
    return {"id": str(new_id()), "platform": "ios", "app_version": "1.0.0"}


def _register_body(email: str, **overrides) -> dict:
    body = {
        "email": email,
        "password": PASSWORD,
        "display_name": "Sam",
        "birth_date": "1996-04-02",
        "timezone": "America/Chicago",
        "locale": "en-US",
        "consents": dict(CONSENTS),
        "device": _device(),
    }
    body.update(overrides)
    return body


def _ip() -> dict:
    """A fresh client IP, so tests don't share rate-limit buckets."""
    return {"X-Forwarded-For": f"198.51.100.{uuid.uuid4().int % 250 + 1}-{uuid.uuid4().hex[:6]}"}


def _register(client, email: str = "sam@example.com", **overrides):
    return client.post("/v1/auth/register", json=_register_body(email, **overrides), headers=_ip())


def _login(client, email: str, password: str = PASSWORD, headers: dict | None = None):
    return client.post(
        "/v1/auth/login",
        json={"email": email, "password": password, "device": _device()},
        headers=headers or _ip(),
    )


def _auth(access_token: str) -> dict:
    return {"Authorization": f"Bearer {access_token}"}


def _count(db, sql: str, **params) -> int:
    with db.engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def _code(response) -> str:
    return response.json()["error"]["code"]


# ---- API-2: register ----


def test_api2_register_creates_everything_in_one_go(client, api_database):
    response = _register(client)
    assert response.status_code == 201
    user_id = uuid.UUID(response.json()["user_id"])
    counts = {
        table: _count(api_database, f"SELECT count(*) FROM {table} WHERE user_id = :u", u=user_id)
        for table in (
            "identity.device",
            "identity.consent_event",
            "billing.entitlement",
            "ops.notification_preference",
            "identity.refresh_token",
        )
    }
    assert counts == {
        "identity.device": 1,
        "identity.consent_event": 3,
        "billing.entitlement": 1,
        "ops.notification_preference": 1,
        "identity.refresh_token": 1,
    }
    with api_database.engine.connect() as conn:
        units, tier, status = conn.execute(
            text("""
            SELECT u.unit_system, e.tier, e.status FROM identity.app_user u
              JOIN billing.entitlement e ON e.user_id = u.id WHERE u.id = :u"""),
            {"u": user_id},
        ).one()
        job = conn.execute(text("SELECT kind, payload FROM ops.job")).one()
    assert (units, tier, status) == ("imperial", "free", "none")
    assert job.kind == "send_verify_email" and job.payload == {"user_id": str(user_id)}


def test_api2_metric_outside_the_us(client, api_database):
    user_id = _register(client, locale="en-GB").json()["user_id"]
    assert (
        _count(
            api_database,
            "SELECT count(*) FROM identity.app_user " "WHERE id = :u AND unit_system = 'metric'",
            u=user_id,
        )
        == 1
    )


@pytest.mark.parametrize("days_from_18th_birthday", [1])
def test_api2_under_18_in_their_own_time_zone_stores_nothing(
    client, api_database, days_from_18th_birthday
):
    tokyo_today = datetime.now(ZoneInfo("Asia/Tokyo")).date()
    birthday = date(tokyo_today.year - 18, tokyo_today.month, tokyo_today.day)
    birthday += timedelta(days=days_from_18th_birthday)
    response = _register(
        client, "young@example.com", birth_date=birthday.isoformat(), timezone="Asia/Tokyo"
    )
    assert (response.status_code, _code(response)) == (403, "AGE_RESTRICTED")
    assert _count(api_database, "SELECT count(*) FROM identity.app_user") == 0
    assert _count(api_database, "SELECT count(*) FROM ops.job") == 0


def test_api2_turning_18_today_in_their_time_zone_is_allowed(client):
    tokyo_today = datetime.now(ZoneInfo("Asia/Tokyo")).date()
    birthday = date(tokyo_today.year - 18, tokyo_today.month, tokyo_today.day)
    assert (
        _register(client, birth_date=birthday.isoformat(), timezone="Asia/Tokyo").status_code == 201
    )


@pytest.mark.parametrize(
    ("overrides", "status", "code"),
    [
        ({"password": "short"}, 422, "WEAK_PASSWORD"),
        ({"password": "password1234"}, 422, "WEAK_PASSWORD"),
        (
            {"consents": {"terms": settings.legal_terms, "privacy": settings.legal_privacy}},
            422,
            "VALIDATION_ERROR",
        ),
        ({"consents": {**CONSENTS, "terms": "terms-2020-01"}}, 422, "VALIDATION_ERROR"),
        ({"timezone": "Mars/Olympus"}, 422, "VALIDATION_ERROR"),
        ({"tier": "pro"}, 422, "VALIDATION_ERROR"),
        ({"email": "not-an-email"}, 422, "VALIDATION_ERROR"),
    ],
)
def test_api2_register_refuses_bad_input(client, api_database, overrides, status, code):
    response = _register(client, **overrides)
    assert (response.status_code, _code(response)) == (status, code)
    assert _count(api_database, "SELECT count(*) FROM identity.app_user") == 0


def test_api2_an_email_registers_once_ignoring_case(client):
    assert _register(client, "Sam@Example.com").status_code == 201
    response = _register(client, "sam@example.COM")
    assert (response.status_code, _code(response)) == (409, "EMAIL_TAKEN")


# ---- API-2: login, refresh, logout ----


def test_api2_login_and_wrong_password(client):
    _register(client)
    assert _login(client, "SAM@example.com").status_code == 200
    response = _login(client, "sam@example.com", "wrong password here")
    assert (response.status_code, _code(response)) == (401, "INVALID_CREDENTIALS")


def test_api2_refresh_rotates_and_a_reused_token_revokes_the_family(client):
    first = _register(client).json()
    second = client.post("/v1/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert second.status_code == 200
    assert second.json()["refresh_token"] != first["refresh_token"]

    reused = client.post("/v1/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert (reused.status_code, _code(reused)) == (401, "REFRESH_TOKEN_REUSED")
    # The legitimate newer token died with its family.
    after = client.post("/v1/auth/refresh", json={"refresh_token": second.json()["refresh_token"]})
    assert (after.status_code, _code(after)) == (401, "REFRESH_TOKEN_INVALID")


def test_api2_a_family_ends_180_days_after_its_login(client, api_database):
    session = _register(client).json()
    with api_database.engine.begin() as conn:
        conn.execute(
            text("UPDATE identity.refresh_token SET issued_at = now() - interval '181 days'")
        )
    response = client.post("/v1/auth/refresh", json={"refresh_token": session["refresh_token"]})
    assert (response.status_code, _code(response)) == (401, "REFRESH_TOKEN_INVALID")


def test_api2_logout_ends_only_this_session(client):
    phone = _register(client).json()
    tablet = _login(client, "sam@example.com").json()
    assert client.post("/v1/auth/logout", headers=_auth(phone["access_token"])).status_code == 204
    assert (
        client.post("/v1/auth/refresh", json={"refresh_token": phone["refresh_token"]}).status_code
        == 401
    )
    assert (
        client.post("/v1/auth/refresh", json={"refresh_token": tablet["refresh_token"]}).status_code
        == 200
    )


def test_api2_logout_all_needs_a_fresh_single_use_reauth(client):
    phone = _register(client).json()
    tablet = _login(client, "sam@example.com").json()
    headers = _auth(phone["access_token"])
    response = client.post("/v1/auth/logout-all", headers=headers)
    assert (response.status_code, _code(response)) == (403, "REAUTH_REQUIRED")

    reauth = client.post("/v1/auth/reauth", json={"password": PASSWORD}, headers=headers).json()
    with_reauth = {**headers, "X-Reauth-Token": reauth["reauth_token"]}
    assert client.post("/v1/auth/logout-all", headers=with_reauth).status_code == 204
    for session in (phone, tablet):
        assert (
            client.post(
                "/v1/auth/refresh", json={"refresh_token": session["refresh_token"]}
            ).status_code
            == 401
        )
    again = client.post("/v1/auth/logout-all", headers=with_reauth)
    assert _code(again) == "REAUTH_REQUIRED"  # single use
    wrong = client.post("/v1/auth/reauth", json={"password": "nope nope nope"}, headers=headers)
    assert _code(wrong) == "INVALID_CREDENTIALS"


# ---- API-2: access tokens ----


def test_api2_expired_tampered_and_unknown_key_tokens(client, monkeypatch):
    session = _register(client).json()
    user_id = uuid.UUID(session["user_id"])
    expired, _ = issue_access_token(user_id, new_id(), now=datetime.now(UTC) - timedelta(hours=1))
    assert _code(client.post("/v1/auth/logout", headers=_auth(expired))) == "TOKEN_EXPIRED"
    tampered = session["access_token"][:-3] + "abc"
    assert _code(client.post("/v1/auth/logout", headers=_auth(tampered))) == "UNAUTHORIZED"
    forged = jwt.encode(
        {"sub": str(user_id), "sid": str(new_id()), "iat": 0, "exp": 9999999999, "ver": 1},
        "guessed-secret",
        algorithm="HS256",
        headers={"kid": "evil"},
    )
    assert _code(client.post("/v1/auth/logout", headers=_auth(forged))) == "UNAUTHORIZED"
    assert _code(client.post("/v1/auth/logout")) == "UNAUTHORIZED"


def test_api2_rotating_the_signing_key_keeps_existing_sessions(client, monkeypatch):
    old = _register(client).json()
    monkeypatch.setattr(
        settings,
        "jwt_keys",
        '{"dev-1": "dev-only-signing-key-change-me-32-bytes!!", '
        '"k-2026-11": "a-brand-new-key-for-november-2026!!!"}',
    )
    monkeypatch.setattr(settings, "jwt_signing_kid", "k-2026-11")
    new = _login(client, "sam@example.com").json()
    assert jwt.get_unverified_header(new["access_token"])["kid"] == "k-2026-11"
    assert client.post("/v1/auth/logout", headers=_auth(old["access_token"])).status_code == 204


# ---- API-2: password reset and email verification ----


def _one_time_token(db, user_id: uuid.UUID, purpose: str, ttl: timedelta) -> str:
    with db.transaction(role="app_worker") as conn:
        return service.issue_one_time_token(conn, user_id, purpose, ttl)


def test_api2_forgot_password_always_answers_202(client, api_database):
    _register(client)
    for email in ("sam@example.com", "nobody@example.com"):
        assert client.post("/v1/auth/password/forgot", json={"email": email}).status_code == 202
    assert (
        _count(api_database, "SELECT count(*) FROM ops.job WHERE kind = 'send_password_reset'") == 1
    )


def test_api2_a_reset_changes_the_password_unlocks_and_signs_out_everywhere(client, api_database):
    session = _register(client).json()
    user_id = uuid.UUID(session["user_id"])
    for _ in range(5):
        _login(client, "sam@example.com", "wrong password here")
    token = _one_time_token(api_database, user_id, "reset_password", tokens.RESET_PASSWORD_TTL)

    new_password = "a completely new passphrase"
    assert (
        client.post(
            "/v1/auth/password/reset", json={"token": token, "new_password": new_password}
        ).status_code
        == 204
    )
    with api_database.engine.connect() as conn:
        failures, locked = conn.execute(
            text("""SELECT failed_login_count, locked_until
            FROM identity.app_user WHERE id = :u"""),
            {"u": user_id},
        ).one()
    assert (failures, locked) == (0, None)
    assert (
        client.post(
            "/v1/auth/refresh", json={"refresh_token": session["refresh_token"]}
        ).status_code
        == 401
    )
    assert _login(client, "sam@example.com").status_code == 401
    assert _login(client, "sam@example.com", new_password).status_code == 200
    reused = client.post(
        "/v1/auth/password/reset", json={"token": token, "new_password": "yet another passphrase"}
    )
    assert _code(reused) == "VALIDATION_ERROR"


def test_api2_email_verification_works_once(client, api_database):
    user_id = uuid.UUID(_register(client).json()["user_id"])
    token = _one_time_token(api_database, user_id, "verify_email", tokens.VERIFY_EMAIL_TTL)
    assert client.post("/v1/auth/email/verify", json={"token": token}).status_code == 204
    assert (
        _count(
            api_database,
            "SELECT count(*) FROM identity.app_user " "WHERE email_verified_at IS NOT NULL",
        )
        == 1
    )
    assert client.post("/v1/auth/email/verify", json={"token": token}).status_code == 422


def test_api2_an_account_being_deleted_answers_410(client, api_database):
    session = _register(client).json()
    with api_database.engine.begin() as conn:
        conn.execute(text("UPDATE identity.app_user SET status = 'deletion_pending'"))
    from app.api.v1.deps import forget_cached_status

    forget_cached_status(uuid.UUID(session["user_id"]))
    response = client.post("/v1/auth/email/resend", headers=_auth(session["access_token"]))
    assert (response.status_code, _code(response)) == (410, "ACCOUNT_DELETION_PENDING")
    assert _code(_login(client, "sam@example.com")) == "ACCOUNT_DELETION_PENDING"


# ---- API-3: the lockout and equal timing ----


def test_api3_five_failures_lock_and_both_real_and_missing_emails_get_429(client):
    _register(client)
    for email in ("sam@example.com", "ghost@example.com"):
        ip = _ip()
        codes = [_code(_login(client, email, "wrong password here", headers=ip)) for _ in range(6)]
        assert codes == ["INVALID_CREDENTIALS"] * 5 + ["TOO_MANY_ATTEMPTS"]
    locked = _login(client, "sam@example.com")  # even the right password, while locked
    assert (locked.status_code, _code(locked)) == (429, "TOO_MANY_ATTEMPTS")
    assert int(locked.headers["retry-after"]) >= 1


def test_api3_the_lock_doubles_up_to_an_hour_and_then_expires(client, api_database):
    assert [service._lock_for(n) for n in (4, 5, 6, 7, 11, 30)] == [
        None,
        timedelta(minutes=1),
        timedelta(minutes=2),
        timedelta(minutes=4),
        timedelta(minutes=60),
        timedelta(minutes=60),
    ]
    _register(client)
    with api_database.engine.begin() as conn:
        conn.execute(text("""UPDATE identity.app_user SET failed_login_count = 7,
                             locked_until = now() - interval '1 second'"""))
    assert _login(client, "sam@example.com").status_code == 200


def test_api3_a_missing_email_costs_the_same_time_as_a_wrong_password(client):
    _register(client)

    def timed(email: str) -> float:
        start = time.perf_counter()
        response = _login(client, email, "wrong password here")
        assert response.status_code == 401
        return time.perf_counter() - start

    real, missing = [], []
    for i in range(4):  # under each bucket's limit
        real.append(timed("sam@example.com") if i % 2 == 0 else timed("sam@example.com"))
        missing.append(timed(f"ghost{i}@example.com"))
    # The fastest of each: noise on a shared CI runner only ever adds time, so the minimum is
    # the closest to the real cost (the median of four flaked at 0.799 on CI).
    ratio = min(missing) / min(real)
    assert 0.8 <= ratio <= 1.2, (real, missing)


# ---- API-14: limits shared across instances ----


def test_api14_the_login_ip_limit_holds_across_two_instances(api_database):
    first = app_client(create_v1_app(api_database))
    second = app_client(create_v1_app(api_database))
    ip = _ip()
    codes = [
        _code(
            (first if i % 2 else second).post(
                "/v1/auth/login",
                json={
                    "email": f"user{i}@example.com",
                    "password": "wrong password here",
                    "device": _device(),
                },
                headers=ip,
            )
        )
        for i in range(21)
    ]
    assert codes == ["INVALID_CREDENTIALS"] * 20 + ["TOO_MANY_ATTEMPTS"]


def test_api14_signup_is_limited_per_ip(client):
    ip = _ip()
    statuses = [
        client.post(
            "/v1/auth/register", json=_register_body(f"s{i}@example.com"), headers=ip
        ).status_code
        for i in range(6)
    ]
    assert statuses == [201] * 5 + [429]


def test_api14_reset_emails_are_limited_silently(client, api_database):
    _register(client)
    for _ in range(5):
        assert (
            client.post("/v1/auth/password/forgot", json={"email": "sam@example.com"}).status_code
            == 202
        )
    hits = _count(api_database, "SELECT max(hits) FROM ops.rate_limit WHERE bucket LIKE 'reset:%'")
    assert hits == 5
