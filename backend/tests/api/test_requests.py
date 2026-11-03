"""
How every /v1 request is handled (M2 S5): API-5 (idempotency), API-6 (phone-created ids), the
per-user rate limit, PR-3 (no bodies in the logs) and the committed OpenAPI contract.
prd/02 §7, §8, §10, §12; prd/14 §4, §9.
"""

import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api.v1.idempotency import fingerprint
from app.api.v1.params import ClientId
from app.config import settings
from app.core.logging import configure_logging
from app.core.uuid7 import new_id
from tests.api.conftest import app_client
from tests.api.test_auth import PASSWORD, _register


def _signed_in(client, email: str = "sam@example.com") -> tuple[dict, uuid.UUID]:
    session = _register(client, email).json()
    return {"Authorization": f"Bearer {session['access_token']}"}, uuid.UUID(session["user_id"])


def _code(response) -> str:
    return response.json()["error"]["code"]


def _row_version(db, user_id) -> int:
    with db.engine.connect() as conn:
        return conn.execute(
            text("SELECT row_version FROM identity.app_user WHERE id = :u"), {"u": user_id}
        ).scalar()


# ---- API-5: idempotency ----


def test_api5_a_replay_returns_the_original_response_without_running_again(client, api_database):
    headers, user_id = _signed_in(client)
    key = {"Idempotency-Key": str(uuid.uuid4())}
    body = {"row_version": 1, "display_name": "Once"}
    first = client.patch("/v1/me", headers={**headers, **key}, json=body)
    replay = client.patch("/v1/me", headers={**headers, **key}, json=body)
    assert first.status_code == replay.status_code == 200
    assert replay.json() == first.json()
    assert replay.headers["idempotent-replay"] == "true"
    assert _row_version(api_database, user_id) == 2  # applied once


def test_api5_a_stored_4xx_is_replayed_too(client):
    headers, _ = _signed_in(client)
    key = {"Idempotency-Key": str(uuid.uuid4())}
    stale = {"row_version": 9, "display_name": "Stale"}
    first = client.patch("/v1/me", headers={**headers, **key}, json=stale)
    replay = client.patch("/v1/me", headers={**headers, **key}, json=stale)
    assert (first.status_code, replay.status_code) == (409, 409)
    assert replay.json()["error"]["code"] == "VERSION_CONFLICT"


def test_api5_the_same_key_with_a_different_request_is_refused(client):
    headers, _ = _signed_in(client)
    key = {"Idempotency-Key": str(uuid.uuid4())}
    client.patch("/v1/me", headers={**headers, **key}, json={"row_version": 1, "display_name": "A"})
    other = client.patch(
        "/v1/me", headers={**headers, **key}, json={"row_version": 1, "display_name": "B"}
    )
    assert (other.status_code, _code(other)) == (422, "IDEMPOTENCY_KEY_REUSED")


def test_api5_key_order_in_the_body_doesnt_change_the_fingerprint():
    assert fingerprint("PATCH", "/v1/me", b'{"a": 1, "b": 2}') == fingerprint(
        "PATCH", "/v1/me", b'{"b":2,"a":1}'
    )


