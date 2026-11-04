"""
M5 S5 over HTTP against Postgres 17: the profile, injuries and weights the engine reads, and
the plan lifecycle (prd/02 §5.3, §5.10, §5.11; prd/06 §12; F15).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from app.core.uuid7 import new_id
from app.db.session import WORKER_ROLE, Database
from app.engine.content import load_content
from app.engine.release import publish_templates, seed_exercises
from app.engine.service import expire_drafts
from tests.api.test_auth import _register

PROFILE = {
    "goal": "lose_fat",
    "experience": "beginner",
    "training_days_per_week": 3,
    "session_minutes": 45,
    "training_location": "gym",
    "equipment": [],
    "activity_level": "light",
}


@pytest.fixture
def catalogue(api_database: Database) -> Database:
    with api_database.engine.begin() as conn:
        conn.execute(text("DELETE FROM training.plan"))
        conn.execute(text("DELETE FROM training.program_template"))
        conn.execute(text("DELETE FROM training.exercise"))
    worker = Database(api_database.engine, WORKER_ROLE)
    content = load_content()
    with worker.transaction() as conn:
        seed_exercises(conn, content)
        publish_templates(conn, content, allow_unreviewed=True, app_env="test")
    return api_database


@pytest.fixture
def person(client, catalogue):  # type: ignore[no-untyped-def]
    """A signed-in user with height and sex set, and nothing else."""
    session = _register(client).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    me = client.get("/v1/me", headers=headers).json()["user"]
    patched = client.patch(
        "/v1/me",
        headers=headers,
        json={"row_version": me["row_version"], "height_cm": 165, "sex": "female"},
    )
    assert patched.status_code == 200, patched.text
    return client, headers, uuid.UUID(session["user_id"]), catalogue


def _weigh(client, headers, kg=70.0, when=None, **extra):  # type: ignore[no-untyped-def]
    when = when or datetime.now(UTC)
    return client.put(
        f"/v1/weights/{new_id()}",
        headers=headers,
        json={"measured_at": when.isoformat(), "timezone": "UTC", "weight_kg": kg, **extra},
    )


def _ready(person):  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    assert client.put("/v1/me/profile", headers=headers, json=PROFILE).status_code == 201
    assert _weigh(client, headers).status_code == 201
    return client, headers, user_id, db


def _generate(client, headers, reason="user_request"):  # type: ignore[no-untyped-def]
    return client.post("/v1/plans/generate", headers=headers, json={"reason": reason})


# ---- profile ----


def test_the_profile_is_created_once_then_replaced_with_its_version(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    assert client.get("/v1/me/profile", headers=headers).status_code == 404
    created = client.put("/v1/me/profile", headers=headers, json=PROFILE)
    assert created.status_code == 201
    profile = created.json()["profile"]
    assert (profile["goal"], profile["row_version"], profile["onboarding_completed"]) == (
        "lose_fat",
        1,
        False,
    )
    # Creating again, or updating with a stale version, is a conflict.
    assert client.put("/v1/me/profile", headers=headers, json=PROFILE).status_code == 409
    stale = client.put("/v1/me/profile", headers=headers, json={**PROFILE, "row_version": 9})
    assert stale.status_code == 409
    assert stale.json()["error"]["details"]["current"]["row_version"] == 1

    style = client.put(
        "/v1/me/profile",
        headers=headers,
        json={**PROFILE, "row_version": 1, "coaching_style": "direct"},
    )
    assert style.status_code == 200
    assert style.json()["plan_update_suggested"] is False
    days = client.put(
        "/v1/me/profile",
        headers=headers,
        json={**PROFILE, "row_version": 2, "training_days_per_week": 2},
    )
    assert days.json()["plan_update_suggested"] is True
    assert client.get("/v1/me/profile", headers=headers).json()["row_version"] == 3


@pytest.mark.parametrize(
    "bad",
    [
        {"training_weekdays": [1, 3]},  # 2 days listed for 3 a week
        {"training_weekdays": [1, 1, 3]},
        {"training_weekdays": [0, 3, 5]},
        {"equipment": ["spaceship"]},
        {"goal": "get_huge"},
        {"session_minutes": 5},
    ],
)
def test_a_bad_profile_is_refused(person, bad) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    response = client.put("/v1/me/profile", headers=headers, json={**PROFILE, **bad})
    assert response.status_code == 422


# ---- weights ----


def test_weights_and_the_trend(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    start = datetime(2026, 10, 1, 7, tzinfo=UTC)
    for day, kg in enumerate([80.0, 79.0, 80.0, 78.0]):
        assert _weigh(client, headers, kg, start + timedelta(days=2 * day)).status_code == 201
    got = client.get(
        "/v1/weights", headers=headers, params={"from": "2026-09-30", "to": "2026-10-31"}
    ).json()
    assert [e["weight_kg"] for e in got["entries"]] == [80.0, 79.0, 80.0, 78.0]
    # α_eff over a 2-day gap is 1 − 0.9² = 0.19: 80 → 80 + 0.19 × (79 − 80) = 79.81
    # → 79.81 + 0.19 × 0.19 = 79.846 → 79.846 + 0.19 × (78 − 79.846) = 79.495.
    assert [p["trend_weight_kg"] for p in got["trend"]] == [80.0, 79.81, 79.85, 79.5]
    too_long = client.get(
        "/v1/weights", headers=headers, params={"from": "2025-01-01", "to": "2026-10-31"}
    )
    assert too_long.status_code == 422


def test_a_retried_health_import_adds_nothing(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    first = _weigh(client, headers, 70.0, source="healthkit", external_id="hk-1")
    again = _weigh(client, headers, 70.0, source="healthkit", external_id="hk-1")
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    assert len(client.get("/v1/weights", headers=headers).json()["entries"]) == 1


def test_the_local_date_follows_the_timezone(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    late = datetime(2026, 10, 1, 23, 30, tzinfo=UTC)
    saved = client.put(
        f"/v1/weights/{new_id()}",
        headers=headers,
        json={"measured_at": late.isoformat(), "timezone": "Asia/Tokyo", "weight_kg": 70},
    ).json()
    assert saved["local_date"] == "2026-10-02"


# ---- plans ----


def test_a_plan_needs_a_profile_and_a_weight(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    missing = _generate(client, headers)
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "PROFILE_REQUIRED"
    assert missing.json()["error"]["details"]["missing"] == ["profile", "weight"]


def test_generate_then_activate(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = _ready(person)
    generated = _generate(client, headers, "onboarding")
    assert generated.status_code == 202, generated.text
    job_id, plan_id = generated.json()["job_id"], generated.json()["plan_id"]
    job = client.get(f"/v1/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "succeeded"

    draft = client.get(f"/v1/plans/{plan_id}", headers=headers).json()
    assert (draft["status"], draft["kind"], draft["template"]["slug"]) == (
        "draft",
        "starter",
        "fullbody_beginner_3d_gym",
    )
    assert len(draft["sessions"]) == 12
    first = draft["sessions"][0]
    assert first["exercises"][0]["slug"] == "goblet_squat"
    assert first["exercises"][0]["load_kg_suggested"] is None  # never invented
    targets = draft["targets"]
    # F15: Mifflin-St Jeor here (no InBody); 35-ish woman, 165 cm, 70 kg, light, lose_fat.
    assert targets["method"] == "mifflin_st_jeor"
    assert 1200 <= targets["kcal"] <= 2000
    assert client.get("/v1/plans/active", headers=headers).status_code == 404

    active = client.post(f"/v1/plans/{plan_id}/activate", headers=headers)
    assert active.status_code == 200, active.text
    assert active.json()["status"] == "active"
    with db.engine.begin() as conn:
        target = conn.execute(
            text("SELECT kcal, method, plan_id, inputs FROM nutrition.target WHERE user_id = :u"),
            {"u": user_id},
        ).one()
    assert (int(target.kcal), target.method, target.plan_id) == (
        targets["kcal"],
        "mifflin_st_jeor",
        uuid.UUID(plan_id),
    )
    assert target.inputs["formula"] == "mifflin_st_jeor"  # "why is my target X?"
    # Today's summary now shows the target.
    today = client.get(f"/v1/days/{date.today().isoformat()}", headers=headers).json()
    assert today["summary"]["targets"]["kcal"] == targets["kcal"]

    got = client.get("/v1/plans/active", headers=headers)
    assert got.json()["id"] == plan_id
    again = client.get(
        "/v1/plans/active", headers={**headers, "If-None-Match": got.headers["etag"]}
    )
    assert again.status_code == 304
    # An active plan can't be activated again.
    assert client.post(f"/v1/plans/{plan_id}/activate", headers=headers).status_code == 409


def test_a_new_plan_supersedes_and_the_old_one_can_be_restored(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, db = _ready(person)
    first = _generate(client, headers).json()["plan_id"]
    client.post(f"/v1/plans/{first}/activate", headers=headers)
    second = _generate(client, headers).json()["plan_id"]
    after = client.post(f"/v1/plans/{second}/activate", headers=headers).json()
    assert after["supersedes_id"] == first
    assert client.get(f"/v1/plans/{first}", headers=headers).json()["status"] == "superseded"
    # Undo within 7 days.
    undone = client.post(f"/v1/plans/{first}/activate", headers=headers)
    assert undone.status_code == 200
    assert client.get("/v1/plans/active", headers=headers).json()["id"] == first
    # Older than 7 days: too late.
    with db.engine.begin() as conn:
        # The touch trigger would stamp updated_at = now(); turn triggers off for this one.
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text("""UPDATE training.plan SET updated_at = now() - interval '8 days'
                     WHERE id = :id"""),
            {"id": second},
        )
    late = client.post(f"/v1/plans/{second}/activate", headers=headers)
    assert (late.status_code, late.json()["error"]["code"]) == (409, "PLAN_NOT_ACTIVATABLE")


def test_regeneration_uses_the_monthly_quota_but_the_first_plan_is_free(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = _ready(person)
    assert _generate(client, headers).status_code == 202  # the first: free
    assert _generate(client, headers).status_code == 202  # 1 of 2
    assert _generate(client, headers).status_code == 202  # 2 of 2
    refused = _generate(client, headers)
    assert refused.status_code == 429
    details = refused.json()["error"]["details"]
    assert (details["feature"], details["limit"], details["used"]) == ("plan_regen", 2, 2)


def test_pregnancy_mode_gets_no_new_plan(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = _ready(person)
    with db.engine.begin() as conn:
        conn.execute(
            text("""UPDATE coach.profile SET safety_restrictions = '{pregnancy_mode}'
                     WHERE user_id = :u"""),
            {"u": user_id},
        )
    refused = _generate(client, headers)
    assert refused.status_code == 422
    rules = {v["rule"] for v in refused.json()["error"]["details"]["violations"]}
    assert "V13" in rules
    # Nothing was saved, and the quota wasn't touched.
    with db.engine.begin() as conn:
        assert not conn.execute(
            text("SELECT count(*) FROM training.plan WHERE user_id = :u"), {"u": user_id}
        ).scalar_one()


def test_a_recent_confirmed_inbody_switches_to_katch_mcardle(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = _ready(person)
    with db.engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO body.inbody_result (user_id, id, measured_at, local_date, source,
                        weight_kg, lean_body_mass_kg, body_fat_mass_kg, percent_body_fat,
                        confirmed_at)
                    VALUES (:u, :id, now() - interval '10 days', current_date - 10, 'manual',
                            70, 50, 20, 28.6, now())"""),
            {"u": user_id, "id": new_id()},
        )
    plan_id = _generate(client, headers).json()["plan_id"]
    plan = client.get(f"/v1/plans/{plan_id}", headers=headers).json()
    assert plan["targets"]["method"] == "katch_mcardle"
    # An unconfirmed or old reading doesn't count.
    with db.engine.begin() as conn:
        conn.execute(
            text("""UPDATE body.inbody_result SET measured_at = now() - interval '120 days'
                     WHERE user_id = :u"""),
            {"u": user_id},
        )
    plan_id = _generate(client, headers).json()["plan_id"]
    plan = client.get(f"/v1/plans/{plan_id}", headers=headers).json()
    assert plan["targets"]["method"] == "mifflin_st_jeor"


