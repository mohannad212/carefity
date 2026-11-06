"""
M6 S7 unit tests: the batch plumbing (`coach/batches.py`) and the text checks in
`coach/reviews.py` that need no database (prd/05 §10, prd/10 N7).
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from app.coach import batches, reviews
from app.coach.batches import ID_PATTERN, Request, Result
from app.coach.llm import Usage

USER = uuid.UUID("01a1b24a-415b-70b1-939c-c38c05d51cc7")
NOW = datetime(2026, 11, 22, 23, 0, tzinfo=UTC)


@pytest.mark.parametrize("kind", batches.KINDS)
def test_custom_ids_round_trip_and_fit_the_api(kind) -> None:  # type: ignore[no-untyped-def]
    cid = batches.custom_id(kind, USER, date(2026, 11, 16))
    assert ID_PATTERN.match(cid) and len(cid) <= 64
    item = batches.parse_custom_id(cid)
    assert item is not None and (item.kind, item.user_id, item.period) == (
        kind,
        USER,
        date(2026, 11, 16),
    )
    assert str(item) == cid


@pytest.mark.parametrize(
    "cid",
    [
        "",
        "weekly",
        f"monthly_{USER}_2026-11-16",
        "weekly_not-a-uuid_2026-11-16",
        f"weekly_{USER}_2026-13-01",
        f"weekly:{USER}:2026-11-16",
        f"weekly_{USER}_2026-11-16_x",
    ],
)
def test_malformed_ids_are_none(cid: str) -> None:
    assert batches.parse_custom_id(cid) is None


def test_the_batch_body_lifts_betas_to_the_batch() -> None:
    a = Request("weekly_a", {"model": "m", "betas": ["b1", "b2"], "messages": []})
    b = Request("weekly_b", {"model": "m", "betas": ["b2"], "messages": []})
    body = batches.batch_body([a, b])
    assert body["betas"] == ["b1", "b2"]
    assert body["requests"] == [
        {"custom_id": "weekly_a", "params": {"model": "m", "messages": []}},
        {"custom_id": "weekly_b", "params": {"model": "m", "messages": []}},
    ]
    assert "betas" in a.params  # the request itself is left alone
    assert "betas" not in batches.batch_body([Request("x", {"model": "m"})])


class FakeSDK:
    """Just enough of `client.beta.messages.batches` to check the real client's mapping."""

    def __init__(self) -> None:
        self.created: dict[str, Any] = {}
        msg = SimpleNamespace(
            content=[
                SimpleNamespace(
                    type="text",
                    text='{"body": "hi"}',
                    model_dump=lambda mode: {"type": "text", "text": '{"body": "hi"}'},
                )
            ],
            stop_reason="end_turn",
            usage=SimpleNamespace(
                input_tokens=10,
                output_tokens=5,
                cache_read_input_tokens=3,
                cache_creation_input_tokens=None,
            ),
            model="claude-sonnet-5-5",
        )
        self.entries = [
            SimpleNamespace(custom_id="weekly_b", result=SimpleNamespace(type="errored")),
            SimpleNamespace(
                custom_id="weekly_a", result=SimpleNamespace(type="succeeded", message=msg)
            ),
        ]
        sdk = self

        class Batches:
            def create(self, **kwargs: Any) -> Any:
                sdk.created = kwargs
                return SimpleNamespace(id="msgbatch_1")

            def retrieve(self, batch_id: str) -> Any:
                return SimpleNamespace(processing_status="ended")

            def results(self, batch_id: str) -> Any:
                return iter(sdk.entries)

        self.beta = SimpleNamespace(messages=SimpleNamespace(batches=Batches()))


def test_the_real_client_maps_the_sdk() -> None:
    sdk = FakeSDK()
    client = batches.ClaudeBatchClient(sdk)
    assert client.submit([Request("weekly_a", {"model": "m", "betas": ["b"]})]) == "msgbatch_1"
    assert sdk.created == {
        "requests": [{"custom_id": "weekly_a", "params": {"model": "m"}}],
        "betas": ["b"],
    }
    assert client.ended("msgbatch_1")
    errored, ok = list(client.results("msgbatch_1"))
    assert (errored.custom_id, errored.status) == ("weekly_b", "errored")
    assert (ok.custom_id, ok.status, ok.model) == ("weekly_a", "succeeded", "claude-sonnet-5-5")
    assert ok.usage == Usage(10, 5, 3, 0)
    assert ok.json() == {"body": "hi"}


def test_a_result_is_usable_only_when_it_succeeded_with_json() -> None:
    text = [{"type": "text", "text": '{"body": "x"}'}]
    assert Result("c", "succeeded", text, "end_turn").json() == {"body": "x"}
    assert Result("c", "succeeded", text, "refusal").json() is None
    assert Result("c", "errored", text).json() is None
    assert Result("c", "succeeded", [{"type": "text", "text": "[1]"}]).json() is None
    assert Result("c", "succeeded", [{"type": "text", "text": "{"}]).json() is None


class FakeDB:
    @contextmanager
    def transaction(self):  # type: ignore[no-untyped-def]
        yield None


class Scripted:
    def __init__(self, results: list[Result], ended: bool = True) -> None:
        self._results = results
        self._ended = ended

    def submit(self, requests):  # type: ignore[no-untyped-def]
        raise AssertionError("not used")

    def ended(self, batch_id: str) -> bool:
        return self._ended

    def results(self, batch_id: str):  # type: ignore[no-untyped-def]
        return iter(self._results)


