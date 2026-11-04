from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_returns_ok() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_gp2_api_is_retired_and_answers_with_the_v1_envelope() -> None:
    # M5 S10: GP2's /api/v1 routes are gone, and any path gets the prd/02 §3 problem shape.
    response = client.get("/api/v1/users/me")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
    paths = app.openapi()["paths"]
    assert [p for p in paths if p != "/health" and not p.startswith("/v1/")] == []
