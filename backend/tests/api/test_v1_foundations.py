"""
The /v1 foundations (M2 S1): the error envelope (API-1), the minimum app version (API-12),
the security headers, GET /ready and GET /v1/meta/config. prd/02 §2.3, §3, §5.1, §9.2, §12.2.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, text

from app.api.v1.app import create_v1_app
from app.config import settings
from app.core.problems import CATALOGUE, ApiError
from app.db.session import Database


class Probe(BaseModel):
    name: str = Field(min_length=1, max_length=5)
    age: int = Field(ge=0)


@pytest.fixture
def probe_client(app: FastAPI) -> TestClient:
    """The real /v1 app plus routes that fail in each way the envelope must cover."""

    @app.post("/v1/_probe/validate")
    def validate(body: Probe) -> dict[str, str]:
        return {"ok": body.name}

    @app.get("/v1/_probe/api-error")
    def api_error() -> None:
        raise ApiError("EMAIL_TAKEN", details={"hint": "log in"})

    @app.get("/v1/_probe/crash")
    def crash() -> None:
        raise RuntimeError("secret internal detail")

    return TestClient(app, raise_server_exceptions=False)


def _envelope(response) -> dict:
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details", "request_id"}
    assert body["error"]["request_id"] == response.headers["x-request-id"]
    assert CATALOGUE[body["error"]["code"]] == response.status_code
    return body["error"]


# ---- API-1: the envelope on every kind of error ----


def test_api1_an_api_error_keeps_its_code_status_and_details(probe_client):
    response = probe_client.get("/v1/_probe/api-error")
    assert response.status_code == 409
    error = _envelope(response)
    assert (error["code"], error["details"]) == ("EMAIL_TAKEN", {"hint": "log in"})


def test_api1_validation_lists_each_field(probe_client):
    response = probe_client.post("/v1/_probe/validate", json={"name": "toolong", "age": -1})
    error = _envelope(response)
    assert error["code"] == "VALIDATION_ERROR"
    assert {f["field"] for f in error["details"]["fields"]} == {"name", "age"}


def test_api1_a_body_that_isnt_json_is_malformed(probe_client):
    response = probe_client.post(
        "/v1/_probe/validate", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert _envelope(response)["code"] == "MALFORMED_REQUEST"


def test_api1_an_unknown_route_and_a_wrong_method(probe_client):
    assert _envelope(probe_client.get("/v1/no/such/route"))["code"] == "NOT_FOUND"
    assert _envelope(probe_client.delete("/v1/meta/config"))["code"] == "METHOD_NOT_ALLOWED"


def test_api1_a_crash_is_internal_error_and_leaks_nothing(probe_client):
    response = probe_client.get("/v1/_probe/crash")
    error = _envelope(response)
    assert error["code"] == "INTERNAL_ERROR"
    assert "secret" not in response.text


def test_api1_the_callers_request_id_is_used(probe_client):
    response = probe_client.get("/v1/_probe/api-error", headers={"X-Request-ID": "ticket-42"})
    assert _envelope(response)["request_id"] == "ticket-42"


def test_an_unknown_error_code_cannot_be_raised():
    with pytest.raises(ValueError, match="unknown error code"):
        ApiError("MADE_UP")


# ---- API-12: the minimum app version ----


@pytest.fixture
def minimum_ios(monkeypatch):
    monkeypatch.setattr(settings, "min_version_ios", "1.4.0")


@pytest.mark.parametrize(("version", "status"), [("1.3.9", 426), ("1.4.0", 404), ("1.10.0", 404)])
def test_api12_below_the_minimum_is_426(client, minimum_ios, version, status):
    response = client.get("/v1/anything", headers={"X-Platform": "ios", "X-App-Version": version})
    assert response.status_code == status
    if status == 426:
        error = _envelope(response)
        assert error["code"] == "UPGRADE_REQUIRED"
        assert error["details"] == {"min_version": "1.4.0", "store_url": settings.store_url_ios}


@pytest.mark.parametrize("path", ["/v1/meta/config", "/health", "/ready", "/v1/webhooks/x"])
def test_api12_exempt_routes_still_answer_an_old_app(client, minimum_ios, path):
    response = client.get(path, headers={"X-Platform": "ios", "X-App-Version": "0.1.0"})
    assert response.status_code != 426


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Platform": "android", "X-App-Version": "1.0.0"},
        {"X-Platform": "ios", "X-App-Version": "not-a-version"},
    ],
)
def test_api12_only_a_known_old_version_on_that_platform_is_blocked(client, minimum_ios, headers):
    assert client.get("/v1/anything", headers=headers).status_code == 404


# ---- Security headers (prd/02 §2.3, §12.2) ----


def test_every_response_has_nosniff_and_hsts_and_v1_is_not_cached(client):
    for response in (client.get("/v1/anything"), client.get("/ready")):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["strict-transport-security"].startswith("max-age=31536000")
    assert client.get("/v1/anything").headers["cache-control"] == "no-store"


# ---- GET /ready ----


def test_ready_when_the_database_answers(client):
    assert client.get("/ready").json() == {"status": "ready"}


def test_not_ready_when_the_database_is_unreachable():
    broken = Database(
        create_engine(
            "postgresql+psycopg://nobody@127.0.0.1:1/none", connect_args={"connect_timeout": 1}
        )
    )
    response = TestClient(create_v1_app(broken), raise_server_exceptions=False).get("/ready")
    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert _envelope(response)["code"] == "SERVICE_UNAVAILABLE"


# ---- GET /v1/meta/config ----


def test_meta_config_publishes_versions_legal_features_and_free_limits(client):
    response = client.get("/v1/meta/config")
    body = response.json()
    assert response.headers["cache-control"] == "public, max-age=300"
    assert body["legal"]["terms"] == settings.legal_terms
    assert body["plan_limits"] == {
        "free": {
            "coach_message": 5,
            "ai_food_scan": 5,
            "inbody_extract_per_month": 1,
            "rewarded_bonus_per_day": 3,
        }
    }
    assert body["min_supported_version"] == {"ios": "1.0.0", "android": "1.0.0"}


def test_meta_config_follows_the_plan_limit_table_and_supports_etags(client, api_database):
    first = client.get("/v1/meta/config")
    assert (
        client.get("/v1/meta/config", headers={"If-None-Match": first.headers["etag"]}).status_code
        == 304
    )
    with api_database.engine.begin() as conn:
        conn.execute(text("""UPDATE billing.plan_limit SET limit_value = 7
                             WHERE tier = 'free' AND feature = 'coach_message'"""))
    try:
        changed = client.get("/v1/meta/config", headers={"If-None-Match": first.headers["etag"]})
        assert changed.status_code == 200
        assert changed.json()["plan_limits"]["free"]["coach_message"] == 7
    finally:
        with api_database.engine.begin() as conn:
            conn.execute(text("""UPDATE billing.plan_limit SET limit_value = 5
                                 WHERE tier = 'free' AND feature = 'coach_message'"""))
