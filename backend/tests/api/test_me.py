"""
The account routes (M2 S4a): GET and PATCH /me, devices and consents. prd/02 §5.2,
prd/01 §2.4, §3.4, §15.6.
"""

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.api.v1.deps import forget_cached_status
from app.config import settings
from app.core.uuid7 import new_id
from tests.api.test_auth import _register


def _signed_in(client, email: str = "sam@example.com", **overrides) -> tuple[dict, uuid.UUID]:
    session = _register(client, email, **overrides).json()
    return {"Authorization": f"Bearer {session['access_token']}"}, uuid.UUID(session["user_id"])


def _code(response) -> str:
    return response.json()["error"]["code"]


# ---- GET /me ----


def test_get_me_bootstraps_the_app(client):
    headers, user_id = _signed_in(client)
    body = client.get("/v1/me", headers=headers).json()
    assert body["user"]["id"] == str(user_id)
    assert (body["user"]["email_verified"], body["user"]["unit_system"]) == (False, "imperial")
    assert body["entitlement"]["tier"] == "free"
    coach = next(u for u in body["usage"] if u["feature"] == "coach_message")
    assert (coach["used"], coach["limit"], coach["bonus_remaining_today"]) == (0, 5, 3)
    chicago_midnight = datetime.now(ZoneInfo("America/Chicago")).date()
    resets = datetime.fromisoformat(coach["resets_at"].replace("Z", "+00:00"))
    assert resets.astimezone(ZoneInfo("America/Chicago")).date() > chicago_midnight
    assert body["consents"]["health_data"] is True and body["consents"]["analytics"] is False
    assert body["onboarding"] == {"completed": False, "has_active_plan": False}
    assert body["safety"] == {"coaching_paused": False, "restrictions": []}
    assert "password_hash" not in str(body)


