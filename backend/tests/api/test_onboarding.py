"""
M6 S6 on Postgres: the onboarding chat (prd/05 §9, prd/02 §5.4) with a scripted model, and
`POST /onboarding/complete`.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from app.coach import onboarding
from app.core.problems import ApiError
from app.core.uuid7 import new_id
from app.engine import personalise
from app.engine import service as engine
from tests.api.test_coach_chat import JSON, WORKER, _reply, _scalar, _send, _sql
from tests.api.test_coach_chat import coach as coach  # noqa: F401 (the fixture)
from tests.api.test_personalise_swap import _pro
from tests.api.test_plans import PROFILE

PATH = "/v1/onboarding/messages"
SSE = {"Accept": "text/event-stream"}
ED = {"instrument": "ed_screen", "instrument_version": "2026-dev1"}
PARQ = {"instrument": "parq_plus", "instrument_version": "2026-dev1"}


def _say(client, headers, content="Hi!", accept=JSON):  # type: ignore[no-untyped-def]
    return client.post(
        PATH,
        headers={**headers, **accept, "Idempotency-Key": str(uuid.uuid4())},
        json={"content": content},
    )


def _draft_call(tool_id: str, **fields: Any) -> dict[str, Any]:
    return {"id": tool_id, "name": "update_profile_draft", "input": fields}


def _events(text: str) -> list[tuple[str, dict[str, Any]]]:
    return [
        (b.split("\n")[0].removeprefix("event: "), json.loads(b.split("\n")[1][6:]))
        for b in text.strip().split("\n\n")
        if b.startswith("event:")
    ]


def _used(db, user_id, feature: str) -> int:  # type: ignore[no-untyped-def]
    sql = """SELECT coalesce(sum(used), 0) FROM billing.usage_counter
              WHERE user_id = :u AND feature = :f"""
    return int(_scalar(db, user_id, sql, f=feature))


def _screen(client, headers, form: dict[str, Any], yes: int, total: int):  # type: ignore[no-untyped-def]
    answers = {f"q{i + 1}": i < yes for i in range(total)}
    r = client.post("/v1/me/screenings", headers=headers, json={**form, "answers": answers})
    assert r.status_code == 201, r.text


def _both_screenings(client, headers, ed_yes: int = 0) -> None:  # type: ignore[no-untyped-def]
    _screen(client, headers, PARQ, 0, 7)
    _screen(client, headers, ED, ed_yes, 5)


def _payload(**over: Any) -> dict[str, Any]:
    body = {
        "profile": {**PROFILE, "goal": "build_muscle", "coaching_style": "direct"},
        "injuries": [{"id": str(new_id()), "body_region": "knee", "side": "left",
                      "severity": "mild"}],  # fmt: skip
        "food_exclusions": [{"id": str(new_id()), "kind": "allergy", "item": "Peanut"}],
        "weight": {"id": str(new_id()), "weight_kg": 82.5,
                   "measured_at": datetime.now(UTC).isoformat(), "timezone": "UTC"},  # fmt: skip
    }
    body.update(over)
    return body


def _complete(client, headers, **over: Any):  # type: ignore[no-untyped-def]
    return client.post("/v1/onboarding/complete", headers=headers, json=_payload(**over))


# ---- G3: the chat ----


def test_chat_runs_in_epoch_zero_and_streams_the_draft(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(
        _reply("Hi, I'm an AI coach.",
               tools=[_draft_call("t1", goal="build_muscle", training_days_per_week=3)]),
        _reply("Nice. How long can a session be?"),
    )  # fmt: skip
    r = _say(client, headers, "I want to get stronger, 3 days a week", accept=SSE)
    assert r.status_code == 200
    events = _events(r.text)
    drafts = [d for e, d in events if e == "profile_draft"]
    assert drafts == [{
        "profile": {"goal": "build_muscle", "training_days_per_week": 3},
        "missing": ["experience", "session_minutes", "training_location", "activity_level",
                    "current_weight_kg"],
    }]  # fmt: skip
    assert events[-1][0] == "message.completed"

    first = model.calls[0]
    assert first["model"] == "claude-sonnet-5-5"  # the onboarding route
    assert first["system"][0]["text"] == onboarding.PROMPT
    assert [t["name"] for t in first["tools"]] == ["update_profile_draft"]
    assert first["messages"][0]["content"][0]["text"] == "I want to get stronger, 3 days a week"
    result = model.calls[1]["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and json.loads(result["content"])["saved"] is True

    state = _sql(db, user_id, """SELECT epoch_no, epoch_started_at, epoch_prompt_version
                                  FROM coach.context_state WHERE user_id = :u""").one()  # fmt: skip
    assert state.epoch_no == 0 and state.epoch_started_at is not None
    assert state.epoch_prompt_version.startswith("onboarding_system_v1:")
    assert _used(db, user_id, "onboarding_message") == 1
    assert _used(db, user_id, "coach_message") == 0
    sql = "SELECT DISTINCT feature FROM ops.ai_usage_event WHERE user_id = :u"
    assert _sql(db, user_id, sql, role=WORKER).scalars().all() == ["onboarding"]


def test_chat_draft_builds_up_and_status_reports_it(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _, use = coach
    use(
        _reply("", tools=[_draft_call("t1", goal="lose_fat", current_weight_kg=90)]),
        _reply("Got it."),
        _reply("", tools=[_draft_call("t2", goal="recomp", experience="beginner")]),
        _reply("Thanks."),
    )
    assert _say(client, headers, "lose fat, I'm 90 kg").status_code == 200
    assert _say(client, headers, "actually both, and I'm new").status_code == 200
    status = client.get("/v1/onboarding", headers=headers).json()
    assert status["draft"] == {"goal": "recomp", "current_weight_kg": 90.0,
                               "experience": "beginner"}  # fmt: skip
    assert status["missing"] == ["training_days_per_week", "session_minutes",
                                 "training_location", "activity_level"]  # fmt: skip
    assert status["user_messages"] == 2 and status["max_user_messages"] == 30
    assert status["completed"] is False and status["screenings_done"] == []


def test_chat_replays_epoch_zero_exactly(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _, use = coach
    model = use(_reply("Hello!"), _reply("Again."))
    assert _say(client, headers, "one").status_code == 200
    assert _say(client, headers, "two").status_code == 200
    sent = model.calls[0]["messages"]
    assert model.calls[1]["messages"][: len(sent)] == sent  # append-only (§4.2)


def test_chat_a_bad_draft_is_an_error_turn_and_no_event(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _, use = coach
    model = use(_reply("", tools=[_draft_call("t1", goal="get_rich")]), _reply("Sorry."))
    r = _say(client, headers, "hi", accept=SSE)
    assert "profile_draft" not in [e for e, _ in _events(r.text)]
    result = model.calls[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True and "goal" in result["content"]
    assert client.get("/v1/onboarding", headers=headers).json()["draft"] == {}


def test_chat_stops_at_the_message_cap(coach, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    monkeypatch.setattr(onboarding, "MAX_USER_MESSAGES", 2)
    use(_reply("A."), _reply("B."), _reply("never"))
    assert _say(client, headers, "one").status_code == 200
    assert _say(client, headers, "two").status_code == 200
    r = _say(client, headers, "three")
    assert r.status_code == 429
    details = r.json()["error"]["details"]
    assert details["reason"] == "onboarding_limit" and details["options"] == ["skip_to_form"]
    assert _used(db, user_id, "onboarding_message") == 2  # the refused one spent nothing


def test_chat_has_its_own_monthly_allowance(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_reply("A."))
    r = _say(client, headers)
    assert r.json()["usage"] == {"used": 1, "limit": 60, "bonus": 0}
    sql = """SELECT period_start FROM billing.usage_counter
              WHERE user_id = :u AND feature = 'onboarding_message'"""
    period = _scalar(db, user_id, sql)
    assert period.day == 1


def test_chat_then_the_coach_opens_epoch_one_and_onboarding_is_closed(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_reply("Welcome."), _reply("Coach here."))
    assert _say(client, headers, "hello").status_code == 200
    assert _send(client, headers, "now the coach").status_code == 200
    assert _scalar(db, user_id, "SELECT epoch_no FROM coach.context_state WHERE user_id = :u") == 1
    coach_first = model.calls[1]["messages"]
    assert coach_first[0]["content"][0]["text"].startswith("<context_snapshot ")
    assert len(coach_first) == 3  # epoch 0 isn't replayed into the coach's chat
    r = _say(client, headers, "more onboarding?")
    assert r.status_code == 409 and r.json()["error"]["code"] == "ONBOARDING_COMPLETE"


# ---- G4: completion ----


def test_complete_needs_both_screenings_and_writes_nothing(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    _screen(client, headers, ED, 0, 5)
    r = _complete(client, headers)
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "CONFIRMATION_REQUIRED"
    assert err["details"] == {"confirm_field": "screenings", "missing": ["parq_plus"]}
    for table in ("coach.profile", "coach.injury", "coach.food_exclusion", "body.weight_entry",
                  "nutrition.target"):  # fmt: skip
        assert _scalar(db, user_id, f"SELECT count(*) FROM {table} WHERE user_id = :u") == 0


def test_complete_writes_everything_in_one_go_and_a_starter_plan(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    _both_screenings(client, headers)
    r = _complete(client, headers)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["plan_problem"] is None and body["restrictions"] == []
    assert body["targets"]["kcal"] > 1000
    profile = _sql(db, user_id, """SELECT goal, coaching_style, onboarding_completed_at,
                                          safety_restrictions FROM coach.profile
                                    WHERE user_id = :u""").one()  # fmt: skip
    assert (profile.goal, profile.coaching_style) == ("build_muscle", "direct")
    assert profile.onboarding_completed_at is not None
    injury = _sql(
        db, user_id, "SELECT body_region, side, source FROM coach.injury WHERE user_id = :u"
    ).one()
    assert tuple(injury) == ("knee", "left", "onboarding")
    item = _scalar(db, user_id, "SELECT item FROM coach.food_exclusion WHERE user_id = :u")
    assert item == "peanut"
    kg = _scalar(db, user_id, "SELECT weight_kg FROM body.weight_entry WHERE user_id = :u")
    assert float(kg) == 82.5
    target = _sql(
        db, user_id, "SELECT kcal, plan_id FROM nutrition.target WHERE user_id = :u"
    ).one()
    assert float(target.kcal) == body["targets"]["kcal"] and target.plan_id is None
    plan = _sql(db, user_id, "SELECT id, kind, status FROM training.plan WHERE user_id = :u").one()
    assert (str(plan.id), plan.kind, plan.status) == (body["plan_id"], "starter", "draft")
    assert body["plan_job_id"] is not None
    status = client.get("/v1/onboarding", headers=headers).json()
    assert status["completed"] is True
    assert status["screenings_done"] == ["ed_screen", "parq_plus"]
    again = _complete(client, headers)
    assert again.status_code == 409 and again.json()["error"]["code"] == "ONBOARDING_COMPLETE"
    r = _say(client, headers, "hi")
    assert r.status_code == 409 and r.json()["error"]["code"] == "ONBOARDING_COMPLETE"


def test_complete_carries_the_screenings_and_chat_safety_restrictions(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    _both_screenings(client, headers, ed_yes=2)  # positive: no profile yet to restrict
    _sql(db, user_id, """INSERT INTO coach.safety_event (user_id, id, category, action, detector)
                          VALUES (:u, :id, 'pregnancy', 'resources_shown', 'prescreen')""",
         id=new_id())  # fmt: skip
    r = _complete(client, headers, profile={**PROFILE, "goal": "maintain"})
    assert r.status_code == 201, r.text
    expected = ["no_calorie_nudges", "no_weight_loss_targets", "pregnancy_mode"]
    assert r.json()["restrictions"] == expected
    got = _scalar(db, user_id, "SELECT safety_restrictions FROM coach.profile WHERE user_id = :u")
    assert got == expected


def test_complete_keeps_a_form_profile_and_its_restrictions(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    assert client.put("/v1/me/profile", headers=headers, json=PROFILE).status_code == 201
    _both_screenings(client, headers, ed_yes=2)  # restricts the existing profile at once
    r = _complete(client, headers, profile={**PROFILE, "goal": "get_fit"})
    assert r.status_code == 201, r.text
    row = _sql(db, user_id, """SELECT goal, row_version, safety_restrictions FROM coach.profile
                                WHERE user_id = :u""").one()  # fmt: skip
    assert row.goal == "get_fit" and row.row_version == 2
    assert row.safety_restrictions == ["no_calorie_nudges", "no_weight_loss_targets"]


def test_complete_for_pro_queues_the_personalised_plan(person, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    _pro(db, user_id)
    monkeypatch.setattr(personalise, "enabled", lambda: True)
    _both_screenings(client, headers)
    r = _complete(client, headers)
    assert r.status_code == 201, r.text
    job = _sql(db, user_id, "SELECT kind, status FROM ops.job WHERE id = :id", role=WORKER,
               id=r.json()["plan_job_id"]).one()  # fmt: skip
    assert (job.kind, job.status) == (personalise.JOB_KIND, "queued")


def test_complete_without_a_plan_still_sets_the_person_up(person, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person

    def no_template(*args: Any, **kwargs: Any) -> Any:
        raise ApiError("PLAN_VALIDATION_FAILED", details={"violations": [{"rule": "template"}]})

    monkeypatch.setattr(engine, "generate_plan", no_template)
    _both_screenings(client, headers)
    r = _complete(client, headers)
    assert r.status_code == 201, r.text
    assert r.json()["plan_id"] is None
    assert r.json()["plan_problem"]["code"] == "PLAN_VALIDATION_FAILED"
    done = _scalar(
        db, user_id, "SELECT onboarding_completed_at FROM coach.profile WHERE user_id = :u"
    )
    assert done is not None


def test_complete_refuses_an_old_client_id(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    _both_screenings(client, headers)
    r = _complete(client, headers, weight={**_payload()["weight"], "id": str(uuid.uuid4())})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_CLIENT_ID"
