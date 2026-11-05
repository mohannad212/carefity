"""
M6 S2 against Postgres 17: one chat message end to end (prd/05 §3, §15; prd/02 §5.9) with a
scripted model: tx1's checks, the lease and the quota (FR-C2), the stream, idempotent replays,
refunds on every failure path, the transcript carried between messages, the history, clearing
the chat, memory and feedback.
"""

from __future__ import annotations

import copy
import json
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.coach import service
from app.coach.llm import Usage
from app.coach.model import ModelReply, ModelUnavailable
from app.coach.tools.base import ToolOutcome, ToolUser
from app.core.uuid7 import new_id
from tests.api.conftest import app_client

JSON = {"Accept": "application/json"}


class ScriptedModel:
    """Plays scripted replies in order; each step is a reply, an exception, or a callable."""

    def __init__(self, *steps: Any, delay: float = 0.0) -> None:
        self.steps = list(steps)
        self.calls: list[dict[str, Any]] = []
        self.delay = delay
        self.lock = threading.Lock()

    def run(self, params: dict[str, Any], on_text: Callable[[str], None]) -> ModelReply:
        with self.lock:
            self.calls.append(copy.deepcopy(params))
            step = self.steps.pop(0) if self.steps else _reply("OK.")
        if self.delay:
            time.sleep(self.delay)
        if isinstance(step, Exception):
            raise step
        if callable(step):
            return step(params, on_text)  # type: ignore[no-any-return]
        for block in step.content:
            if block.get("type") == "text":
                for piece in _pieces(block["text"]):
                    on_text(piece)
        return step  # type: ignore[no-any-return]


def _pieces(value: str) -> list[str]:
    return [value[i : i + 7] for i in range(0, len(value), 7)] or [""]


def _reply(
    textv: str = "",
    *,
    tools: list[dict[str, Any]] | None = None,
    stop: str | None = None,
    model: str = "claude-haiku-5-5",
) -> ModelReply:
    content: list[Any] = [{"type": "thinking", "thinking": "", "signature": "sig=="}]
    if textv:
        content.append({"type": "text", "text": textv})
    for t in tools or []:
        content.append({"type": "tool_use", **t})
    return ModelReply(
        content=content,
        stop_reason=stop or ("tool_use" if tools else "end_turn"),
        usage=Usage(input_tokens=500, output_tokens=120, cache_read_tokens=4000),
        model=model,
    )


def _send(client, headers, content="Can I have pizza tonight?", key=None, accept=JSON):  # type: ignore[no-untyped-def]
    return client.post(
        "/v1/coach/messages",
        headers={**headers, **accept, "Idempotency-Key": str(key or uuid.uuid4())},
        json={"content": content},
    )


def _sql(db, user_id, sql, role=None, **params):  # type: ignore[no-untyped-def]
    with db.transaction(user_id, role=role) as conn:
        return conn.execute(text(sql), {"u": user_id, **params})


def _scalar(db, user_id, sql, role=None, **params):  # type: ignore[no-untyped-def]
    with db.transaction(user_id, role=role) as conn:
        return conn.execute(text(sql), {"u": user_id, **params}).scalar_one()


WORKER = "app_worker"  # ops.ai_usage_event is insert-only for the API


def _used(db, user_id) -> int:  # type: ignore[no-untyped-def]
    with db.transaction(user_id) as conn:
        row = conn.execute(
            text("""SELECT used FROM billing.usage_counter
                     WHERE user_id = :u AND feature = 'coach_message'"""),
            {"u": user_id},
        ).one_or_none()
    return row.used if row else 0


@pytest.fixture
def coach(person, app):  # type: ignore[no-untyped-def]
    """A signed-in user, and a function that installs a scripted model on the app."""
    client, headers, user_id, db = person

    def use(*steps: Any, delay: float = 0.0, tools: Any = None) -> ScriptedModel:
        model = ScriptedModel(*steps, delay=delay)
        app.state.coach_model = model
        if tools is not None:
            app.state.coach_tools = tools
        return model

    return client, headers, user_id, db, use


# ---- the happy path ----