def test_an_injury_lists_the_active_plans_exercises_it_affects(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = _ready(person)
    plan_id = _generate(client, headers).json()["plan_id"]
    client.post(f"/v1/plans/{plan_id}/activate", headers=headers)
    injury_id = new_id()
    saved = client.put(
        f"/v1/me/injuries/{injury_id}",
        headers=headers,
        json={"body_region": "knee", "severity": "moderate"},
    )
    assert saved.status_code == 201, saved.text
    affected = saved.json()["affected_exercises"]
    assert {a["slug"] for a in affected} >= {"goblet_squat", "dumbbell_split_squat"}
    assert {a["effect"] for a in affected} == {"excluded"}
    # The next plan leaves them out.
    second = _generate(client, headers).json()["plan_id"]
    slugs = {
        e["slug"]
        for s in client.get(f"/v1/plans/{second}", headers=headers).json()["sessions"]
        for e in s["exercises"]
    }
    assert not slugs & {"goblet_squat", "leg_press", "back_squat", "dumbbell_split_squat"}
    mild = client.put(
        f"/v1/me/injuries/{injury_id}",
        headers=headers,
        json={"body_region": "knee", "severity": "mild"},
    )
    assert mild.status_code == 200
    assert (
        client.get("/v1/me/injuries", headers=headers).json()["injuries"][0]["severity"] == "mild"
    )
    assert client.delete(f"/v1/me/injuries/{injury_id}", headers=headers).status_code == 204
    assert client.delete(f"/v1/me/injuries/{injury_id}", headers=headers).status_code == 404


def test_drafts_expire_after_seven_days(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = _ready(person)
    old = _generate(client, headers).json()["plan_id"]
    fresh = _generate(client, headers).json()["plan_id"]
    with db.engine.begin() as conn:
        conn.execute(
            text("UPDATE training.plan SET created_at = now() - interval '8 days' WHERE id = :id"),
            {"id": old},
        )
    with Database(db.engine, WORKER_ROLE).transaction() as conn:
        assert expire_drafts(conn) == {"deleted": 1}
    assert client.get(f"/v1/plans/{old}", headers=headers).status_code == 404
    assert client.get(f"/v1/plans/{fresh}", headers=headers).status_code == 200


def test_other_peoples_plans_are_invisible(person, client) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = _ready(person)
    plan_id = _generate(client, headers).json()["plan_id"]
    other = _register(client, email="other@example.com").json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    assert client.get(f"/v1/plans/{plan_id}", headers=other_headers).status_code == 404
    assert client.post(f"/v1/plans/{plan_id}/activate", headers=other_headers).status_code == 404
