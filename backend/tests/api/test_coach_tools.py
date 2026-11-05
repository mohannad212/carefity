"""
M6 S3 against Postgres 17: every coach tool on a real user with a plan (prd/05 §6, FR-C4);
proposals checked by the engine, accepted in place and undone (C3); chips undone within 5
minutes; and a tool called from the chat.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.coach.tools.base import ToolUser
from app.coach.tools.registry import CoachToolbox
from app.core.uuid7 import new_id
from tests.api.test_coach_chat import ScriptedModel, _reply, _send
from tests.api.test_personalise_swap import _pro
from tests.api.test_plans import _generate, _ready

BOX = CoachToolbox()
LATEST_TARGET = """SELECT kcal, method, inputs, effective_from FROM nutrition.target
                    WHERE user_id = :u ORDER BY effective_from DESC LIMIT 1"""
NONE5 = {"plan_exercise_id": None, "replacement_exercise_slug": None, "sets_delta": None,
         "from_day": None, "to_day": None}  # fmt: skip


@pytest.fixture
def planned(person):  # type: ignore[no-untyped-def]
    """A user with a profile, a weight and an active starter plan."""
    client, headers, user_id, db = _ready(person)
    plan_id = _generate(client, headers, "onboarding").json()["plan_id"]
    assert client.post(f"/v1/plans/{plan_id}/activate", headers=headers).status_code == 200
    return client, headers, user_id, db


def _user(user_id: uuid.UUID, tier: str = "free", units: str = "imperial") -> ToolUser:
    return ToolUser(user_id, tier, units, "UTC")


def _run(db, user: ToolUser, name: str, args: dict[str, Any], now=None):  # type: ignore[no-untyped-def]
    out = BOX.run(db, user, name, args, now or datetime.now(UTC))
    return out, json.loads(out.content)


def _one(db, user_id, sql, **params):  # type: ignore[no-untyped-def]
    with db.transaction(user_id) as conn:
        return conn.execute(text(sql), {"u": user_id, **params}).one_or_none()


# ---- reads ----


def test_get_today_and_get_plan(planned) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    out, today = _run(db, _user(user_id), "get_today", {})
    assert not out.is_error
    assert today["eaten"]["kcal"] == 0 and today["targets"]["kcal"] > 1000
    assert today["remaining"]["kcal"] == today["targets"]["kcal"]
    assert today["coach_messages_left_today"] == 5

    _, plan = _run(db, _user(user_id), "get_plan", {"week": "current", "include_exercises": True})
    assert plan["plan"] and plan["weeks"] == 4 and plan["current_week"] >= 1
    nxt = _run(db, _user(user_id), "get_plan", {"week": "next", "include_exercises": False})[1]
    assert nxt["week"] == plan["week"] + 1
    week1 = _run(db, _user(user_id), "get_plan", {"week": "1", "include_exercises": True})[1]
    first = week1["sessions"][0]["exercises"][0]
    assert {"plan_exercise_id", "slug", "sets", "reps", "suggested_load"} <= set(first)


def test_get_trends_with_logged_days_and_weigh_ins(planned) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    _, empty = _run(db, _user(user_id), "get_trends", {"range_days": 7})
    assert empty["macro_gaps"] is None and "logged days" in empty["macro_gaps_note"]
    today = datetime.now(UTC).date()
    with db.transaction(user_id) as conn:
        for i in range(1, 5):
            # PUT /meals keeps nutrition.daily_summary (app/db/queries/meals.py); the test
            # writes the day's totals directly.
            conn.execute(
                text("""INSERT INTO nutrition.daily_summary (user_id, local_date, kcal, protein_g,
                            carbs_g, fat_g, meal_count)
                        VALUES (:u, :d, 2000, 80, 300, 50, 2)"""),
                {"u": user_id, "d": today - timedelta(days=i)},
            )
            conn.execute(
                text("""INSERT INTO body.weight_entry (user_id, id, measured_at, local_date,
                            weight_kg, source)
                        VALUES (:u, :id, :at, :d, :kg, 'manual')"""),
                {"u": user_id, "id": new_id(), "at": datetime.now(UTC) - timedelta(days=2 * i),
                 "d": today - timedelta(days=2 * i), "kg": 70 + 0.2 * i},
            )  # fmt: skip
    _, t = _run(db, _user(user_id), "get_trends", {"range_days": 30})
    assert t["intake"]["days_logged"] == 4 and t["intake"]["average_kcal"] is not None
    assert t["weight"]["change_per_week"]["kg"] < 0  # losing: older weigh-ins were heavier
    assert "lb/week" in t["weight"]["change_per_week"]["display"]  # imperial (C2)
    assert {g["macro"] for g in t["macro_gaps"]} == {"protein", "carbs", "fat"}


def test_history_exercises_and_food(planned) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    _, unknown = _run(db, _user(user_id), "get_exercise_history",
                      {"exercise_slug": "nope", "limit": None})  # fmt: skip
    assert unknown["error"] == "unknown_exercise"
    _, hist = _run(db, _user(user_id), "get_exercise_history",
                   {"exercise_slug": "goblet_squat", "limit": 3})  # fmt: skip
    assert hist["sets"] == [] and hist["best_estimated_1rm"] is None

    args = {"pattern": "squat", "muscle": None, "equipment": None, "avoid_regions": None,
            "limit": 8}  # fmt: skip
    _, before = _run(db, _user(user_id), "find_exercises", args)
    assert before["exercises"]
    _run(db, _user(user_id), "record_injury",
         {"body_region": "knee", "side": "left", "severity": "severe", "note": None})  # fmt: skip
    _, after = _run(db, _user(user_id), "find_exercises", args)
    assert len(after["exercises"]) < len(before["exercises"])  # knee-loading squats left out
    none = _run(db, _user(user_id), "find_exercises", {**args, "pattern": None})[1]
    assert none["error"] == "pattern_or_muscle_required"

    out, food = _run(db, _user(user_id), "lookup_food", {"query": "apple", "quantity_g": 150})
    assert not out.is_error and food["query"] == "apple" and isinstance(food["results"], list)


# ---- writes and their undo ----


def test_log_weight_converts_pounds_and_can_be_undone(planned) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    today = datetime.now(UTC).date().isoformat()
    out, body = _run(db, _user(user_id), "log_weight",
                     {"value": 165, "unit": "lb", "measured_on": today})  # fmt: skip
    assert body["logged"]["kg"] == 74.8 and body["logged"]["display"] == "165.0 lb"
    assert out.action is not None and out.action["type"] == "weight_logged"
    wid = out.action["id"]
    row = _one(db, user_id, "SELECT weight_kg, source FROM body.weight_entry WHERE id = :id",
               id=wid)  # fmt: skip
    assert (float(row.weight_kg), row.source) == (74.84, "manual")
    undo = {"type": "weight_logged", "id": wid}
    assert client.post("/v1/coach/undo", headers=headers, json=undo).status_code == 204
    again = client.post("/v1/coach/undo", headers=headers, json=undo)
    assert again.status_code == 409 and again.json()["error"]["code"] == "UNDO_NOT_AVAILABLE"
    _, bad = _run(db, _user(user_id), "log_weight", {"value": 900, "unit": "kg",
                                                      "measured_on": today})  # fmt: skip
    assert bad["error"] == "invalid_input"


def test_injuries_exclusions_and_memory(planned) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    out, inj = _run(db, _user(user_id), "record_injury",
                    {"body_region": "knee", "side": "left", "severity": "mild",
                     "note": "sore after runs"})  # fmt: skip
    row = _one(db, user_id, "SELECT source, severity FROM coach.injury WHERE id = :id",
               id=inj["injury_id"])  # fmt: skip
    assert (row.source, row.severity) == ("coach_chat", "mild")
    assert "affected_exercises" in inj
    _, res = _run(db, _user(user_id), "resolve_injury", {"injury_id": inj["injury_id"]})
    assert res["resolved"] == "knee"
    undo = {"type": "injury_resolved", "id": inj["injury_id"]}
    assert client.post("/v1/coach/undo", headers=headers, json=undo).status_code == 204
    reopened = _one(db, user_id, "SELECT resolved_on FROM coach.injury WHERE id = :id",
                    id=inj["injury_id"])  # fmt: skip
    assert reopened.resolved_on is None

    first = _run(db, _user(user_id), "record_food_exclusion", {"kind": "allergy", "item": "Peanut"})
    assert first[1]["recorded"] == "peanut (allergy)" and first[0].action is not None
    twice = _run(db, _user(user_id), "record_food_exclusion", {"kind": "allergy", "item": "peanut"})
    assert twice[1]["already_known"] is True and twice[0].action is None

    out, mem = _run(db, _user(user_id), "remember", {"kind": "schedule", "content": "trains 6am"})
    facts = client.get("/v1/coach/memory", headers=headers).json()["facts"]
    assert [f["content"] for f in facts] == ["trains 6am"]
    _, gone = _run(db, _user(user_id), "forget", {"memory_id": mem["memory_id"]})
    assert gone == {"forgotten": mem["memory_id"]}


def test_memory_holds_fifty_and_replaces_the_oldest_other(planned) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    with db.transaction(user_id) as conn:
        for i in range(50):
            conn.execute(
                text("""INSERT INTO coach.memory_fact (user_id, id, kind, content, created_at)
                        VALUES (:u, :id, :kind, :c, now() - make_interval(mins => :m))"""),
                {"u": user_id, "id": new_id(), "kind": "other" if i in (3, 7) else "preference",
                 "c": f"fact {i}", "m": 100 - i},
            )  # fmt: skip
    _, body = _run(db, _user(user_id), "remember", {"kind": "goal", "content": "a 5k in May"})
    old = _one(db, user_id, "SELECT content FROM coach.memory_fact WHERE id = :id",
               id=body["replaced_memory_id"])  # fmt: skip
    assert old.content == "fact 3"  # the oldest 'other'
    count = _one(db, user_id, """SELECT count(*) AS n FROM coach.memory_fact
                                  WHERE user_id = :u AND superseded_at IS NULL""")  # fmt: skip
    assert count.n == 50


def test_schedule_checkin_and_flag_safety(planned) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    pro = _user(user_id, "pro")
    later = (datetime.now(UTC) + timedelta(days=1)).replace(hour=8, minute=30)
    when = later.strftime("%Y-%m-%dT%H:%M")
    out, ok = _run(db, pro, "schedule_checkin", {"local_datetime": when, "topic": "leg day"})
    assert "scheduled_for" in ok and out.action["type"] == "checkin_scheduled"
    _, twice = _run(db, pro, "schedule_checkin", {"local_datetime": when, "topic": "again"})
    assert twice["error"] == "already_scheduled"
    _, past = _run(db, pro, "schedule_checkin",
                   {"local_datetime": "2020-01-01T08:00", "topic": "x"})  # fmt: skip
    assert past["error"] == "bad_time"

    _, flagged = _run(db, _user(user_id), "flag_safety",
                      {"category": "medical_red_flag", "summary": "chest pain"})  # fmt: skip
    assert flagged["recorded"] is True
    ev = _one(db, user_id, "SELECT category, detector FROM coach.safety_event WHERE user_id = :u")
    assert (ev.category, ev.detector) == ("medical_red_flag", "model_flag")


def test_a_crashing_tool_is_an_error_result(planned, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    from app.coach.tools import registry

    def boom(*_a: Any) -> Any:
        raise RuntimeError("bug")

    monkeypatch.setitem(registry.READS, "get_today", boom)
    out, body = _run(db, _user(user_id), "get_today", {})
    assert out.is_error and body["error"] == "tool_failed"


# ---- proposals (C3) ----


def _first_exercise(db, user_id):  # type: ignore[no-untyped-def]
    return _one(
        db, user_id,
        """SELECT pe.id, pe.sets, e.slug FROM training.plan_exercise pe
             JOIN training.plan_session s ON s.user_id = pe.user_id AND s.id = pe.plan_session_id
             JOIN training.plan p ON p.user_id = s.user_id AND p.id = s.plan_id
             JOIN training.exercise e ON e.id = pe.exercise_id
            WHERE pe.user_id = :u AND p.status = 'active'
            ORDER BY s.week_no DESC, s.day_no, pe.position LIMIT 1""",
    )  # fmt: skip


def test_a_swap_proposal_is_checked_accepted_in_place_and_undone(planned) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    _pro(db, user_id)
    pe = _first_exercise(db, user_id)
    plan_before = client.get("/v1/plans/active", headers=headers).json()
    out, body = _run(db, _user(user_id, "pro"), "propose_plan_change",
                     {"change_type": "swap_exercise",
                      "details": {**NONE5, "plan_exercise_id": str(pe.id)},
                      "reason": "no barbell at home"})  # fmt: skip
    assert body["ok"] is True and "→" in body["summary"]
    assert out.action["type"] == "plan_change_proposed"
    unchanged = _one(db, user_id, "SELECT exercise_id FROM training.plan_exercise WHERE id = :id",
                     id=pe.id)  # fmt: skip
    pending = client.get("/v1/coach/proposals?status=pending", headers=headers).json()
    [prop] = pending["proposals"]
    assert prop["kind"] == "swap_exercise" and prop["undo_until"] is None

    accepted = client.post(f"/v1/coach/proposals/{prop['id']}/accept", headers=headers)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted" and accepted.json()["undo_until"]
    swapped = _one(db, user_id, "SELECT exercise_id FROM training.plan_exercise WHERE id = :id",
                   id=pe.id)  # fmt: skip
    assert swapped.exercise_id != unchanged.exercise_id
    plan_after = client.get("/v1/plans/active", headers=headers).json()
    assert [s["id"] for s in plan_after["sessions"]] == [s["id"] for s in plan_before["sessions"]]
    again = client.post(f"/v1/coach/proposals/{prop['id']}/accept", headers=headers)
    assert again.status_code == 409 and again.json()["error"]["code"] == "PROPOSAL_NOT_PENDING"

    undone = client.post(f"/v1/coach/proposals/{prop['id']}/undo", headers=headers)
    assert undone.status_code == 200 and undone.json()["status"] == "undone"
    back = _one(db, user_id, "SELECT exercise_id FROM training.plan_exercise WHERE id = :id",
                id=pe.id)  # fmt: skip
    assert back.exercise_id == unchanged.exercise_id


def _widen_sets(db) -> None:  # type: ignore[no-untyped-def]
    """Every published template allows 1 to 6 sets per slot (the test database only)."""
    with db.engine.begin() as conn:
        for row in conn.execute(text("SELECT id, body FROM training.program_template")).all():
            body = row.body
            for day in body["days"]:
                for slot in day["slots"]:
                    slot["sets"] = [1, 6]
            conn.execute(
                text(
                    "UPDATE training.program_template SET body = CAST(:b AS jsonb) WHERE id = :id"
                ),
                {"b": json.dumps(body), "id": row.id},
            )


def test_set_day_and_deload_proposals(planned) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    _pro(db, user_id)
    pro = _user(user_id, "pro")
    pe = _first_exercise(db, user_id)
    sets_args = {"change_type": "adjust_sets",
                 "details": {**NONE5, "plan_exercise_id": str(pe.id), "sets_delta": 1},
                 "reason": "short on time"}  # fmt: skip
    _, fixed = _run(db, pro, "propose_plan_change", sets_args)
    # The development templates fix each slot's sets ([3, 3]): V11 refuses, and says why.
    assert fixed["ok"] is False and "outside the template" in fixed["violations"][0]
    _widen_sets(db)
    _, more = _run(db, pro, "propose_plan_change", sets_args)
    assert more["ok"] is False and "above" in more["violations"][0]  # V7's weekly maximum
    sets_args["details"]["sets_delta"] = -1  # type: ignore[index]
    _, sets = _run(db, pro, "propose_plan_change", sets_args)
    assert sets["ok"] is True, sets
    ok = client.post(f"/v1/coach/proposals/{sets['proposal_id']}/accept", headers=headers)
    assert ok.status_code == 200, ok.text
    after = _one(db, user_id, "SELECT sets FROM training.plan_exercise WHERE id = :id", id=pe.id)
    assert after.sets == pe.sets - 1
    assert client.post(f"/v1/coach/proposals/{sets['proposal_id']}/undo",
                       headers=headers).status_code == 200  # fmt: skip
    assert _one(db, user_id, "SELECT sets FROM training.plan_exercise WHERE id = :id",
                id=pe.id).sets == pe.sets  # fmt: skip

    _, same = _run(db, pro, "propose_plan_change",
                   {"change_type": "move_session",
                    "details": {**NONE5, "from_day": 1, "to_day": 1}, "reason": "x"})  # fmt: skip
    assert same["ok"] is False and same["violations"]
    _, missing = _run(db, pro, "propose_plan_change",
                      {"change_type": "adjust_sets", "details": NONE5, "reason": "x"})  # fmt: skip
    assert missing["error"] == "missing_details"

    _, deload = _run(db, pro, "propose_plan_change",
                     {"change_type": "deload_week", "details": NONE5,
                      "reason": "tired"})  # fmt: skip
    if deload["ok"]:
        accepted = client.post(
            f"/v1/coach/proposals/{deload['proposal_id']}/accept", headers=headers
        )
        assert accepted.status_code == 200, accepted.text
        declined = client.post(
            f"/v1/coach/proposals/{deload['proposal_id']}/decline", headers=headers
        )
        assert declined.status_code == 409
    else:
        assert deload["violations"]  # the last week of a block has no next week


def test_a_target_proposal_moves_100_kcal_with_the_engines_macros(planned) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    _pro(db, user_id)
    before = _one(db, user_id, LATEST_TARGET)
    _, body = _run(db, _user(user_id, "pro"), "propose_target_change",
                   {"direction": "up", "reason": "always hungry"})  # fmt: skip
    assert body["ok"] is True and f"{int(before.kcal):,} → {int(before.kcal) + 100:,}" in (
        body["summary"]
    )
    ok = client.post(f"/v1/coach/proposals/{body['proposal_id']}/accept", headers=headers)
    assert ok.status_code == 200, ok.text
    now = _one(db, user_id, LATEST_TARGET)
    assert (int(now.kcal), now.method) == (int(before.kcal) + 100, "manual")
    assert now.inputs["formula"] and now.inputs["source"] == "coach_proposal"  # F15
    assert client.post(f"/v1/coach/proposals/{body['proposal_id']}/undo",
                       headers=headers).status_code == 200  # fmt: skip
    restored = _one(db, user_id, LATEST_TARGET)
    assert int(restored.kcal) == int(before.kcal)


def test_a_proposal_for_an_old_plan_expires(planned) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    _pro(db, user_id)
    pe = _first_exercise(db, user_id)
    _, body = _run(db, _user(user_id, "pro"), "propose_plan_change",
                   {"change_type": "swap_exercise",
                    "details": {**NONE5, "plan_exercise_id": str(pe.id)},
                    "reason": "x"})  # fmt: skip
    newer = _generate(client, headers).json()["plan_id"]
    assert client.post(f"/v1/plans/{newer}/activate", headers=headers).status_code == 200
    late = client.post(f"/v1/coach/proposals/{body['proposal_id']}/accept", headers=headers)
    assert late.status_code == 409
    assert late.json()["error"]["details"] == {"status": "expired", "reason": "plan_changed"}


# ---- from the chat ----


def test_a_tool_called_in_the_chat_shows_its_chip(planned, app) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    # Yesterday is in the past in every time zone the test user might have.
    today = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    model = ScriptedModel(
        _reply(tools=[{"id": "t1", "name": "log_weight",
                       "input": {"value": 70.5, "unit": "kg", "measured_on": today}}]),  # fmt: skip
        _reply("Logged it."),
    )
    app.state.coach_model = model
    r = _send(client, headers, "I weighed 70.5 kg this morning")
    assert r.status_code == 200, r.text
    [action] = r.json()["actions"]
    assert action["type"] == "weight_logged" and action["undo"]["type"] == "weight_logged"
    result = model.calls[1]["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and '"kg":70.5' in result["content"]
    assert len(model.calls[0]["tools"]) == 16
