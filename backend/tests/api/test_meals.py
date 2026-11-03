"""
Meals, days, sync and jobs (M3 S4): prd/02 §5.7, §5.14; prd/01 §10.8, §15.1; DB-7, DB-15, D18.
"""

import json
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.api.v1.sync import encode_cursor
from app.core.uuid7 import new_id
from tests.api.conftest import app_client
from tests.api.test_auth import _register
from tests.api.test_foods import _shared

LUNCH = "2026-11-02T12:31:00-06:00"


@pytest.fixture
def setup(app, client, api_database):
    with api_database.engine.begin() as conn:
        conn.execute(text("DELETE FROM nutrition.label_food_map"))
        conn.execute(text("DELETE FROM nutrition.food_barcode"))
        conn.execute(text("DELETE FROM nutrition.food"))
    session = _register(client).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    rice = _shared(api_database, "Rice, white, cooked")  # 130 kcal, 2.7 g protein per 100 g
    lentils = _shared(api_database, "Lentils, boiled", kcal=116, protein_g=9, carbs_g=20.1,
                      fat_g=0.4, fiber_g=7.9)  # fmt: skip
    return app, client, headers, api_database, uuid.UUID(session["user_id"]), rice, lentils


def _item(food_id, grams=100.0, **overrides):
    item = {"id": str(new_id()), "food_id": str(food_id), "quantity_g": grams,
            "display_name": "Rice"}  # fmt: skip
    item.update(overrides)
    return item


def _meal(items, occurred_at=LUNCH, row_version=None, **overrides):
    body = {"occurred_at": occurred_at, "timezone": "America/Chicago", "meal_type": "lunch",
            "source": "search", "row_version": row_version, "items": items}  # fmt: skip
    body.update(overrides)
    return body


def _put(client, headers, meal_id, body):
    return client.put(f"/v1/meals/{meal_id}", headers=headers, json=body)


def _day(client, headers, day="2026-11-02"):
    return client.get(f"/v1/days/{day}", headers=headers).json()


# ---- PUT /meals/{id} ----


def test_a_meal_is_created_with_server_side_snapshots_and_its_day(setup):
    _, client, headers, _, _, rice, lentils = setup
    meal_id = new_id()
    response = _put(client, headers, meal_id, _meal([_item(rice, 180), _item(lentils, 50)]))
    assert response.status_code == 201, response.text
    meal, day = response.json()["meal"], response.json()["day_summary"]
    assert [i["kcal"] for i in meal["items"]] == [234.0, 58.0]
    assert meal["totals"]["kcal"] == 292.0 and meal["item_count"] == 2
    assert meal["local_date"] == "2026-11-02" and meal["row_version"] == 1
    assert (day["date"], day["kcal"], day["meal_count"]) == ("2026-11-02", 292.0, 1)


def test_the_local_date_comes_from_the_meals_own_timezone(setup):
    _, client, headers, _, _, rice, _ = setup
    late = "2026-11-03T03:30:00+00:00"  # 21:30 the evening before in Chicago
    meal = _put(client, headers, new_id(), _meal([_item(rice)], occurred_at=late)).json()["meal"]
    assert meal["local_date"] == "2026-11-02"


