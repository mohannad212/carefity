"""
Releasing training content (prd/06 §4.4, §11) and `GET /v1/exercises` (prd/02 §5.10), against
Postgres 17 with the real grants: the release runs as app_worker, the route as app_api.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import text

from app.db.session import WORKER_ROLE, Database
from app.engine.content import Content, load_content
from app.engine.release import ReleaseRefused, publish_templates, seed_exercises
from tests.api.test_auth import _register


@pytest.fixture
def worker(api_database: Database) -> Iterator[Database]:
    with api_database.engine.begin() as conn:
        conn.execute(text("DELETE FROM training.plan"))
        conn.execute(text("DELETE FROM training.program_template"))
        conn.execute(text("DELETE FROM training.exercise"))
    yield Database(api_database.engine, WORKER_ROLE)


@pytest.fixture
def content() -> Content:
    return load_content()


def _seed(db: Database, content: Content) -> dict:
    with db.transaction() as conn:
        return seed_exercises(conn, content)


def _publish(db: Database, content: Content, **kw) -> dict:  # type: ignore[no-untyped-def]
    kw.setdefault("allow_unreviewed", False)
    kw.setdefault("app_env", "development")
    with db.transaction() as conn:
        return publish_templates(conn, content, **kw)


def test_seeding_twice_changes_nothing(worker: Database, content: Content) -> None:
    first = _seed(worker, content)
    assert first["inserted"] == len(content.exercises)
    second = _seed(worker, content)
    assert second == {
        "inserted": 0,
        "updated": 0,
        "unchanged": len(content.exercises),
        "deactivated": [],
    }


def test_a_changed_exercise_is_updated_and_a_removed_one_deactivated(
    worker: Database, content: Content
) -> None:
    _seed(worker, content)
    exercises = dict(content.exercises)
    exercises["push_up"] = exercises["push_up"].model_copy(update={"name": "Push-up (strict)"})
    del exercises["dumbbell_curl"]
    changed = content.model_copy(update={"exercises": exercises})
    result = _seed(worker, changed)
    assert (result["updated"], result["deactivated"]) == (1, ["dumbbell_curl"])
    with worker.engine.begin() as conn:
        row = conn.execute(
            text("SELECT is_active FROM training.exercise WHERE slug = 'dumbbell_curl'")
        ).one()
    assert row.is_active is False  # deactivated, never deleted
    # Putting it back reactivates it.
    assert _seed(worker, content)["updated"] == 2


def test_an_unreviewed_template_is_refused(worker: Database, content: Content) -> None:
    _seed(worker, content)
    result = _publish(worker, content)
    assert result["published"] == []
    assert all("reviewed_by is required" in p for p in result["problems"])
    assert len(result["problems"]) == len(content.templates)


def test_dev_unreviewed_publishes_marked_and_is_refused_in_production(
    worker: Database, content: Content
) -> None:
    _seed(worker, content)
    with pytest.raises(ReleaseRefused):
        _publish(worker, content, allow_unreviewed=True, app_env="production")
    result = _publish(worker, content, allow_unreviewed=True)
    assert len(result["published"]) == len(content.templates)
    with worker.engine.begin() as conn:
        rows = conn.execute(
            text("SELECT status, reviewed_by, body FROM training.program_template")
        ).all()
    assert {r.status for r in rows} == {"published"}
    assert all(r.reviewed_by is None and r.body["dev_unreviewed"] is True for r in rows)


def test_a_reviewed_template_publishes_once_and_never_changes(
    worker: Database, content: Content
) -> None:
    _seed(worker, content)
    reviewed = [
        t.model_copy(update={"reviewed_by": "A. Coach, NSCA-CSCS"}) for t in content.templates
    ]
    ok = content.model_copy(update={"templates": reviewed})
    first = _publish(worker, ok)
    assert (len(first["published"]), first["problems"]) == (len(reviewed), [])
    again = _publish(worker, ok)
    assert (again["published"], len(again["unchanged"])) == ([], len(reviewed))
    # Same version, different body: refused; the published row is untouched.
    edited = [reviewed[0].model_copy(update={"title": "Something else"}), *reviewed[1:]]
    result = _publish(worker, content.model_copy(update={"templates": edited}))
    assert any("bump version" in p for p in result["problems"])


def test_exercises_are_served_with_an_etag(client, worker: Database, content: Content) -> None:  # type: ignore[no-untyped-def]
    _seed(worker, content)
    with worker.engine.begin() as conn:
        conn.execute(
            text("UPDATE training.exercise SET is_active = false WHERE slug = 'dumbbell_curl'")
        )
    session = _register(client).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}

    response = client.get("/v1/exercises", headers=headers)
    assert response.status_code == 200
    exercises = {e["slug"]: e for e in response.json()["exercises"]}
    assert len(exercises) == len(content.exercises) - 1
    assert "dumbbell_curl" not in exercises
    push_up = exercises["push_up"]
    assert push_up["id"] == str(content.exercises["push_up"].id)
    assert push_up["instructions"] == content.exercises["push_up"].instructions
    assert push_up["contraindicated_regions"] == ["shoulder", "wrist"]

    etag = response.headers["etag"]
    again = client.get("/v1/exercises", headers={**headers, "If-None-Match": etag})
    assert (again.status_code, again.content) == (304, b"")


def test_exercises_need_a_session(client) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/v1/exercises").status_code == 401


def test_exercise_media_serves_both_frames_publicly(client) -> None:  # type: ignore[no-untyped-def]
    for frame in ("0", "1"):
        response = client.get(f"/v1/exercise-media/fedb/Pushups/{frame}.jpg")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["cache-control"].startswith("public")
        assert response.content.startswith(b"\xff\xd8")


def test_exercise_media_serves_wger_frames(client) -> None:  # type: ignore[no-untyped-def]
    for frame in ("0", "1"):
        response = client.get(f"/v1/exercise-media/wger/1003/{frame}.jpg")
        assert response.status_code == 200
        assert response.content.startswith(b"\xff\xd8")
    # Each source reads only its own folder.
    assert client.get("/v1/exercise-media/fedb/1003/0.jpg").status_code == 404
    assert client.get("/v1/exercise-media/wger/Pushups/0.jpg").status_code == 404


def test_exercise_media_refuses_unknown_frames_and_paths(client) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/v1/exercise-media/fedb/Pushups/2.jpg").status_code in (404, 422)
    assert client.get("/v1/exercise-media/other/Pushups/0.jpg").status_code in (404, 422)
    assert client.get("/v1/exercise-media/fedb/Nope/0.jpg").status_code == 404
    assert client.get("/v1/exercise-media/fedb/..%2F..%2Fapp/0.jpg").status_code == 404