def test_a_reply_is_saved_metered_and_appended_to_the_transcript(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_reply("Pizza can fit. Let's look at today first."))
    r = _send(client, headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["assistant_message"]["content"] == "Pizza can fit. Let's look at today first."
    assert body["usage"] == {"used": 1, "limit": 5, "bonus": 0}
    assert _used(db, user_id) == 1

    [params] = model.calls
    assert params["model"] == "claude-haiku-5-5"  # free chat (C1)
    first = params["messages"][0]["content"][0]["text"]
    assert first.startswith("<context_snapshot ")  # a new epoch opens with the snapshot
    assert params["messages"][1]["content"][0]["text"] == "Can I have pizza tonight?"
    live = params["messages"][2]
    assert live["role"] == "system" and live["clear_at"] == "next_user_message"
    assert live["content"].startswith("<live_context ")
    assert 'coach_messages_left_today="4"' in live["content"]

    turns = _scalar(db, user_id, "SELECT count(*) FROM coach.api_turn WHERE user_id = :u")
    assert turns == 4  # snapshot, message, live context, reply
    usage = _sql(db, user_id, """SELECT feature, model, outcome, cost_micro_usd
                                   FROM ops.ai_usage_event WHERE user_id = :u""",
                 role=WORKER).all()  # fmt: skip
    assert [(u.feature, u.model, u.outcome) for u in usage] == [
        ("coach_message", "claude-haiku-5-5", "ok")
    ]
    assert usage[0].cost_micro_usd > 0
    lease = _scalar(db, user_id, "SELECT busy_until FROM coach.context_state WHERE user_id = :u")
    assert lease is None

    history = client.get("/v1/coach/messages", headers=headers).json()["messages"]
    assert [(m["role"], m["status"]) for m in history] == [
        ("user", "complete"),
        ("assistant", "complete"),
    ]


def test_the_next_message_replays_the_epoch_exactly(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _, use = coach
    model = use(_reply("First."), _reply("Second."))
    assert _send(client, headers, "one").status_code == 200
    assert _send(client, headers, "two").status_code == 200
    first, second = model.calls
    sent = first["messages"]
    replayed = second["messages"][: len(sent) + 1]
    assert replayed[: len(sent)] == sent  # nothing earlier changed (§4.2)
    assert replayed[-1]["role"] == "assistant"
    assert replayed[-1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig=="}
    assert not second["messages"][len(sent) + 1]["content"][0]["text"].startswith(
        "<context_snapshot"
    )  # same epoch, no new snapshot
    assert second["messages"][-1]["role"] == "system"  # this turn's live context


def test_the_reply_streams_as_server_sent_events(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _, use = coach
    use(_reply("Good question — here's how."))
    r = _send(client, headers, accept={"Accept": "text/event-stream"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = [
        (b.split("\n")[0].removeprefix("event: "), json.loads(b.split("\n")[1][6:]))
        for b in r.text.strip().split("\n\n")
        if b.startswith("event:")
    ]
    names = [e for e, _ in events]
    assert names[0] == "message.accepted" and names[-1] == "message.completed"
    assert set(names[1:-1]) == {"delta"}
    assert "".join(d["text"] for e, d in events if e == "delta") == "Good question — here's how."
    assert events[0][1]["usage"]["used"] == 1


def test_a_resend_with_the_same_key_returns_the_saved_reply(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_reply("Once."))
    key = uuid.uuid4()
    first = _send(client, headers, "hello", key=key)
    again = _send(client, headers, "hello", key=key, accept={"Accept": "text/event-stream"})
    assert again.status_code == 200 and again.headers["idempotent-replay"] == "true"
    assert again.json()["assistant_message"] == first.json()["assistant_message"]
    assert len(model.calls) == 1 and _used(db, user_id) == 1
    reused = _send(client, headers, "something else", key=key)
    assert reused.status_code == 422 and reused.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


# ---- tx1's refusals ----


def test_fr_c2_twenty_simultaneous_sends_at_four_of_five_give_one_reply(coach, app) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(*[_reply("Sure.") for _ in range(20)], delay=0.3)
    with db.transaction(user_id) as conn:
        conn.execute(
            text("""INSERT INTO billing.usage_counter (user_id, feature, period_start, used)
                    SELECT id, 'coach_message', (now() AT TIME ZONE quota_timezone)::date, 4
                      FROM identity.app_user WHERE id = :u"""),
            {"u": user_id},
        )
    codes: list[int] = []
    errors: list[str] = []

    def one() -> None:
        r = _send(app_client(app), headers)
        codes.append(r.status_code)
        if r.status_code != 200:
            errors.append(r.json()["error"]["code"])

    threads = [threading.Thread(target=one) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes.count(200) == 1, codes
    assert set(errors) <= {"COACH_BUSY", "QUOTA_EXHAUSTED"}
    assert _used(db, user_id) == 5
    after = _send(client, headers)
    assert after.status_code == 429
    details = after.json()["error"]["details"]
    assert (details["reason"], details["used"], details["limit"]) == ("daily_limit", 5, 5)
    assert details["options"] == ["upgrade"]


def test_a_held_lease_is_busy_and_an_expired_one_is_free(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_reply("Hi."))
    _sql(db, user_id, """INSERT INTO coach.context_state (user_id, busy_until)
                         VALUES (:u, now() + interval '1 minute')""")  # fmt: skip
    busy = _send(client, headers)
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "COACH_BUSY"
    assert _used(db, user_id) == 0  # nothing spent
    _sql(db, user_id, "UPDATE coach.context_state SET busy_until = now() - interval '1 second'")
    assert _send(client, headers).status_code == 200


def test_paused_coaching_and_withdrawn_consent_are_refused(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_reply("Hi."))
    _sql(db, user_id, """INSERT INTO identity.consent_event (user_id, id, purpose,
                             document_version, granted, source)
                         VALUES (:u, :id, 'health_data', 'health-2026-11', false, 'settings')""",
         id=new_id())  # fmt: skip
    refused = _send(client, headers)
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["purpose"] == "health_data"
    _sql(db, user_id, """INSERT INTO identity.consent_event (user_id, id, purpose,
                             document_version, granted, source)
                         VALUES (:u, :id, 'health_data', 'health-2026-11', true, 'settings')""",
         id=new_id())  # fmt: skip
    with db.transaction(user_id, role="app_worker") as conn:
        conn.execute(
            text("""INSERT INTO coach.safety_event (user_id, id, category, action, detector)
                    VALUES (:u, :id, 'medical_red_flag', 'coaching_paused', 'test')"""),
            {"u": user_id, "id": new_id()},
        )
    paused = _send(client, headers)
    assert paused.status_code == 403 and paused.json()["error"]["code"] == "COACHING_PAUSED"
    assert paused.json()["error"]["details"]["resources_url"].startswith("https://")
    assert _used(db, user_id) == 0


def test_the_daily_cost_cap_stops_runaway_use(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_reply("Hi."))
    with db.transaction(user_id, role="app_worker") as conn:
        conn.execute(
            text("""INSERT INTO ops.ai_usage_event (created_at, id, user_id, tier, feature, model,
                        input_tokens, output_tokens, cost_micro_usd, latency_ms, outcome)
                    VALUES (now(), :id, :u, 'free', 'coach_message', 'x', 1, 1, 30000, 1, 'ok')"""),
            {"u": user_id, "id": new_id()},
        )
    r = _send(client, headers)
    assert r.status_code == 429 and r.json()["error"]["details"]["reason"] == "fair_use"


def test_a_long_message_or_no_model_spends_nothing(coach, app) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_reply("Hi."))
    long = _send(client, headers, "x" * 4001)
    assert long.status_code == 422 and long.json()["error"]["details"]["max_chars"] == 4000
    app.state.coach_model = None
    none = _send(client, headers)
    assert none.status_code == 503 and none.json()["error"]["code"] == "COACH_UNAVAILABLE"
    assert _used(db, user_id) == 0


# ---- failures (§15) ----


def test_one_retry_before_the_first_text(coach, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    monkeypatch.setattr(service, "RETRY_DELAY_S", 0.0)
    use(ModelUnavailable("error"), _reply("Back."))
    r = _send(client, headers)
    assert r.status_code == 200 and r.json()["assistant_message"]["content"] == "Back."
    sql = "SELECT outcome FROM ops.ai_usage_event WHERE user_id = :u ORDER BY created_at"
    outcomes = _sql(db, user_id, sql, role=WORKER).scalars().all()
    assert sorted(outcomes) == ["error", "ok"]


def test_unavailable_twice_refunds_and_the_same_key_retries(coach, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    monkeypatch.setattr(service, "RETRY_DELAY_S", 0.0)
    model = use(ModelUnavailable("error"), ModelUnavailable("timeout"), _reply("Here now."))
    key = uuid.uuid4()
    failed = _send(client, headers, "hello?", key=key)
    assert failed.status_code == 503
    err = failed.json()["error"]
    assert err["code"] == "COACH_UNAVAILABLE" and err["details"]["quota_refunded"] is True
    assert _used(db, user_id) == 0
    assert _scalar(db, user_id, "SELECT count(*) FROM coach.api_turn WHERE user_id = :u") == 0
    retried = _send(client, headers, "hello?", key=key)  # "Tap to retry"
    assert retried.status_code == 200, retried.text
    assert retried.json()["user_message"] == err["details"]["user_message"]
    assert len(model.calls) == 3 and _used(db, user_id) == 1
    roles = [
        m["role"] for m in client.get("/v1/coach/messages", headers=headers).json()["messages"]
    ]
    assert roles == ["user", "assistant"]  # one message, not two


def test_a_reply_cut_off_mid_stream_keeps_the_partial_text(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach

    def cut(params: dict[str, Any], on_text: Callable[[str], None]) -> ModelReply:
        on_text("Start with a ")
        raise ModelUnavailable("error", text_started=True)

    model = use(cut)
    r = _send(client, headers, accept={"Accept": "text/event-stream"})
    assert len(model.calls) == 1  # no retry once text reached the user
    assert "event: error" in r.text and '"quota_refunded": true' in r.text
    history = client.get("/v1/coach/messages", headers=headers).json()["messages"]
    assert (history[-1]["status"], history[-1]["content"]) == ("failed", "Start with a ")
    assert _used(db, user_id) == 0


def test_a_haiku_refusal_gets_the_template_and_a_refund(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_reply(stop="refusal"))
    r = _send(client, headers)
    assert r.status_code == 200
    assert r.json()["assistant_message"]["content"] == service.REFUSAL_TEXT
    assert _used(db, user_id) == 0
    outcome = _scalar(
        db, user_id, "SELECT outcome FROM ops.ai_usage_event WHERE user_id = :u", role=WORKER
    )
    assert outcome == "refusal"


# ---- tools ----


class EchoTools:
    def __init__(self) -> None:
        self.ran: list[tuple[str, Any]] = []

    def definitions(self) -> list[dict[str, Any]]:
        return [{"name": "get_today", "description": "Today.", "input_schema": {"type": "object"}}]

    def status(self, name: str) -> str:
        return "Checking today…"

    def run(self, db, user: ToolUser, name: str, raw_input: Any, now: datetime) -> ToolOutcome:  # type: ignore[no-untyped-def]
        self.ran.append((name, raw_input))
        return ToolOutcome(
            '{"kcal":1240}', action={"type": "weight_logged", "id": "w1", "undo_until": "x"}
        )


def test_a_tool_round_runs_and_its_result_goes_back_in_one_turn(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    tools = EchoTools()
    model = use(
        _reply("Let me check.", tools=[{"id": "t1", "name": "get_today", "input": {}}]),
        _reply("You're at 1,240 so far."),
        tools=tools,
    )
    r = _send(client, headers, accept={"Accept": "text/event-stream"})
    assert "event: status" in r.text and "Checking today" in r.text
    assert "event: action" in r.text
    assert tools.ran == [("get_today", {})]
    second = model.calls[1]["messages"]
    assert second[-1] == {
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "t1", "content": '{"kcal":1240}'}],
    }
    assert model.calls[0]["tools"][0]["name"] == "get_today"
    last = client.get("/v1/coach/messages", headers=headers).json()["messages"][-1]
    assert last["content"] == "Let me check.You're at 1,240 so far."
    assert last["actions"] == [{"type": "weight_logged", "id": "w1", "undo_until": "x"}]


def test_tool_rounds_stop_at_four(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _, use = coach
    loop = [_reply(tools=[{"id": f"t{i}", "name": "get_today", "input": {}}]) for i in range(5)]
    tools = EchoTools()
    model = use(*loop, tools=tools)
    assert _send(client, headers).status_code == 200
    assert len(model.calls) == 5 and len(tools.ran) == 4
    final = model.calls[-1]["messages"][-1]["content"]
    assert final[0]["tool_use_id"] == "t3"  # the 5th call's own tool use is answered as an error


# ---- history, clearing, memory, feedback ----


def test_history_pages_both_ways(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _, use = coach
    use(*[_reply(f"reply {i}") for i in range(3)])
    sent = [_send(client, headers, f"m{i}").json() for i in range(3)]
    page = client.get("/v1/coach/messages?limit=2", headers=headers).json()
    assert [m["content"] for m in page["messages"]] == ["m2", "reply 2"]
    older = client.get(
        f"/v1/coach/messages?limit=2&before={page['next_before']}", headers=headers
    ).json()
    assert [m["content"] for m in older["messages"]] == ["m1", "reply 1"]
    after = client.get(
        "/v1/coach/messages", headers=headers,
        params={"after": sent[1]["user_message"]["created_at"]},
    ).json()  # fmt: skip
    assert [m["content"] for m in after["messages"]] == ["reply 1", "m2", "reply 2"]


def test_clearing_the_chat_keeps_memory_and_constraints(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_reply("Noted."), _reply("Fresh start."))
    assert _send(client, headers).status_code == 200
    fact = """INSERT INTO coach.memory_fact (user_id, id, kind, content)
              VALUES (:u, :id, 'preference', 'trains at 6am')"""
    _sql(db, user_id, fact, id=new_id())
    no = client.request("DELETE", "/v1/coach/messages", headers=headers, json={})
    assert no.status_code == 409 and no.json()["error"]["details"]["confirm_field"] == "confirm"
    done = client.request("DELETE", "/v1/coach/messages", headers=headers, json={"confirm": True})
    assert done.status_code == 200
    assert done.json() == {
        "deleted_messages": 2,
        "kept": {"memory_facts": 1, "injuries": 0, "food_exclusions": 0},
    }
    assert client.get("/v1/coach/messages", headers=headers).json()["messages"] == []
    assert _send(client, headers).status_code == 200
    reopened = model.calls[1]["messages"][0]["content"][0]["text"]
    assert reopened.startswith("<context_snapshot") and "trains at 6am" in reopened


def test_memory_can_be_listed_and_deleted(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, _ = coach
    fid = new_id()
    _sql(db, user_id, """INSERT INTO coach.memory_fact (user_id, id, kind, content)
                         VALUES (:u, :id, 'schedule', 'busy on Fridays')""", id=fid)  # fmt: skip
    facts = client.get("/v1/coach/memory", headers=headers).json()["facts"]
    assert [(f["id"], f["content"]) for f in facts] == [(str(fid), "busy on Fridays")]
    assert client.delete(f"/v1/coach/memory/{fid}", headers=headers).status_code == 204
    assert client.get("/v1/coach/memory", headers=headers).json()["facts"] == []
    assert client.delete(f"/v1/coach/memory/{fid}", headers=headers).status_code == 404


def test_feedback_on_a_reply(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_reply("Try this."))
    sent = _send(client, headers).json()
    mid = sent["assistant_message"]["id"]
    url = f"/v1/coach/messages/{mid}/feedback"
    assert client.post(url, headers=headers, json={"kind": "helpful"}).status_code == 204
    assert client.post(url, headers=headers, json={"kind": "not_helpful"}).status_code == 204
    kinds = _sql(db, user_id, "SELECT kind FROM coach.message_feedback WHERE user_id = :u")
    assert kinds.scalars().all() == ["not_helpful"]  # the opposite vote replaces the first
    report = {"kind": "report", "reason": "incorrect", "note": "wrong number"}
    assert client.post(url, headers=headers, json=report).status_code == 204
    user_msg = sent["user_message"]["id"]
    assert (
        client.post(
            f"/v1/coach/messages/{user_msg}/feedback", headers=headers, json={"kind": "helpful"}
        ).status_code
        == 404
    )


def test_message_times_are_their_ids_times(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_reply("Hi."))
    sent = _send(client, headers).json()
    from app.core.uuid7 import id_time

    for m in (sent["user_message"], sent["assistant_message"]):
        at = datetime.fromisoformat(m["created_at"].replace("Z", "+00:00"))
        assert abs(at - id_time(uuid.UUID(m["id"]))) < timedelta(milliseconds=1)