def test_the_client_can_never_send_calories(setup):
    _, client, headers, _, _, rice, _ = setup
    response = _put(client, headers, new_id(), _meal([_item(rice, kcal=1)]))
    assert (response.status_code, response.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


def test_creating_an_existing_meal_is_a_conflict_with_the_servers_copy(setup):
    _, client, headers, _, _, rice, _ = setup
    meal_id = new_id()
    _put(client, headers, meal_id, _meal([_item(rice)]))
    again = _put(client, headers, meal_id, _meal([_item(rice, 999)]))  # a new idempotency key
    error = again.json()["error"]
    assert (again.status_code, error["code"]) == (409, "VERSION_CONFLICT")
    assert error["details"]["current"]["items"][0]["quantity_g"] == 100.0


def test_a_replace_keeps_item_ids_deletes_the_rest_and_needs_the_current_version(setup):
    _, client, headers, db, user_id, rice, lentils = setup
    meal_id = new_id()
    keep, drop = _item(rice, 100), _item(lentils, 100)
    _put(client, headers, meal_id, _meal([keep, drop]))
    replaced = _put(client, headers, meal_id, _meal([{**keep, "quantity_g": 200}], row_version=1))
    assert replaced.status_code == 200, replaced.text
    meal = replaced.json()["meal"]
    assert [(i["id"], i["kcal"]) for i in meal["items"]] == [(keep["id"], 260.0)]
    assert meal["row_version"] == 2 and replaced.json()["day_summary"]["kcal"] == 260.0
    stale = _put(client, headers, meal_id, _meal([keep], row_version=1))
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "VERSION_CONFLICT")
    with db.engine.connect() as conn:
        items = conn.execute(text("SELECT count(*) FROM nutrition.meal_item WHERE user_id = :u"),
                             {"u": user_id}).scalar()  # fmt: skip
    assert items == 1


def test_moving_a_meal_to_another_day_recomputes_both_days(setup):
    _, client, headers, _, _, rice, _ = setup
    meal_id, item = new_id(), _item(rice)
    _put(client, headers, meal_id, _meal([item]))
    moved = _meal([item], occurred_at="2026-11-03T12:00:00-06:00", row_version=1)
    assert _put(client, headers, meal_id, moved).status_code == 200
    assert _day(client, headers, "2026-11-02")["summary"]["kcal"] == 0.0
    assert _day(client, headers, "2026-11-03")["summary"]["kcal"] == 130.0


@pytest.mark.parametrize(
    ("make_items", "code"),
    [
        (lambda rice: [_item(new_id())], "FOOD_NOT_FOUND"),
        (lambda rice: [_item(rice) for _ in range(51)], "VALIDATION_ERROR"),
        (lambda rice: [_item(rice, id=str(uuid.uuid4()))], "VALIDATION_ERROR"),
        (lambda rice: [_item(rice, chosen_label="food101/not_a_label")], "VALIDATION_ERROR"),
        (lambda rice: [_item(rice, quantity_g=0)], "VALIDATION_ERROR"),
    ],
    ids=["unknown-food", "51-items", "item-id-not-v7", "unknown-label", "zero-grams"],
)
def test_a_bad_meal_is_refused_and_nothing_is_written(setup, make_items, code):
    _, client, headers, _, _, rice, _ = setup
    response = _put(client, headers, new_id(), _meal(make_items(rice)))
    assert response.json()["error"]["code"] == code
    assert _day(client, headers)["summary"]["meal_count"] == 0


