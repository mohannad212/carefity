"""
M5 S6 over HTTP against Postgres 17: workouts and exercise progress (prd/02 §5.10, prd/01
§7.5, §15.5; DB-12 Q15–Q17).
"""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from app.core.uuid7 import new_id
from app.engine.content import exercise_id
from app.training import workouts

SQUAT = exercise_id("back_squat")
BENCH = exercise_id("barbell_bench_press")
START = datetime(2026, 10, 5, 17, 0, tzinfo=UTC)


def _set(ex, set_no, reps, load, rir=2, warmup=False, at=START):  # type: ignore[no-untyped-def]
    return {
        "id": str(uuid.uuid4()),
        "exercise_id": str(ex),
        "set_no": set_no,
        "reps": reps,
        "load_kg": load,
        "rir": rir,
        "is_warmup": warmup,
        "completed_at": (at + timedelta(minutes=set_no)).isoformat(),
    }


def _body(sets, start=START, done=True, **extra):  # type: ignore[no-untyped-def]
    return {
        "started_at": start.isoformat(),
        "ended_at": (start + timedelta(minutes=50)).isoformat() if done else None,
        "timezone": "Europe/London",
        "sets": sets,
        **extra,
    }


def _progress(client, headers):  # type: ignore[no-untyped-def]
    rows = client.get("/v1/exercise-progress", headers=headers).json()["progress"]
    return {uuid.UUID(r["exercise_id"]): r for r in rows}


