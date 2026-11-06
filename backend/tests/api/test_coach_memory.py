"""
M6 S5 against Postgres 17: memory (prd/05 §7), the epoch summary and rollover (§4.5), FR-C3,
and the prefix-mismatch self-heal (§4.2.5). The chat model and the summary model are scripted.
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from app.coach import epochs, memory, service
from app.coach import summary as coach_summary
from app.coach.llm import Usage
from app.coach.model import ModelReply, PrefixMismatch
from app.coach.summary import Answer, Call, Fact
from app.coach.tools.base import ToolUser
from app.coach.tools.definitions import Remember
from app.coach.tools.writes import remember
from app.core.uuid7 import new_id
from app.db.queries.jobs import ClaimedJob
from tests.api.test_coach_chat import WORKER, _reply, _scalar, _send, _sql, _used
from tests.api.test_coach_chat import coach as coach  # noqa: F401 (the fixture)

NOW = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)
MISMATCH = (
    "messages.3.content.0: Invalid `signature` in `thinking` block. The block is bound to a "
    "different conversation. Remove the block, or set `thinking.block_binding."
    'prefix_mismatch_behavior` to "drop_block".'
)


def _distinct(n: int) -> list[str]:
    """`n` facts with no trigrams in common (random hex), so none is a near-duplicate."""
    return [f"note {uuid.uuid4().hex}" for _ in range(n)]


def _save(db, user_id, kind: str, content: str) -> memory.Saved:  # type: ignore[no-untyped-def]
    with db.transaction(user_id) as conn:
        return memory.save_fact(conn, user_id, kind, content, now=NOW)


def _active(db, user_id) -> list[Any]:  # type: ignore[no-untyped-def]
    sql = """SELECT id, kind, content FROM coach.memory_fact
              WHERE user_id = :u AND superseded_at IS NULL ORDER BY created_at, id"""
    return list(_sql(db, user_id, sql).all())


def _big(textv: str, tokens: int) -> ModelReply:
    """A reply whose request read `tokens` per-user tokens (the static prefix is patched out)."""
    return replace(_reply(textv), usage=Usage(input_tokens=tokens, output_tokens=100))


@pytest.fixture
def no_static(monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(service, "static_tokens", lambda tools: 0)


def _state(db, user_id) -> epochs.EpochState:  # type: ignore[no-untyped-def]
    with db.transaction(user_id) as conn:
        return epochs.load_state(conn, user_id)


def _jobs(db, user_id) -> list[Any]:  # type: ignore[no-untyped-def]
    sql = """SELECT id, kind, payload, user_id, attempts, status, dedupe_key FROM ops.job
              WHERE user_id = :u AND kind = 'coach.summarise_epoch' ORDER BY created_at"""
    return list(_sql(db, user_id, sql, role=WORKER).all())


def _claimed(row: Any) -> ClaimedJob:
    return ClaimedJob(row.id, row.kind, row.payload, row.user_id, row.attempts)


class FakeSummary:
    def __init__(self, *calls: Call) -> None:
        self.calls = list(calls)
        self.params: list[dict[str, Any]] = []

    def summarise(self, params: dict[str, Any]) -> Call:
        self.params.append(params)
        return self.calls.pop(0)


def _ok(summary: str, facts: tuple[Fact, ...] = (), threads: tuple[str, ...] = ()) -> Call:
    usage = Usage(input_tokens=3000, output_tokens=300)
    return Call(Answer(summary, facts, threads), usage, "claude-haiku-5-5", 900, "ok")


def _snapshot(params: dict[str, Any]) -> str:
    return str(params["messages"][0]["content"][0]["text"])


def _texts(message: dict[str, Any]) -> str:
    return "\n".join(b.get("text", "") for b in message["content"] if isinstance(b, dict))


# ---- G1: one place saves a fact ----


def test_fact_near_duplicates_are_dropped(coach) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = coach
    first = _save(db, user_id, "preference", "prefers morning workouts before work")
    again = _save(db, user_id, "schedule", "Prefers  morning workouts before work.")
    assert first.status == "saved" and again.status == "duplicate"
    assert again.id == first.id
    other = _save(db, user_id, "preference", "dislikes running; likes cycling")
    assert other.status == "saved"
    assert len(_active(db, user_id)) == 2


def test_fact_cap_supersedes_the_oldest_other(coach) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = coach
    contents = _distinct(50)
    kinds = ["other" if i in (3, 7) else "preference" for i in range(50)]
    ids = [_save(db, user_id, k, c).id for k, c in zip(kinds, contents, strict=True)]
    saved = _save(db, user_id, "goal", "run a 10k by spring")
    assert saved.status == "saved" and saved.replaced_id == ids[3]  # the oldest 'other'
    active = _active(db, user_id)
    assert len(active) == 50 and ids[3] not in {r.id for r in active}
    sql = "SELECT superseded_at FROM coach.memory_fact WHERE user_id = :u AND id = :id"
    superseded = _scalar(db, user_id, sql, id=ids[3])
    assert superseded is not None  # kept, not deleted


def test_fact_full_without_an_other_is_refused(coach) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = coach
    for c in _distinct(50):
        assert _save(db, user_id, "preference", c).status == "saved"
    assert _save(db, user_id, "goal", "bench 100 kg").status == "full"
    assert len(_active(db, user_id)) == 50


def test_fact_parallel_saves_never_pass_fifty(coach) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = coach
    for c in _distinct(49):
        _save(db, user_id, "preference", c)
    first, second = _distinct(2)
    results: list[str] = []
    other = threading.Thread(
        target=lambda: results.append(_save(db, user_id, "goal", second).status)
    )
    with db.transaction(user_id) as conn:  # the 50th save, still open
        assert memory.save_fact(conn, user_id, "goal", first, now=NOW).status == "saved"
        other.start()
        other.join(timeout=1.0)
        assert other.is_alive()  # the second save waits for the first to commit
    other.join(timeout=10)
    assert results == ["full"]
    assert len(_active(db, user_id)) == 50


def test_fact_the_remember_tool_follows_the_same_rules(coach) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = coach
    user = ToolUser(user_id, "free", "metric", "UTC")
    with db.transaction(user_id) as conn:
        result, chip = remember(conn, user, Remember(kind="schedule", content="busy Fridays"), NOW)
        again, no_chip = remember(
            conn, user, Remember(kind="schedule", content="Busy Fridays."), NOW
        )
    assert result["saved"] == "busy Fridays" and chip["type"] == "memory_saved"
    assert again == {"memory_id": result["memory_id"], "already_remembered": "busy Fridays"}
    assert no_chip == {}


# ---- G3: the summary job and rollover ----


def test_summary_is_queued_once_past_eleven_thousand_tokens(coach, no_static) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_big("One.", 9_000), _big("Two.", 11_500), _big("Three.", 12_000))
    assert _send(client, headers, "one").status_code == 200
    assert _jobs(db, user_id) == []  # under 11,000: not yet
    assert _send(client, headers, "two").status_code == 200
    assert _send(client, headers, "three").status_code == 200
    [job] = _jobs(db, user_id)
    assert job.status == "queued" and job.payload == {"epoch_no": 1, "tier": "free"}
    assert job.dedupe_key == f"coach_summary:{user_id}:1"


def test_summary_job_writes_once_and_meters(coach, no_static) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_reply("Mornings it is."), _big("Cycling is great.", 12_000))
    assert _send(client, headers, "Remember I train before work").status_code == 200
    assert _send(client, headers, "I hate running but love cycling").status_code == 200
    [job] = _jobs(db, user_id)
    facts = (
        Fact("preference", "dislikes running; likes cycling", False, False),
        Fact("schedule", "trains before work", False, True),
        Fact("other", "has an anxiety disorder", True, False),  # sensitive, not asked: dropped
        Fact("history", "had knee surgery in 2024", True, True),  # sensitive but asked: kept
    )
    model = FakeSummary(_ok("Agreed on morning sessions.", facts, ("send a cycling plan",)))
    out = coach_summary.run_job(db, _claimed(job), model, now=NOW)
    assert out == {"model": "claude-haiku-5-5", "facts_saved": 3, "calls": 1}

    state = _state(db, user_id)
    assert state.summary.startswith("Agreed on morning sessions.")
    assert "Open threads:\n- send a cycling plan" in state.summary
    assert state.summary_ready
    model_name = _scalar(
        db, user_id, "SELECT summary_model FROM coach.context_state WHERE user_id = :u"
    )
    assert model_name == "claude-haiku-5-5"
    contents = {r.content for r in _active(db, user_id)}
    assert contents == {"dislikes running; likes cycling", "trains before work",
                        "had knee surgery in 2024"}  # fmt: skip
    conversation = model.params[0]["messages"][0]["content"]
    assert "I hate running but love cycling" in conversation and "Cycling is great." in conversation

    again = coach_summary.run_job(db, _claimed(job), FakeSummary(), now=NOW)  # redelivered
    assert again == {"skipped": "done_or_moved_on"}
    assert len(_active(db, user_id)) == 3
    sql = """SELECT count(*) FROM ops.ai_usage_event
              WHERE user_id = :u AND feature = 'coach_summary'"""
    assert _scalar(db, user_id, sql, role=WORKER) == 1


def test_summary_unusable_twice_writes_the_rules_summary(coach, no_static) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_big("Sure.", 12_000))
    assert _send(client, headers, "What should I eat after squats?").status_code == 200
    [job] = _jobs(db, user_id)
    bad = Call(None, Usage(input_tokens=2000), "claude-haiku-5-5", 800, "error")
    out = coach_summary.run_job(db, _claimed(job), FakeSummary(bad, bad), now=NOW)
    assert out == {"model": "rules", "facts_saved": 0, "calls": 2}
    state = _state(db, user_id)
    assert "An automatic outline" in state.summary and "after squats" in state.summary


def test_rollover_opens_epoch_two_with_the_summary(coach, no_static) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_big("Got it.", 15_000), _reply("Fresh epoch."))
    assert _send(client, headers, "one").status_code == 200
    [job] = _jobs(db, user_id)
    coach_summary.run_job(db, _claimed(job), FakeSummary(_ok("They want 3 days a week.")), now=NOW)
    assert _send(client, headers, "two").status_code == 200
    assert _state(db, user_id).epoch_no == 2
    opener = _snapshot(model.calls[1])
    assert opener.startswith("<context_snapshot ")
    assert "<previous_summary>\nThey want 3 days a week.\n</previous_summary>" in opener
    assert len(model.calls[1]["messages"]) == 3  # snapshot, message, live context
    turns = _scalar(db, user_id, """SELECT count(*) FROM coach.api_turn
                                     WHERE user_id = :u AND epoch_no = 2""")  # fmt: skip
    assert turns == 4
    assert _state(db, user_id).summary_ready is False  # the new epoch has no summary of its own


def test_rollover_waits_one_message_for_a_pending_summary(coach, no_static) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_big("A.", 15_000), _big("B.", 15_500), _reply("C."))
    assert _send(client, headers, "one").status_code == 200
    assert _send(client, headers, "two").status_code == 200  # the job hasn't run yet
    assert _state(db, user_id).epoch_no == 1
    assert model.calls[1]["messages"][0] == model.calls[0]["messages"][0]  # same epoch
    [job] = _jobs(db, user_id)
    coach_summary.run_job(db, _claimed(job), FakeSummary(_ok("Talked about A and B.")), now=NOW)
    assert _send(client, headers, "three").status_code == 200
    assert _state(db, user_id).epoch_no == 2
    assert "Talked about A and B." in _snapshot(model.calls[2])


def test_rollover_stops_waiting_when_the_job_died(coach, no_static) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_big("A.", 15_000), _reply("B."))
    assert _send(client, headers, "my first message").status_code == 200
    _sql(db, user_id, "UPDATE ops.job SET status = 'dead' WHERE user_id = :u", role=WORKER)
    assert _send(client, headers, "two").status_code == 200
    assert _state(db, user_id).epoch_no == 2
    opener = _snapshot(model.calls[1])
    assert "An automatic outline" in opener and "my first message" in opener
    assert "two" not in opener.split("<previous_summary>")[1]  # only what came before
    used = _scalar(db, user_id, "SELECT summary_model FROM coach.context_state WHERE user_id = :u")
    assert used == "rules"


def test_rollover_past_the_wait_limit_uses_the_rules_summary(coach, no_static) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_big("A.", 19_000), _reply("B."))
    assert _send(client, headers, "one").status_code == 200
    [job] = _jobs(db, user_id)
    assert job.status == "queued"  # pending, but 19,000 > 18,000: no more waiting
    assert _send(client, headers, "two").status_code == 200
    assert _state(db, user_id).epoch_no == 2
    assert "An automatic outline" in _snapshot(model.calls[1])
    out = coach_summary.run_job(db, _claimed(job), FakeSummary(), now=NOW)
    assert out == {"skipped": "done_or_moved_on"}  # epoch 1 is gone; nothing written


def test_rollover_on_a_new_prompt_version_does_not_wait(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_reply("A."), _reply("B."))
    assert _send(client, headers, "about my knee").status_code == 200
    _sql(db, user_id, """UPDATE coach.context_state SET epoch_prompt_version = 'coach_system_v0:old'
                          WHERE user_id = :u""")  # fmt: skip
    assert _send(client, headers, "two").status_code == 200
    assert _state(db, user_id).epoch_no == 2
    assert "about my knee" in _snapshot(model.calls[1])
    assert _jobs(db, user_id) == []


# ---- G4: FR-C3 ----


def test_frc3_facts_and_constraints_survive_a_rollover(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_reply("A."), _reply("B."))
    _save(db, user_id, "schedule", "trains at 6am")
    _sql(db, user_id, """INSERT INTO coach.injury (user_id, id, body_region, side, severity, source)
                          VALUES (:u, :id, 'knee', 'left', 'mild', 'coach_chat')""",
         id=new_id())  # fmt: skip
    _sql(db, user_id, """INSERT INTO coach.food_exclusion (user_id, id, kind, item)
                          VALUES (:u, :id, 'allergy', 'peanut')""", id=new_id())  # fmt: skip
    assert _send(client, headers, "one").status_code == 200
    _sql(db, user_id, """UPDATE coach.context_state SET epoch_prompt_version = 'coach_system_v0:old'
                          WHERE user_id = :u""")  # fmt: skip
    assert _send(client, headers, "two").status_code == 200
    opener = _snapshot(model.calls[1])
    assert _state(db, user_id).epoch_no == 2
    assert "- trains at 6am" in opener and "knee" in opener and "peanut (allergy)" in opener


def test_frc3_a_changed_fact_reaches_the_next_message(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_reply("A."), _reply("B."), _reply("C."), _reply("D."))
    assert _send(client, headers, "one").status_code == 200
    saved = _save(db, user_id, "preference", "likes cycling")  # e.g. the epoch summary's fact
    assert _send(client, headers, "two").status_code == 200
    turn = _texts(model.calls[1]["messages"][-2])  # the user turn before the live context
    assert "<update " in turn and "- likes cycling" in turn
    assert _send(client, headers, "three").status_code == 200
    assert "<update " not in _texts(model.calls[2]["messages"][-2])  # nothing new
    assert client.delete(f"/v1/coach/memory/{saved.id}", headers=headers).status_code == 204
    assert _send(client, headers, "four").status_code == 200
    turn = _texts(model.calls[3]["messages"][-2])
    assert "<update " in turn and "<memory>\n</memory>" in turn  # deleted in Settings


def test_frc3_list_delete_and_clear_keeps_facts(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_reply("A."))
    kept = _save(db, user_id, "goal", "run a 10k")
    gone = _save(db, user_id, "other", "owns a rowing machine")
    facts = client.get("/v1/coach/memory", headers=headers).json()["facts"]
    assert {f["id"] for f in facts} == {str(kept.id), str(gone.id)}
    assert client.delete(f"/v1/coach/memory/{gone.id}", headers=headers).status_code == 204
    assert _send(client, headers).status_code == 200
    done = client.request("DELETE", "/v1/coach/messages", headers=headers, json={"confirm": True})
    assert done.json()["kept"]["memory_facts"] == 1
    facts = client.get("/v1/coach/memory", headers=headers).json()["facts"]
    assert [f["content"] for f in facts] == ["run a 10k"]


# ---- G5: the prefix-mismatch self-heal ----


def test_mismatch_opens_a_new_epoch_and_retries_once(coach, caplog) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(_reply("First."), PrefixMismatch(MISMATCH), _reply("Healed."))
    assert _send(client, headers, "I squat on Mondays").status_code == 200
    with caplog.at_level(logging.ERROR, logger="app.coach.service"):
        r = _send(client, headers, "two")
    assert r.status_code == 200, r.text
    assert r.json()["assistant_message"]["content"] == "Healed."
    assert any("coach_prefix_mismatch" in m for m in caplog.messages)  # the alert
    assert len(model.calls) == 3
    retried = model.calls[2]
    assert len(retried["messages"]) == 3 and "I squat on Mondays" in _snapshot(retried)
    assert _state(db, user_id).epoch_no == 2
    epoch2 = _scalar(db, user_id, """SELECT count(*) FROM coach.api_turn
                                      WHERE user_id = :u AND epoch_no = 2""")  # fmt: skip
    assert epoch2 == 4
    sql = "SELECT outcome FROM ops.ai_usage_event WHERE user_id = :u AND feature = 'coach_message'"
    assert sorted(_sql(db, user_id, sql, role=WORKER).scalars().all()) == ["error", "ok", "ok"]
    assert _used(db, user_id) == 2


def test_mismatch_twice_is_unavailable_and_refunded(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    use(_reply("First."), PrefixMismatch(MISMATCH), PrefixMismatch(MISMATCH))
    assert _send(client, headers, "one").status_code == 200
    r = _send(client, headers, "two")
    assert r.status_code == 503
    err = r.json()["error"]
    assert err["code"] == "COACH_UNAVAILABLE" and err["details"]["quota_refunded"] is True
    assert _used(db, user_id) == 1
    assert _state(db, user_id).epoch_no == 1  # nothing was appended


def test_mismatch_on_a_fresh_epoch_is_not_retried(coach) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, use = coach
    model = use(PrefixMismatch(MISMATCH), _reply("never sent"))
    r = _send(client, headers, "one")
    assert r.status_code == 503 and len(model.calls) == 1  # no history to blame
    assert _used(db, user_id) == 0