def _payload(*cids: str) -> dict[str, Any]:
    return {
        "batch_id": "b",
        "kind": "weekly",
        "custom_ids": list(cids),
        "deadline": (NOW + timedelta(hours=24)).isoformat(),
    }


def test_collect_matches_by_id_whatever_the_order() -> None:
    users = [uuid.uuid4() for _ in range(5)]
    cids = [batches.custom_id("weekly", u, date(2026, 11, 16)) for u in users]
    seen: list[tuple[uuid.UUID, str]] = []

    def apply(conn, item, result, now):  # type: ignore[no-untyped-def]
        seen.append((item.user_id, result.custom_id))
        return "ai" if result.status == "succeeded" else f"fallback:{result.status}"

    results = [Result(c, "succeeded") for c in reversed(cids[1:])]  # the first has no result
    results.append(Result(f"weekly_{uuid.uuid4()}_2026-11-16", "succeeded"))  # not ours
    results.append(Result("garbage", "succeeded"))
    results.append(Result(cids[2], "succeeded"))  # delivered twice
    results.append(
        Result(batches.custom_id("checkin", users[1], date(2026, 11, 16)), "succeeded")
    )  # another kind
    out = batches.collect(FakeDB(), Scripted(results), _payload(*cids), {"weekly": apply}, NOW)
    assert out == {
        "batch_id": "b",
        "status": "collected",
        "ignored": 4,
        "ai": 4,
        "fallback:expired": 1,
    }
    assert all(str(u) in c for u, c in seen)
    assert sorted(u for u, _ in seen) == sorted(users)


def test_collect_waits_until_the_deadline_then_expires_everything(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    queued: list[datetime] = []
    monkeypatch.setattr(batches, "queue_collect", lambda conn, payload, at: queued.append(at))
    cid = batches.custom_id("weekly", USER, date(2026, 11, 16))
    apply = lambda conn, item, result, now: f"fallback:{result.status}"  # noqa: E731
    waiting = batches.collect(
        FakeDB(), Scripted([], ended=False), _payload(cid), {"weekly": apply}, NOW
    )
    assert waiting["status"] == "waiting" and queued == [NOW + batches.POLL_EVERY]
    late = batches.collect(
        FakeDB(),
        Scripted([], ended=False),
        _payload(cid),
        {"weekly": apply},
        NOW + timedelta(hours=25),
    )
    assert late["fallback:expired"] == 1 and len(queued) == 1


def test_numbers_in_a_review_must_come_from_the_data() -> None:
    allowed = reviews.allowed_numbers(
        {"sessions_done": 3, "intake_vs_target": 0.93, "trend_change_kg": -0.34},
        [
            {
                "kind": "kcal",
                "kcal_delta": -150,
                "new_kcal": 2150,
                "plan_id": "0190a3c4-1111-7000-8000-000000000000",
            }
        ],
        "On those days you ate about 93% of your target. You can undo these changes for 7 days.",
    )
    ok = "You trained 3 sessions, ate 93% of target, trend down 0.3 kg; now 2,150 kcal (150 less)."
    assert reviews.invented_numbers(ok, allowed) == []
    assert reviews.invented_numbers("Aim for 1,350 kcal and 5 sessions.", allowed) == ["1,350", "5"]
    assert reviews.invented_numbers("Undo within 7 days.", allowed) == []
    assert "190" not in allowed  # uuids aren't numbers


@pytest.mark.parametrize(
    ("value", "flagged"),
    [
        ("Your weight is 70 today", True),
        ("70kg is fine", True),
        ("1800kcal", True),
        ("Down 2 lbs this week", True),
        ("3 sets of squats, then rest", False),
        ("Your body deserves rest today", False),
        ("Session 2 of 3 this week", False),
    ],
)
def test_body_numbers(value: str, flagged: bool) -> None:
    assert reviews.body_number(value) is flagged


def test_the_checkin_template_drops_a_title_that_would_be_too_long() -> None:
    title, body = reviews.checkin_template("Lower body A")
    assert title == "Today: Lower body A" and body
    assert reviews.checkin_template("A very long session title indeed, really")[0] == "Good morning"
    assert reviews.checkin_template(None)[0] == "Good morning"
    for t in (reviews.checkin_template("Legs"), reviews.checkin_template(None)):
        assert len(t[0]) <= reviews.TITLE_MAX and len(t[1]) <= reviews.BODY_MAX
        assert not reviews.body_number(" ".join(t))


def test_batch_params_have_structured_output_and_no_binding() -> None:
    p = reviews.params("checkin", reviews.CHECKIN_PROMPT, {"x": 1}, reviews.CHECKIN_SCHEMA)
    assert p["model"] == "claude-haiku-5-5" and p["max_tokens"] == 200
    assert p["output_config"]["format"] == {"type": "json_schema", "schema": reviews.CHECKIN_SCHEMA}
    assert "block_binding" not in p["thinking"]
    assert "thinking-binding-controls-2026-08-01" not in p.get("betas", [])
    block = reviews.params("review_block", reviews.BLOCK_PROMPT, {}, reviews.block_schema())
    assert block["model"] == "claude-opus-5-5" and block["output_config"]["effort"] == "high"
    assert block["output_config"]["format"]["schema"]["additionalProperties"] is False