def test_get_me_shows_todays_usage_and_hides_the_pro_limit(client, api_database):
    headers, user_id = _signed_in(client)
    today = datetime.now(ZoneInfo("America/Chicago")).date()
    with api_database.engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO billing.usage_counter (user_id, feature, period_start,
            used, bonus) VALUES (:u, 'coach_message', :d, 4, 1),
                                (:u, 'rewarded_bonus', :d, 1, 0)"""),
            {"u": user_id, "d": today},
        )
    coach = next(
        u
        for u in client.get("/v1/me", headers=headers).json()["usage"]
        if u["feature"] == "coach_message"
    )
    assert (coach["used"], coach["bonus"], coach["bonus_remaining_today"]) == (4, 1, 2)

    with api_database.engine.begin() as conn:
        conn.execute(
            text("""UPDATE billing.entitlement SET tier = 'pro', status = 'trialing'
                             WHERE user_id = :u"""),
            {"u": user_id},
        )
    forget_cached_status(user_id)
    pro = client.get("/v1/me", headers=headers).json()
    coach = next(u for u in pro["usage"] if u["feature"] == "coach_message")
    assert (pro["entitlement"]["status"], coach["limit"], coach["bonus_remaining_today"]) == (
        "trialing",
        None,
        None,
    )


def test_get_me_needs_a_signed_in_user(client):
    assert _code(client.get("/v1/me")) == "UNAUTHORIZED"


# ---- PATCH /me ----


def test_patch_me_updates_and_bumps_the_row_version(client):
    headers, _ = _signed_in(client)
    body = client.patch(
        "/v1/me",
        headers=headers,
        json={
            "row_version": 1,
            "display_name": "Samira",
            "height_cm": 171.5,
            "sex": "female",
            "unit_system": "metric",
        },
    ).json()
    assert (
        body["user"]["display_name"],
        body["user"]["height_cm"],
        body["user"]["sex"],
        body["user"]["unit_system"],
        body["user"]["row_version"],
    ) == ("Samira", 171.5, "female", "metric", 2)


def test_patch_me_with_a_stale_version_returns_the_servers_copy(client):
    headers, _ = _signed_in(client)
    client.patch("/v1/me", headers=headers, json={"row_version": 1, "display_name": "First"})
    response = client.patch(
        "/v1/me", headers=headers, json={"row_version": 1, "display_name": "Second"}
    )
    assert (response.status_code, _code(response)) == (409, "VERSION_CONFLICT")
    assert response.json()["error"]["details"]["current"]["display_name"] == "First"


def test_patch_me_refuses_fields_that_cant_change_here(client):
    headers, _ = _signed_in(client)
    for body in (
        {"row_version": 1, "birth_date": "2000-01-01"},
        {"row_version": 1, "email": "new@example.com"},
        {"row_version": 1, "timezone": "Mars/Olympus"},
        {"row_version": 1, "height_cm": 300},
    ):
        assert _code(client.patch("/v1/me", headers=headers, json=body)) == "VALIDATION_ERROR"


def test_the_quota_day_follows_a_new_time_zone_at_most_once_a_day(client, api_database):
    headers, user_id = _signed_in(client)
    client.patch("/v1/me", headers=headers, json={"row_version": 1, "timezone": "Asia/Tokyo"})
    client.patch("/v1/me", headers=headers, json={"row_version": 2, "timezone": "Europe/London"})
    with api_database.engine.connect() as conn:
        shown, quota = conn.execute(
            text("""SELECT timezone, quota_timezone FROM identity.app_user
                                            WHERE id = :u"""),
            {"u": user_id},
        ).one()
    assert (shown, quota) == ("Europe/London", "Asia/Tokyo")


# ---- devices ----


def test_a_push_token_moves_to_whoever_signed_in_last_on_that_phone(client, api_database):
    alice, alice_id = _signed_in(client, "alice@example.com")
    bob, bob_id = _signed_in(client, "bob@example.com")
    phone = {"platform": "ios", "app_version": "1.0.0", "push_token": "ExponentPushToken[abc]"}
    assert client.put(f"/v1/me/devices/{new_id()}", headers=alice, json=phone).status_code == 204
    assert client.put(f"/v1/me/devices/{new_id()}", headers=bob, json=phone).status_code == 204
    with api_database.engine.connect() as conn:
        owners = conn.execute(text("""SELECT user_id FROM identity.device
                                      WHERE push_token = 'ExponentPushToken[abc]'""")).scalars()
        assert list(owners) == [bob_id]
        alice_tokens = conn.execute(
            text("""SELECT count(push_token) FROM identity.device
                                            WHERE user_id = :u"""),
            {"u": alice_id},
        ).scalar()
    assert alice_tokens == 0


# ---- consents ----


def _put_consent(client, headers, purpose: str, granted: bool, version: str, **extra):
    return client.put(
        f"/v1/me/consents/{purpose}",
        headers=headers,
        json={"granted": granted, "document_version": version, **extra},
    )


def test_consents_are_recorded_with_the_document_version(client):
    headers, _ = _signed_in(client)
    wrong = _put_consent(client, headers, "images_train", True, "train-2020-01")
    assert _code(wrong) == "VALIDATION_ERROR"
    body = _put_consent(client, headers, "images_train", True, settings.legal_images_train).json()
    assert body["images_train"] == {
        "granted": True,
        "document_version": settings.legal_images_train,
    }
    assert client.get("/v1/me/consents", headers=headers).json()["terms"]["granted"] is True


def test_withdrawing_a_data_bearing_consent_needs_confirmation_then_queues_deletion(
    client, api_database
):
    headers, user_id = _signed_in(client)
    _put_consent(client, headers, "body_photos_store", True, settings.legal_body_photos_store)
    unconfirmed = _put_consent(
        client, headers, "body_photos_store", False, settings.legal_body_photos_store
    )
    assert (unconfirmed.status_code, _code(unconfirmed)) == (409, "CONFIRMATION_REQUIRED")
    assert unconfirmed.json()["error"]["details"] == {"confirm_field": "confirm_delete"}
    confirmed = _put_consent(
        client,
        headers,
        "body_photos_store",
        False,
        settings.legal_body_photos_store,
        confirm_delete=True,
    )
    assert confirmed.json()["body_photos_store"]["granted"] is False
    with api_database.engine.connect() as conn:
        job = conn.execute(
            text("SELECT kind, payload FROM ops.job " "WHERE kind = 'delete_consented_data'")
        ).one()
    assert job.payload == {"user_id": str(user_id), "purpose": "body_photos_store"}


def test_analytics_can_be_switched_off_without_confirmation(client):
    headers, _ = _signed_in(client)
    _put_consent(client, headers, "analytics", True, settings.legal_privacy)
    off = _put_consent(client, headers, "analytics", False, settings.legal_privacy)
    assert off.json()["analytics"]["granted"] is False


def test_terms_and_unknown_purposes_cant_be_set_here(client):
    headers, _ = _signed_in(client)
    for purpose in ("terms", "selling_data"):
        assert _code(_put_consent(client, headers, purpose, False, "v1")) == "NOT_FOUND"
