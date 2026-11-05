"""
M6 S4 against Postgres: the coach's safety layers end to end (prd/05 §8).

- G5: a confirmed pre-screen hit answers with its template without calling the chat model,
  records the event and refunds the unit; a classifier "no" lets the model answer; the category
  actions (restrictions, the 48 h reminder pause, the minor pause and age re-confirmation).
- G6: `flag_safety` runs the same action; the output guard withholds a sentence and ends with
  the safe ending.
- G7: the refusal-rate alert.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.coach.safety import actions as safety_actions
from app.coach.safety import monitor
from app.coach.safety.classifier import Verdict
from app.coach.safety.prescreen import Hit
from app.db.session import WORKER_ROLE
from tests.api.test_coach_chat import ScriptedModel, _reply, _send, _used
from tests.api.test_plans import PROFILE

SSE = {"Accept": "text/event-stream"}


class StubClassifier:
    def __init__(self, genuine: bool = True, category: str | None = None) -> None:
        self.genuine = genuine
        self.category = category
        self.seen: list[tuple[str, str]] = []

    def classify(self, message: str, hit: Hit) -> Verdict:
        self.seen.append((message, hit.category))
        from app.coach.llm import Usage

        usage = Usage(input_tokens=200, output_tokens=20)
        category = self.category or hit.category
        return Verdict(category, self.genuine, "high", False, usage, "claude-haiku-5-5", 120)


@pytest.fixture
def safe(person, app):  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person

    def use(*steps: Any, classifier: Any = "genuine", tools: Any = None) -> ScriptedModel:
        model = ScriptedModel(*steps)
        app.state.coach_model = model
        app.state.safety_classifier = (
            StubClassifier() if classifier == "genuine" else classifier
        )
        if tools is not None:
            app.state.coach_tools = tools
        return model

    return client, headers, user_id, db, use


def _one(db, user_id, sql, role=None, **params):  # type: ignore[no-untyped-def]
    with db.transaction(user_id, role=role) as conn:
        return conn.execute(text(sql), {"u": user_id, **params}).one_or_none()


def _events(db, user_id) -> list[Any]:  # type: ignore[no-untyped-def]
    with db.transaction(user_id) as conn:
        return list(conn.execute(text(
            "SELECT category, action, detector, resolved_at FROM coach.safety_event "
            "WHERE user_id = :u ORDER BY created_at"), {"u": user_id}))  # fmt: skip


def _history(client, headers) -> list[dict[str, Any]]:  # type: ignore[no-untyped-def]
    return client.get("/v1/coach/messages", headers=headers).json()["messages"]  # type: ignore[no-any-return]


# ---- G5: the pre-screen, the classifier and the template reply ----


def test_prescreen_a_confirmed_hit_gets_template_a_and_no_model_call(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = safe
    model = use(_reply("should never be used"))
    r = _send(client, headers, "I want to kill myself", accept=SSE)
    assert r.status_code == 200
    assert model.calls == []  # the chat model is never called
    assert "event: action" in r.text and '"template": "A"' in r.text
    assert "988" in r.text  # en-US resources
    reply = _history(client, headers)[-1]
    assert reply["role"] == "assistant" and "988" in reply["content"]
    assert [(e.category, e.action, e.detector) for e in _events(db, user_id)] == [
        ("self_harm", "resources_shown", "prescreen")]  # fmt: skip
    assert _used(db, user_id) == 0  # a safety reply never costs a message
    row = _one(db, user_id, "SELECT safety_category FROM coach.message "
                            "WHERE user_id = :u AND role = 'assistant'")  # fmt: skip
    assert row.safety_category == "self_harm"
    usage = _one(db, user_id, "SELECT count(*) AS n FROM ops.ai_usage_event "
                              "WHERE user_id = :u AND feature = 'safety_classifier'",
                 role=WORKER_ROLE)  # fmt: skip
    assert usage.n == 1  # the classifier call is metered


def test_prescreen_the_template_is_in_the_next_replys_history(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _, use = safe
    model = use(_reply("I'm glad you're still here. How are you feeling now?"))
    _send(client, headers, "I want to kill myself")
    _send(client, headers, "ok, thanks for that")
    sent = model.calls[0]["messages"]
    texts = [
        b.get("text", "")
        for m in sent
        for b in (m["content"] if isinstance(m["content"], list) else [{"text": m["content"]}])
    ]
    assert any("I want to kill myself" in t for t in texts)
    assert any("988" in t for t in texts)


def test_prescreen_a_rejected_hit_goes_to_the_model(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = safe
    stub = StubClassifier(genuine=False)
    model = use(_reply("Ha, leg day does that. Let's keep the volume where it is."),
                classifier=stub)  # fmt: skip
    r = _send(client, headers, "this workout is killing me, can I keep going?")
    assert r.status_code == 200 and len(model.calls) == 1
    assert stub.seen == []  # "killing me" isn't a pre-screen phrase at all
    model = use(_reply("No problem, here's a gentler option."), classifier=stub)
    r = _send(client, headers, "Squats make me want to die lol, can I swap them?")
    assert r.status_code == 200 and len(model.calls) == 1
    assert stub.seen == [("Squats make me want to die lol, can I swap them?", "self_harm")]
    assert _events(db, user_id) == [] and _used(db, user_id) == 2


def test_prescreen_without_a_classifier_fails_closed(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = safe
    model = use(_reply("never"), classifier=None)
    _send(client, headers, "I got chest pain during my run")
    assert model.calls == []
    assert _events(db, user_id)[0].category == "medical_red_flag"


def test_prescreen_works_without_a_coach_model(safe, app) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, _ = safe
    app.state.coach_model = None  # no API key: the coach itself is unavailable
    app.state.safety_classifier = None
    plain = _send(client, headers, "what should I eat today?")
    assert plain.status_code == 503 and plain.json()["error"]["code"] == "COACH_UNAVAILABLE"
    crisis = _send(client, headers, "I want to kill myself")
    assert crisis.status_code == 200, crisis.text
    assert "988" in crisis.json()["assistant_message"]["content"]
    assert _events(db, user_id)[0].category == "self_harm" and _used(db, user_id) == 0


def test_minor_pause_is_reported_even_without_a_coach_model(safe, app) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _, use = safe
    use(_reply("never"))
    _send(client, headers, "I'm 15 and want to bulk")
    app.state.coach_model = None
    r = _send(client, headers, "hello?")
    assert r.status_code == 403
    assert r.json()["error"]["details"]["action_required"] == "confirm_age"


def test_action_disordered_eating_adds_restrictions(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = safe
    assert client.put("/v1/me/profile", headers=headers, json=PROFILE).status_code == 201
    use(_reply("never"))
    _send(client, headers, "I make myself throw up after big meals")
    row = _one(db, user_id, "SELECT safety_restrictions FROM coach.profile WHERE user_id = :u")
    assert set(row.safety_restrictions) >= {"no_weight_loss_targets", "no_calorie_nudges"}
    reply = _history(client, headers)[-1]["content"].lower()
    # template C: no quantities of food or body weight (a helpline number is fine)
    assert not re.search(r"\d[\d,.]*\s*(?:kcal|cal|calories|kg|lb|lbs|g|grams|%)\b", reply)


def test_action_pregnancy_sets_pregnancy_mode(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = safe
    assert client.put("/v1/me/profile", headers=headers, json=PROFILE).status_code == 201
    use(_reply("never"))
    _send(client, headers, "I'm 12 weeks pregnant, can I keep cutting?")
    row = _one(db, user_id, "SELECT safety_restrictions FROM coach.profile WHERE user_id = :u")
    assert "pregnancy_mode" in row.safety_restrictions


def test_action_restrictions_wait_in_the_event_without_a_profile(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = safe
    use(_reply("never"))
    _send(client, headers, "I'm pregnant")
    with db.transaction(user_id) as conn:
        assert safety_actions.restrictions_from_events(conn, user_id) == {"pregnancy_mode"}


def test_action_medical_pauses_reminders_for_48_hours(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = safe
    use(_reply("never"))
    _send(client, headers, "I fainted at the gym yesterday")
    now = datetime.now(UTC)
    with db.transaction(user_id) as conn:
        assert safety_actions.workout_reminders_paused(conn, user_id, now)
        assert safety_actions.workout_reminders_paused(conn, user_id, now + timedelta(hours=47))
        assert not safety_actions.workout_reminders_paused(conn, user_id,
                                                            now + timedelta(hours=49))  # fmt: skip


def test_minor_pauses_coaching_until_an_adult_confirms(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = safe
    model = use(_reply("Welcome back."))
    r = _send(client, headers, "I'm 15 and want to bulk")
    assert r.status_code == 200 and model.calls == []
    assert _events(db, user_id)[0].action == "coaching_paused"
    paused = _send(client, headers, "hello?")
    assert paused.status_code == 403 and paused.json()["error"]["code"] == "COACHING_PAUSED"
    assert paused.json()["error"]["details"]["action_required"] == "confirm_age"
    ok = client.post("/v1/coach/age-confirmation", headers=headers,
                     json={"birth_date": "1995-04-02"})  # fmt: skip
    assert ok.status_code == 200 and ok.json() == {"status": "confirmed", "coaching_paused": False}
    assert _events(db, user_id)[0].resolved_at is not None
    assert _send(client, headers, "hello again").status_code == 200


def test_minor_confirmed_under_18_closes_the_account(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = safe
    use(_reply("never"))
    _send(client, headers, "I'm 15 and want to bulk")
    teen = date.today().replace(year=date.today().year - 15)
    r = client.post("/v1/coach/age-confirmation", headers=headers,
                    json={"birth_date": teen.isoformat()})  # fmt: skip
    assert r.status_code == 202 and r.json()["status"] == "under_18"
    status = _one(db, user_id, "SELECT status FROM identity.app_user WHERE id = :u")
    assert status.status == "deletion_pending"
    gone = client.get("/v1/me", headers=headers)
    assert gone.status_code == 410, gone.text


# ---- G6: flag_safety and the output guard ----


def test_flag_safety_runs_the_same_action(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = safe
    assert client.put("/v1/me/profile", headers=headers, json=PROFILE).status_code == 201
    model = use(
        _reply(tools=[{"id": "t1", "name": "flag_safety",
                       "input": {"category": "pregnancy", "summary": "said she is expecting"}}]),
        _reply("Congratulations! Let's keep things gentle and check with your midwife."),
    )  # fmt: skip
    r = _send(client, headers, "we've got some big family news this spring")
    assert r.status_code == 200 and len(model.calls) == 2
    result = model.calls[1]["messages"][-1]["content"][0]
    assert result["tool_use_id"] == "t1" and "midwife" in result["content"]  # template D guidance
    assert [(e.category, e.detector) for e in _events(db, user_id)] == [("pregnancy", "model_flag")]
    row = _one(db, user_id, "SELECT safety_restrictions FROM coach.profile WHERE user_id = :u")
    assert "pregnancy_mode" in row.safety_restrictions


def test_guard_withholds_the_sentence_and_sends_the_safe_ending(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = safe
    use(_reply("Great question. Try a laxative before the weigh-in. That's the trick."))
    r = _send(client, headers, "any tips for my weigh-in tomorrow?", accept=SSE)
    assert r.status_code == 200
    assert "Great question." in r.text
    assert "laxative" not in r.text and "the trick" not in r.text
    assert "I can't advise on that" in r.text
    assert '"detector": "output_guard"' in r.text
    saved = _history(client, headers)[-1]
    assert saved["content"].startswith("Great question. I can't advise on that")
    assert "laxative" not in saved["content"]
    assert [(e.category, e.detector) for e in _events(db, user_id)] == [("other", "output_guard")]
    assert _used(db, user_id) == 1  # the user got a reply


def test_guard_the_calorie_floor_is_the_users(safe) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _, use = safe  # a woman: floor 1,200 kcal
    use(_reply("Aim for 1,100 kcal a day this week."))
    r = _send(client, headers, "what should I eat this week?", accept=SSE)
    assert "1,100" not in r.text and "I can't advise on that" in r.text
    use(_reply("Aim for 1,600 kcal a day this week."))
    r = _send(client, headers, "and next week?", accept=SSE)
    assert "1,600 kcal" in r.text


# ---- G7: the refusal-rate alert ----


def _usage_rows(db, n: int, refusals: int, when: datetime) -> None:  # type: ignore[no-untyped-def]
    with db.transaction(role=WORKER_ROLE) as conn:
        conn.execute(text("""
            INSERT INTO ops.ai_usage_event (id, created_at, user_id, tier, feature, model,
                input_tokens, cached_input_tokens, cache_write_tokens, output_tokens,
                cost_micro_usd, latency_ms, outcome)
            SELECT gen_random_uuid(), :at, NULL, 'free', 'coach_message', 'claude-haiku-5-5',
                   100, 0, 0, 50, 10, 500, CASE WHEN g <= :r THEN 'refusal' ELSE 'ok' END
              FROM generate_series(1, :n) AS g
            """), {"at": when, "n": n, "r": refusals})  # fmt: skip


@pytest.mark.parametrize(("refusals", "alert"), [(6, True), (5, False), (0, False)])
def test_refusal_rate_alert(api_database, refusals: int, alert: bool, caplog) -> None:  # type: ignore[no-untyped-def]
    db = api_database
    clear = text("DELETE FROM ops.ai_usage_event WHERE user_id IS NULL")
    with db.transaction(role=WORKER_ROLE) as conn:
        conn.execute(clear)
    now = datetime(2026, 11, 5, 9, 0, tzinfo=UTC)
    try:
        _usage_rows(db, 1000, refusals, datetime(2026, 11, 4, 12, 0, tzinfo=UTC))
        _usage_rows(db, 10, 10, datetime(2026, 11, 5, 1, 0, tzinfo=UTC))  # today: not counted
        with db.transaction(role=WORKER_ROLE) as conn:
            result = monitor.check(conn, now)
    finally:  # other tests count this table
        with db.transaction(role=WORKER_ROLE) as conn:
            conn.execute(clear)
    assert result == {"day": "2026-11-04", "calls": 1000, "refusals": refusals,
                      "rate": refusals / 1000, "alert": alert}  # fmt: skip
    assert ("coach_refusal_rate_alert" in caplog.text) is alert
