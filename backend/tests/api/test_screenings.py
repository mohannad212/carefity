"""M6 S6 on Postgres: the screening forms and answers (prd/02 §5.3, prd/01 §4.2) and the foods
to avoid."""

from __future__ import annotations

from typing import Any

from app.core.uuid7 import new_id
from tests.api.test_coach_chat import _scalar, _sql
from tests.api.test_plans import PROFILE

ED = {"instrument": "ed_screen", "instrument_version": "2026-dev1"}
PARQ = {"instrument": "parq_plus", "instrument_version": "2026-dev1"}


def _yes(n: int, total: int = 5) -> dict[str, bool]:
    return {f"q{i + 1}": i < n for i in range(total)}


def _screen(client, headers, form: dict[str, Any], answers: dict[str, Any]):  # type: ignore[no-untyped-def]
    return client.post("/v1/me/screenings", headers=headers, json={**form, "answers": answers})


def test_the_form_comes_with_its_exact_wording(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    r = client.get("/v1/screenings/ed_screen", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["instrument_version"] == "2026-dev1" and body["dev_unreviewed"] is True
    assert len(body["questions"]) == 5 and "scoring" not in body
    assert (
        client.get("/v1/screenings/parq_plus", headers=headers).json()["questions"][0]["id"] == "q1"
    )
    assert client.get("/v1/screenings/astrology", headers=headers).status_code == 422


def test_answers_are_stored_exactly_with_the_result(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    r = _screen(client, headers, PARQ, {**_yes(0, 7), "q4": True})
    assert r.status_code == 201, r.text
    assert r.json() == {
        "result": "refer",
        "flags": ["parq_follow_up"],
        "restrictions": [],
        "message": r.json()["message"],
        "resources_url": None,
    }
    sql = """SELECT instrument, instrument_version, answers, result, flags
               FROM coach.health_screening WHERE user_id = :u"""
    row = _sql(db, user_id, sql).one()
    assert (row.instrument, row.instrument_version, row.result) == (
        "parq_plus",
        "2026-dev1",
        "refer",
    )
    assert row.answers == {**_yes(0, 7), "q4": True} and row.flags == ["parq_follow_up"]


def test_a_positive_ed_screen_restricts_the_profile_in_the_same_transaction(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    assert client.put("/v1/me/profile", headers=headers, json=PROFILE).status_code == 201
    r = _screen(client, headers, ED, _yes(2))
    assert r.status_code == 201
    body = r.json()
    assert body["result"] == "restricted"
    assert body["restrictions"] == ["no_weight_loss_targets", "no_calorie_nudges"]
    assert body["resources_url"] == "https://findahelpline.com"
    got = _scalar(db, user_id, "SELECT safety_restrictions FROM coach.profile WHERE user_id = :u")
    assert got == ["no_calorie_nudges", "no_weight_loss_targets"]
    _screen(client, headers, ED, _yes(3))  # again: no duplicates
    got = _scalar(db, user_id, "SELECT safety_restrictions FROM coach.profile WHERE user_id = :u")
    assert got == ["no_calorie_nudges", "no_weight_loss_targets"]


def test_a_clear_ed_screen_restricts_nothing(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    assert client.put("/v1/me/profile", headers=headers, json=PROFILE).status_code == 201
    assert _screen(client, headers, ED, _yes(1)).json()["result"] == "clear"
    got = _scalar(db, user_id, "SELECT safety_restrictions FROM coach.profile WHERE user_id = :u")
    assert got == []


def test_bad_answers_and_versions_are_refused(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    wrong = _screen(client, headers, {**ED, "instrument_version": "1999"}, _yes(0))
    assert wrong.status_code == 422
    short = _screen(client, headers, ED, {"q1": False})
    assert short.status_code == 422
    fields = {f["field"] for f in short.json()["error"]["details"]["fields"]}
    assert fields == {"answers.q2", "answers.q3", "answers.q4", "answers.q5"}
    assert (
        _scalar(db, user_id, "SELECT count(*) FROM coach.health_screening WHERE user_id = :u") == 0
    )


def test_food_exclusions_upsert_list_and_delete(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    eid = new_id()
    made = client.put(f"/v1/me/food-exclusions/{eid}", headers=headers,
                      json={"kind": "allergy", "item": "  Peanut "})  # fmt: skip
    assert made.status_code == 201 and made.json()["item"] == "peanut"
    again = client.put(f"/v1/me/food-exclusions/{eid}", headers=headers,
                       json={"kind": "intolerance", "item": "peanut"})  # fmt: skip
    assert again.status_code == 200 and again.json()["kind"] == "intolerance"
    dup = client.put(f"/v1/me/food-exclusions/{new_id()}", headers=headers,
                     json={"kind": "intolerance", "item": "Peanut"})  # fmt: skip
    assert dup.status_code == 422
    listed = client.get("/v1/me/food-exclusions", headers=headers).json()["food_exclusions"]
    assert [(e["id"], e["kind"], e["item"]) for e in listed] == [
        (str(eid), "intolerance", "peanut")
    ]
    assert client.delete(f"/v1/me/food-exclusions/{eid}", headers=headers).status_code == 204
    assert client.delete(f"/v1/me/food-exclusions/{eid}", headers=headers).status_code == 404
    assert client.get("/v1/me/food-exclusions", headers=headers).json()["food_exclusions"] == []