def test_a_workout_completes_and_updates_progress(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    workout_id = new_id()
    in_progress = client.put(
        f"/v1/workouts/{workout_id}",
        headers=headers,
        json=_body([_set(SQUAT, 1, 10, 60)], done=False),
    )
    assert in_progress.status_code == 201, in_progress.text
    assert in_progress.json()["progress_updates"] == []
    assert _progress(client, headers) == {}  # nothing until the workout is completed

    sets = [_set(SQUAT, 1, 5, 40, warmup=True), _set(SQUAT, 2, 10, 60), _set(SQUAT, 3, 9, 60)]
    done = client.put(
        f"/v1/workouts/{workout_id}",
        headers=headers,
        json=_body(sets, row_version=1, perceived_effort=7),
    )
    assert done.status_code == 200, done.text
    workout = done.json()["workout"]
    assert (workout["row_version"], len(workout["sets"]), workout["local_date"]) == (
        2,
        3,
        "2026-10-05",
    )
    # A first session sets a baseline, not a record.
    assert done.json()["progress_updates"] == [
        {"exercise_id": str(SQUAT), "new_best_e1rm_kg": None}
    ]
    progress = _progress(client, headers)[SQUAT]
    # The warm-up doesn't count. Top set 60 × 10; e1RM 60 × (1 + 12/30) = 84.
    assert (progress["last_top_load_kg"], progress["last_top_reps"]) == (60.0, 10)
    assert progress["best_e1rm_kg"] == 84.0
    assert progress["sessions_count"] == 1


def test_a_heavier_session_is_a_personal_record_and_editing_it_recomputes(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    client.put(f"/v1/workouts/{new_id()}", headers=headers, json=_body([_set(SQUAT, 1, 10, 60)]))
    second = new_id()
    later = START + timedelta(days=2)
    heavier = client.put(
        f"/v1/workouts/{second}",
        headers=headers,
        json=_body([_set(SQUAT, 1, 8, 70, at=later)], later),
    )
    # 70 × (1 + 10/30) = 93.3 beats 84.
    assert heavier.json()["progress_updates"] == [
        {"exercise_id": str(SQUAT), "new_best_e1rm_kg": 93.3}
    ]
    assert _progress(client, headers)[SQUAT]["sessions_count"] == 2
    # Fixing a typo in the heavier session: progress is recomputed from scratch.
    fixed = client.put(
        f"/v1/workouts/{second}",
        headers=headers,
        json=_body([_set(SQUAT, 1, 8, 50, at=later)], later, row_version=1),
    )
    assert fixed.json()["progress_updates"] == [
        {"exercise_id": str(SQUAT), "new_best_e1rm_kg": None}
    ]
    progress = _progress(client, headers)[SQUAT]
    assert (progress["best_e1rm_kg"], progress["last_top_load_kg"]) == (84.0, 50.0)


def test_deleting_a_workout_recomputes_progress_and_leaves_a_tombstone(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    only = new_id()
    client.put(f"/v1/workouts/{only}", headers=headers, json=_body([_set(BENCH, 1, 8, 50)]))
    assert BENCH in _progress(client, headers)
    since = client.get("/v1/sync/changes", headers=headers).json()["next_cursor"]
    assert client.delete(f"/v1/workouts/{only}", headers=headers).status_code == 204
    assert BENCH not in _progress(client, headers)  # no completed sessions left
    assert client.get(f"/v1/workouts/{only}", headers=headers).status_code == 404
    assert client.delete(f"/v1/workouts/{only}", headers=headers).status_code == 404
    changes = client.get("/v1/sync/changes", headers=headers, params={"cursor": since}).json()
    assert {(d["entity"], d["id"]) for d in changes["deleted"]} == {("workout", str(only))}


def test_versions_and_bad_references_are_refused(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    workout_id = new_id()
    body = _body([_set(SQUAT, 1, 10, 60)])
    assert client.put(f"/v1/workouts/{workout_id}", headers=headers, json=body).status_code == 201
    again = client.put(f"/v1/workouts/{workout_id}", headers=headers, json=body)
    assert (again.status_code, again.json()["error"]["code"]) == (409, "VERSION_CONFLICT")
    assert again.json()["error"]["details"]["current"]["row_version"] == 1
    stale = client.put(
        f"/v1/workouts/{workout_id}", headers=headers, json={**body, "row_version": 5}
    )
    assert stale.status_code == 409
    unknown = client.put(
        f"/v1/workouts/{new_id()}", headers=headers, json=_body([_set(uuid.uuid4(), 1, 10, 60)])
    )
    assert unknown.status_code == 422
    foreign_session = client.put(
        f"/v1/workouts/{new_id()}",
        headers=headers,
        json=_body([], plan_session_id=str(uuid.uuid4())),
    )
    assert foreign_session.status_code == 422
    backwards = _body([])
    backwards["ended_at"] = (START - timedelta(minutes=1)).isoformat()
    assert (
        client.put(f"/v1/workouts/{new_id()}", headers=headers, json=backwards).status_code == 422
    )


def test_history_pages_and_last_sets(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    ids = []
    for day in range(5):
        at = START + timedelta(days=day)
        workout_id = new_id()
        ids.append(str(workout_id))
        sets = [_set(SQUAT, 1, 5, 30, warmup=True, at=at), _set(SQUAT, 2, 10, 60 + day, at=at)]
        client.put(f"/v1/workouts/{workout_id}", headers=headers, json=_body(sets, at))
    first = client.get("/v1/workouts", headers=headers, params={"limit": 2}).json()
    assert [w["id"] for w in first["items"]] == ids[::-1][:2]
    second = client.get(
        "/v1/workouts", headers=headers, params={"limit": 2, "cursor": first["next_cursor"]}
    ).json()
    assert [w["id"] for w in second["items"]] == ids[::-1][2:4]
    assert client.get("/v1/workouts", headers=headers, params={"cursor": "nope"}).status_code == 422

    history = client.get(
        f"/v1/exercises/{SQUAT}/history", headers=headers, params={"limit": 3}
    ).json()["sets"]
    assert [s["load_kg"] for s in history] == [64.0, 63.0, 62.0]  # warm-ups left out, newest first


def test_another_users_workouts_are_invisible(person, client) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    workout_id = new_id()
    client.put(f"/v1/workouts/{workout_id}", headers=headers, json=_body([_set(SQUAT, 1, 10, 60)]))
    from tests.api.test_auth import _register

    other = _register(client, email="someone@example.com").json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    assert client.get(f"/v1/workouts/{workout_id}", headers=other_headers).status_code == 404
    assert client.get("/v1/exercise-progress", headers=other_headers).json()["progress"] == []


def test_concurrent_completions_lock_progress_in_order(person) -> None:  # type: ignore[no-untyped-def]
    """prd/01 §15.5: two workouts with the same exercises, sets in opposite orders, completing
    at the same moment. Rows are locked in exercise_id order, so neither waits on the other in
    a cycle."""
    _, _, user_id, db = person
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def complete(order: list[uuid.UUID]) -> None:
        try:
            with db.transaction(user_id) as conn:
                sets = [
                    workouts.SetIn(uuid.uuid4(), ex, n + 1, 8, 60.0, 2, False, START)
                    for n, ex in enumerate(order)
                ]
                barrier.wait(timeout=5)
                workouts.put_workout(
                    conn,
                    user_id,
                    new_id(),
                    workouts.WorkoutIn(
                        None,
                        START,
                        START + timedelta(hours=1),
                        "UTC",
                        None,
                        None,
                        "app",
                        None,
                        sets,
                    ),
                )
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [
        threading.Thread(target=complete, args=([SQUAT, BENCH],)),
        threading.Thread(target=complete, args=([BENCH, SQUAT],)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert errors == []
    with db.engine.begin() as conn:
        counts = dict(
            conn.execute(
                text("""SELECT exercise_id, sessions_count FROM training.exercise_progress
                         WHERE user_id = :u"""),
                {"u": user_id},
            ).all()
        )
    assert counts == {SQUAT: 2, BENCH: 2}


def test_set_types_round_trip_and_an_old_app_still_marks_warmups(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    typed = [
        {**_set(SQUAT, 1, 8, 30), "set_type": "warmup"},
        {**_set(SQUAT, 2, 10, 60), "set_type": "normal"},
        {**_set(SQUAT, 3, 6, 50), "set_type": "drop"},
        {**_set(SQUAT, 4, 9, 60, rir=0), "set_type": "failure"},
        _set(SQUAT, 5, 5, 20, warmup=True),  # an app that only knows is_warmup
        {**_set(SQUAT, 6, 5, 20, warmup=True), "set_type": "drop"},  # set_type decides
    ]
    saved = client.put(f"/v1/workouts/{new_id()}", headers=headers, json=_body(typed))
    assert saved.status_code == 201, saved.text
    sets = sorted(saved.json()["workout"]["sets"], key=lambda s: s["set_no"])
    assert [(s["set_type"], s["is_warmup"]) for s in sets] == [
        ("warmup", True),
        ("normal", False),
        ("drop", False),
        ("failure", False),
        ("warmup", True),
        ("drop", False),
    ]
    # Warm-ups stay out of progress; drop and failure sets are working sets.
    progress = _progress(client, headers)[SQUAT]
    assert (progress["last_top_load_kg"], progress["last_top_reps"]) == (60.0, 10)

    bad = client.put(
        f"/v1/workouts/{new_id()}",
        headers=headers,
        json=_body([{**_set(SQUAT, 1, 8, 30), "set_type": "superset"}]),
    )
    assert bad.status_code == 422