def test_an_item_id_from_another_meal_is_refused(setup):
    _, client, headers, _, _, rice, _ = setup
    item = _item(rice)
    _put(client, headers, new_id(), _meal([item]))
    response = _put(client, headers, new_id(), _meal([item]))
    assert (response.status_code, response.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


def test_d18_editing_a_custom_food_never_changes_a_logged_meal(setup):
    _, client, headers, _, _, _, _ = setup
    food = client.post("/v1/foods", headers=headers, json={
        "id": str(new_id()), "name": "Granola",
        "per_100g": {"kcal": 450, "protein_g": 10, "carbs_g": 60, "fat_g": 18}}).json()  # fmt: skip
    meal_id = new_id()
    _put(client, headers, meal_id, _meal([_item(food["id"], 50)]))
    client.patch(f"/v1/foods/{food['id']}", headers=headers, json={
        "per_100g": {"kcal": 300, "protein_g": 10, "carbs_g": 40, "fat_g": 10}})  # fmt: skip
    assert client.get(f"/v1/meals/{meal_id}", headers=headers).json()["totals"]["kcal"] == 225.0


def test_saving_a_meal_updates_recent_foods_and_confirms_its_recognition(setup):
    _, client, headers, db, user_id, rice, _ = setup
    recognition = new_id()
    with db.engine.begin() as conn:
        model = new_id()
        conn.execute(text("""INSERT INTO ml.model_version (id, task, version, artifact_uri,
                             artifact_sha256, metrics, training_data_manifest, status)
                             VALUES (:m, 'food_classifier', :v, 'x', '\\x00', '{}', 'm',
                                     'candidate')"""), {"m": model, "v": str(model)})  # fmt: skip
        conn.execute(text("""INSERT INTO ml.recognition_event (user_id, created_at, id, photo_id,
                             classifier_version_id, depth_source, gate_food_prob, top_k,
                             latency_ms, predicted_label, portion_point_g)
                             VALUES (:u, now(), :id, :id, :m, 'monocular', 0.9, '[]', 100,
                                     'food101/fried_rice', 150)"""),
                     {"u": user_id, "id": recognition, "m": model})  # fmt: skip
    item = _item(rice, 180, recognition_id=str(recognition), chosen_label="food101/risotto")
    assert _put(client, headers, new_id(), _meal([item], source="photo")).status_code == 201
    with db.engine.connect() as conn:
        event = conn.execute(text("""SELECT chosen_label, confirmed_g, was_corrected
                                      FROM ml.recognition_event WHERE id = :id"""),
                             {"id": recognition}).one()  # fmt: skip
    assert (event.chosen_label, float(event.confirmed_g), event.was_corrected) == (
        "food101/risotto",
        180.0,
        True,
    )
    recent = client.get("/v1/foods/recent", headers=headers).json()["items"]
    assert [(r["name"], r["last_quantity_g"]) for r in recent] == [("Rice, white, cooked", 180.0)]

    # An edit that doesn't name a label (the app's meal editor) keeps the user's correction.
    meal_id = new_id()
    first = _item(rice, 180, recognition_id=str(recognition), chosen_label="food101/risotto")
    assert _put(client, headers, meal_id, _meal([first], source="photo")).status_code == 201
    edited = {k: v for k, v in first.items() if k != "chosen_label"} | {"quantity_g": 200}
    again = _put(client, headers, meal_id, _meal([edited], source="photo", row_version=1))
    assert again.status_code == 200
    with db.engine.connect() as conn:
        event = conn.execute(text("""SELECT chosen_label, confirmed_g
                                      FROM ml.recognition_event WHERE id = :id"""),
                             {"id": recognition}).one()  # fmt: skip
    assert (event.chosen_label, float(event.confirmed_g)) == ("food101/risotto", 200.0)


# ---- reads and deletes ----


def test_history_pages_newest_first_without_overlap(setup):
    _, client, headers, _, _, rice, _ = setup
    made = []
    for hour in range(5):
        meal_id = new_id()
        made.append(str(meal_id))
        _put(
            client, headers, meal_id, _meal([_item(rice)], occurred_at=f"2026-11-02T0{hour}:00:00Z")
        )
    seen, cursor = [], None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = client.get("/v1/meals", headers=headers, params=params).json()
        seen += [m["id"] for m in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == list(reversed(made))
    bad = client.get("/v1/meals", headers=headers, params={"cursor": "not-a-cursor"})
    assert (bad.status_code, bad.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


def test_a_day_lists_its_meals_and_a_chart_reads_up_to_92_days(setup):
    _, client, headers, _, _, rice, lentils = setup
    _put(client, headers, new_id(), _meal([_item(rice)]))
    _put(client, headers, new_id(), _meal([_item(lentils)], occurred_at="2026-11-04T12:00:00Z"))
    day = _day(client, headers)
    assert (len(day["meals"]), day["summary"]["kcal"]) == (1, 130.0)
    chart = client.get(
        "/v1/days", headers=headers, params={"from": "2026-11-01", "to": "2026-11-30"}
    )
    assert [(d["date"], d["kcal"]) for d in chart.json()["days"]] == [
        ("2026-11-02", 130.0),
        ("2026-11-04", 116.0),
    ]
    too_long = client.get(
        "/v1/days", headers=headers, params={"from": "2026-01-01", "to": "2026-12-31"}
    )
    assert too_long.status_code == 422


def test_deleting_a_meal_recomputes_its_day_and_leaves_a_tombstone(setup):
    _, client, headers, db, user_id, rice, _ = setup
    meal_id = new_id()
    _put(client, headers, meal_id, _meal([_item(rice)]))
    assert client.delete(f"/v1/meals/{meal_id}", headers=headers).status_code == 204
    assert client.get(f"/v1/meals/{meal_id}", headers=headers).status_code == 404
    assert client.delete(f"/v1/meals/{meal_id}", headers=headers).status_code == 404
    assert _day(client, headers)["summary"] == {**_day(client, headers)["summary"], "kcal": 0.0,
                                                "meal_count": 0}  # fmt: skip
    with db.engine.connect() as conn:
        tombstone = conn.execute(text("SELECT entity FROM ops.sync_tombstone WHERE entity_id = :i"),
                                 {"i": meal_id}).scalar()  # fmt: skip
    assert tombstone == "meal"


def test_another_users_meal_is_not_found(setup):
    _, client, headers, _, _, rice, _ = setup
    meal_id = new_id()
    _put(client, headers, meal_id, _meal([_item(rice)]))
    other = _register(client, "other@example.com").json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    assert client.get(f"/v1/meals/{meal_id}", headers=other_headers).status_code == 404
    assert client.delete(f"/v1/meals/{meal_id}", headers=other_headers).status_code == 404


def test_db7_ten_parallel_saves_for_one_day_add_up(setup, monkeypatch):
    """DB-7 through the API: the day's summary equals the sum of its meals.

    A pause before the recompute holds each transaction open long enough for the others to
    overlap it; without the day lock, their recomputes would miss each other's meals."""
    from app.nutrition import meals as meal_writes

    original = meal_writes.q.recompute_meal

    def slow_recompute(*args):
        time.sleep(0.05)
        original(*args)

    monkeypatch.setattr(meal_writes.q, "recompute_meal", slow_recompute)
    app, client, headers, db, _, rice, _ = setup
    # The day's row exists first: creating it would serialise the writers by itself. Each
    # meal uses its own food, so the recent-foods row can't serialise them either; only the
    # day lock under test may.
    _put(client, headers, new_id(), _meal([_item(rice, 5)]))
    foods = [_shared(db, f"Food {i}", kcal=100) for i in range(10)]
    barrier, statuses = threading.Barrier(10, timeout=30), []

    def save(food_id: uuid.UUID, grams: float) -> None:
        own_client = app_client(app)
        barrier.wait()
        response = _put(own_client, headers, new_id(), _meal([_item(food_id, grams)]))
        statuses.append(response.status_code)

    threads = [threading.Thread(target=save, args=(foods[i], 10.0 * (i + 1))) for i in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert statuses == [201] * 10
    summary = _day(app_client(app), headers)["summary"]
    expected = round(6.5 + sum(100 * 10 * (i + 1) / 100 for i in range(10)), 1)
    assert (summary["kcal"], summary["meal_count"]) == (expected, 11)


# ---- sync ----


def _backdate(db, interval: str) -> None:
    """Set every meal's updated_at in the past, past the trigger that stamps it on update."""
    with db.engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(text(f"UPDATE nutrition.meal SET updated_at = now() - interval '{interval}'"))


def _pull(client, headers, cursor=None, limit=200):
    params = {"limit": limit, **({"cursor": cursor} if cursor else {})}
    response = client.get("/v1/sync/changes", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_pull_returns_changes_once_and_deletions(setup):
    _, client, headers, db, _, rice, _ = setup
    kept, deleted = new_id(), new_id()
    _put(client, headers, kept, _meal([_item(rice)]))
    _put(client, headers, deleted, _meal([_item(rice)]))
    first = _pull(client, headers)
    assert {m["id"] for m in first["meals"]} == {str(kept), str(deleted)}
    assert first["meals"][0]["items"]  # meals come with their items
    client.delete(f"/v1/meals/{deleted}", headers=headers)
    _backdate(db, "5 minutes")  # past the 2-minute overlap
    later = _pull(client, headers, encode_cursor(datetime.now(UTC) - timedelta(minutes=1)))
    assert later["meals"] == []
    assert [(d["entity"], d["id"]) for d in later["deleted"]] == [("meal", str(deleted))]


def test_db15_a_late_commit_with_an_older_updated_at_still_arrives(setup):
    _, client, headers, db, user_id, rice, _ = setup
    first = _pull(client, headers)
    assert first["meals"] == []
    # A transaction that started before the pull commits after it, carrying an older time.
    meal_id = new_id()
    _put(client, headers, meal_id, _meal([_item(rice)]))
    _backdate(db, "90 seconds")
    assert [m["id"] for m in _pull(client, headers, first["next_cursor"])["meals"]] == [
        str(meal_id)
    ]


def test_paging_ends_even_when_many_meals_share_one_timestamp(setup):
    _, client, headers, db, _, rice, _ = setup
    for _ in range(5):
        _put(client, headers, new_id(), _meal([_item(rice)]))
    _backdate(db, "0 seconds")  # all five share one timestamp
    seen, cursor, pages = [], None, 0
    while True:
        page = _pull(client, headers, cursor, limit=2)
        seen += [m["id"] for m in page["meals"]]
        cursor, pages = page["next_cursor"], pages + 1
        if not page["has_more"] or pages > 10:
            break
    assert (len(seen), len(set(seen)), pages) == (5, 5, 3)


def test_a_tampered_or_foreign_cursor_is_refused(setup):
    _, client, headers, *_ = setup
    good = _pull(client, headers)["next_cursor"]
    body, sig = good.split(".")
    forged = json.dumps({"t": "2020-01-01T00:00:00+00:00", "v": 1}).encode()
    import base64

    tampered = base64.urlsafe_b64encode(forged).decode().rstrip("=") + "." + sig
    for cursor in (tampered, "abc", good + "x"):
        response = client.get("/v1/sync/changes", headers=headers, params={"cursor": cursor})
        assert (response.status_code, response.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


# ---- jobs ----


def test_a_user_sees_only_their_own_jobs_and_never_the_error(setup):
    _, client, headers, db, user_id, *_ = setup
    done, dead = new_id(), new_id()
    with db.engine.begin() as conn:
        for job_id, status, result in (
            (done, "succeeded", '{"resource": "plan", "id": "x"}'),
            (dead, "dead", None),
        ):
            conn.execute(text("""INSERT INTO ops.job (id, kind, payload, user_id, status, result,
                                 last_error) VALUES (:id, 'plan_generate', '{}', :u, :s,
                                 CAST(:r AS jsonb), 'Traceback: secret detail')"""),
                         {"id": job_id, "u": user_id, "s": status, "r": result})  # fmt: skip
    ok = client.get(f"/v1/jobs/{done}", headers=headers).json()
    assert (ok["status"], ok["result"], ok["error"], ok["poll_after_ms"]) == (
        "succeeded", {"resource": "plan", "id": "x"}, None, 1000)  # fmt: skip
    failed = client.get(f"/v1/jobs/{dead}", headers=headers).json()
    assert failed["status"] == "failed" and "secret" not in json.dumps(failed)
    other = _register(client, "other@example.com").json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    assert client.get(f"/v1/jobs/{done}", headers=other_headers).status_code == 404