def _in_progress(db, user_id, key, body: bytes, minutes_ago: int) -> None:
    with db.engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO ops.idempotency_key (user_id, key, request_fingerprint,
            status, created_at) VALUES (:u, :k, :fp, 'in_progress',
                                         now() - make_interval(mins => :m))"""),
            {"u": user_id, "k": key, "fp": fingerprint("PATCH", "/v1/me", body), "m": minutes_ago},
        )


def test_api5_while_the_first_attempt_runs_a_retry_waits(client, api_database):
    headers, user_id = _signed_in(client)
    key = uuid.uuid4()
    body = {"row_version": 1, "display_name": "Wait"}
    _in_progress(api_database, user_id, key, json.dumps(body).encode(), minutes_ago=0)
    response = client.patch("/v1/me", headers={**headers, "Idempotency-Key": str(key)}, json=body)
    assert (response.status_code, _code(response)) == (409, "IDEMPOTENCY_IN_PROGRESS")
    assert response.headers["retry-after"] == "2"


def test_api5_an_abandoned_attempt_is_taken_over(client, api_database):
    headers, user_id = _signed_in(client)
    key = uuid.uuid4()
    body = {"row_version": 1, "display_name": "Recovered"}
    _in_progress(api_database, user_id, key, json.dumps(body).encode(), minutes_ago=6)
    response = client.patch("/v1/me", headers={**headers, "Idempotency-Key": str(key)}, json=body)
    assert response.status_code == 200
    assert response.json()["user"]["display_name"] == "Recovered"


def test_api5_a_5xx_forgets_the_key_so_the_retry_runs_again(app, api_database):
    calls = []

    @app.post("/v1/_probe/flaky")
    def flaky() -> dict[str, int]:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database fell over")
        return {"attempt": len(calls)}

    client = app_client(app)
    headers, _ = _signed_in(client)
    key = {"Idempotency-Key": str(uuid.uuid4())}
    assert client.post("/v1/_probe/flaky", headers={**headers, **key}).status_code == 500
    second = client.post("/v1/_probe/flaky", headers={**headers, **key})
    assert (second.status_code, second.json()) == (200, {"attempt": 2})


def test_api5_mutations_need_a_key_but_reads_and_auth_dont(app):
    from fastapi.testclient import TestClient

    raw = TestClient(app, raise_server_exceptions=False)  # no automatic keys
    session = raw.post(
        "/v1/auth/register",
        json={
            "email": "k@example.com",
            "password": PASSWORD,
            "display_name": "K",
            "birth_date": "1990-01-01",
            "timezone": "UTC",
            "locale": "en-GB",
            "consents": {
                "terms": settings.legal_terms,
                "privacy": settings.legal_privacy,
                "health_data": settings.legal_health_data,
            },
            "device": {"id": str(new_id()), "platform": "ios", "app_version": "1.0.0"},
        },
    )
    assert session.status_code == 201  # /v1/auth/* is exempt
    headers = {"Authorization": f"Bearer {session.json()['access_token']}"}
    assert raw.get("/v1/me", headers=headers).status_code == 200
    missing = raw.patch("/v1/me", headers=headers, json={"row_version": 1})
    assert (missing.status_code, _code(missing)) == (400, "IDEMPOTENCY_KEY_REQUIRED")


def test_api5_delete_me_is_replayed_not_run_twice(client, api_database):
    headers, user_id = _signed_in(client)
    reauth = client.post("/v1/auth/reauth", json={"password": PASSWORD}, headers=headers).json()
    deleting = {
        **headers,
        "X-Reauth-Token": reauth["reauth_token"],
        "Idempotency-Key": str(uuid.uuid4()),
    }
    first = client.delete("/v1/me", headers=deleting)
    replay = client.delete("/v1/me", headers=deleting)
    assert (first.status_code, replay.status_code) == (202, 202)
    assert replay.json() == first.json()


# ---- API-6: phone-created ids ----


@pytest.fixture
def id_client(app: FastAPI):
    @app.put("/v1/_probe/items/{id}")
    def put_item(id: ClientId) -> dict[str, str]:  # noqa: A002
        return {"id": str(id)}

    client = app_client(app)
    headers, _ = _signed_in(client)
    return client, headers


def _v7_at(when: datetime) -> uuid.UUID:
    millis = int(when.timestamp() * 1000)
    return uuid.UUID(
        int=(millis << 80) | (0x7 << 76) | (0b10 << 62) | (uuid.uuid4().int & ((1 << 62) - 1))
    )


@pytest.mark.parametrize(
    "make",
    [
        lambda: uuid.uuid4(),
        lambda: _v7_at(datetime.now(UTC) - timedelta(days=31)),
        lambda: _v7_at(datetime.now(UTC) + timedelta(minutes=6)),
    ],
    ids=["not-v7", "older-than-30-days", "more-than-5-minutes-ahead"],
)
def test_api6_a_bad_phone_created_id_is_refused(id_client, make):
    client, headers = id_client
    response = client.put(f"/v1/_probe/items/{make()}", headers=headers)
    assert (response.status_code, _code(response)) == (422, "INVALID_CLIENT_ID")


def test_api6_a_fresh_v7_id_is_accepted(id_client):
    client, headers = id_client
    item = new_id()
    assert client.put(f"/v1/_probe/items/{item}", headers=headers).json() == {"id": str(item)}


# ---- the per-user rate limit (prd/02 §8) ----


def test_the_general_limit_is_per_user_and_says_when_to_retry(api_database, monkeypatch):
    from app.api.v1.app import create_v1_app
    from tests.api.conftest import wipe_users

    wipe_users(api_database)
    monkeypatch.setattr(settings, "user_rate_burst", 3)
    monkeypatch.setattr(settings, "user_rate_per_minute", 1)
    client = app_client(create_v1_app(api_database))
    alice, _ = _signed_in(client, "alice@example.com")
    bob, _ = _signed_in(client, "bob@example.com")
    statuses = [client.get("/v1/me", headers=alice).status_code for _ in range(4)]
    assert statuses == [200, 200, 200, 429]
    limited = client.get("/v1/me", headers=alice)
    assert _code(limited) == "RATE_LIMITED"
    assert int(limited.headers["retry-after"]) >= 1
    assert limited.headers["ratelimit-remaining"] == "0"
    assert client.get("/v1/me", headers=bob).status_code == 200  # someone else's bucket


# ---- PR-3: no bodies in the logs ----


def test_pr3_logs_carry_the_request_line_but_never_a_body(client):
    buffer = io.StringIO()
    configure_logging(json_logs=True, stream=buffer)
    try:
        headers, user_id = _signed_in(client, "secret.person@example.com")
        client.post(
            "/v1/auth/login",
            json={
                "email": "secret.person@example.com",
                "password": PASSWORD,
                "device": {"id": str(new_id()), "platform": "ios", "app_version": "1.0.0"},
            },
        )
        client.patch(
            "/v1/me", headers=headers, json={"row_version": 1, "display_name": "Private Name"}
        )
        client.post(
            "/v1/auth/login",
            json={
                "email": "x@example.com",
                "password": "wrong-pass-9",
                "device": {"id": str(new_id()), "platform": "ios", "app_version": "1.0.0"},
            },
        )
    finally:
        configure_logging(json_logs=False)
    output = buffer.getvalue()
    for secret in (PASSWORD, "secret.person@example.com", "Private Name", "wrong-pass-9"):
        assert secret not in output
    lines = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    access = [line for line in lines if line.get("event") == "request"]
    login = next(line for line in access if line["route"] == "/v1/auth/login")
    assert {"method", "route", "status", "latency_ms", "request_id"} <= set(login)
    patch = next(line for line in access if line["method"] == "PATCH")
    assert (patch["route"], patch["user_id"]) == ("/v1/me", str(user_id))


# ---- the committed contract (prd/02 §10) ----


def test_the_committed_openapi_file_is_current():
    from scripts.export_openapi import TARGET, render

    assert TARGET.read_text() == render(), "run: python -m scripts.export_openapi"
    paths = json.loads(TARGET.read_text())["paths"]
    for path, operations in paths.items():
        for method, operation in operations.items():
            responses = operation["responses"]
            assert "4XX" in responses, (method, path)  # the envelope is declared everywhere
