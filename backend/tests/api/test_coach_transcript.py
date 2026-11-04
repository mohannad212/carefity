"""
M6 S1 against Postgres 17: the epoch transcript stored and replayed byte for byte under RLS
(prd/05 §4.2, `01 §8.5`), epochs opening in order, and the context snapshot loaded from a real
user's profile, plan, target and weigh-ins (§4.3).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from anthropic.types.beta import BetaTextBlock, BetaThinkingBlock, BetaToolUseBlock
from sqlalchemy import text

from app.coach import context as ctx
from app.coach import epochs
from app.core.uuid7 import new_id
from tests.api.test_plans import _generate, _ready, _weigh

VERSION = "coach_system_v1:test"


def test_turns_are_stored_and_replayed_exactly(person) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db = person
    now = datetime.now(UTC)
    reply = epochs.assistant_turn(
        [
            BetaThinkingBlock(type="thinking", thinking="", signature="sig=="),
            BetaTextBlock(type="text", text="Checking — «один момент»"),
            BetaToolUseBlock(type="tool_use", id="toolu_1", name="get_today", input={}),
        ]
    )
    turns = [
        epochs.user_turn([epochs.text_block("<context_snapshot/>")]),
        epochs.user_turn([epochs.text_block("Can I have pizza?")]),
        epochs.system_turn("<live_context/>", clear_at_next_user=True),
        reply,
    ]
    with db.transaction(user_id) as conn:
        state = epochs.open_epoch(conn, user_id, now=now, prompt_version=VERSION)
        assert (state.epoch_no, state.next_seq) == (1, 0)
        epochs.append_turns(conn, user_id, state, turns, at=now)
    with db.transaction(user_id) as conn:
        stored = conn.execute(
            text("SELECT content FROM coach.api_turn WHERE user_id = :u ORDER BY seq"),
            {"u": user_id},
        ).scalars()
        assert list(stored) == [t.body for t in turns]  # the exact bytes
        assert epochs.load_messages(conn, user_id) == [t.message() for t in turns]
        state = epochs.load_state(conn, user_id)
        assert (state.next_seq, state.prompt_version) == (4, VERSION)

        # The next epoch starts empty; the old one's turns stay where they are.
        later = now + timedelta(days=15)
        assert epochs.rollover_reason(state, now=later, prompt_version=VERSION) == "age"
        nxt = epochs.open_epoch(conn, user_id, now=later, prompt_version=VERSION)
        assert (nxt.epoch_no, nxt.next_seq, nxt.prompt_tokens) == (2, 0, 0)
        assert epochs.load_messages(conn, user_id) == []
        kept = conn.execute(
            text("SELECT count(*) FROM coach.api_turn WHERE user_id = :u AND epoch_no = 1"),
            {"u": user_id},
        ).scalar_one()
        assert kept == 4


def test_the_transcript_is_private(person) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db = person
    now = datetime.now(UTC)
    with db.transaction(user_id) as conn:
        state = epochs.open_epoch(conn, user_id, now=now, prompt_version=VERSION)
        epochs.append_turns(conn, user_id, state, [epochs.user_turn([])], at=now)
    with db.transaction(new_id()) as conn:  # someone else
        assert conn.execute(text("SELECT count(*) FROM coach.api_turn")).scalar_one() == 0


def test_the_snapshot_is_loaded_from_the_users_data(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = _ready(person)
    now = datetime.now(UTC)
    for days_ago, kg in ((10, 71.0), (6, 70.6), (2, 70.2)):
        assert _weigh(client, headers, kg, now - timedelta(days=days_ago)).status_code == 201
    plan = _generate(client, headers, "onboarding").json()["plan_id"]
    assert client.post(f"/v1/plans/{plan}/activate", headers=headers).status_code == 200
    with db.transaction(user_id) as conn:
        conn.execute(
            text("""INSERT INTO coach.injury (user_id, id, body_region, side, severity, source)
                    VALUES (:u, gen_random_uuid(), 'knee', 'left', 'mild', 'settings')"""),
            {"u": user_id},
        )
        conn.execute(
            text("""INSERT INTO coach.memory_fact (user_id, id, kind, content)
                    VALUES (:u, gen_random_uuid(), 'preference', 'trains before work')"""),
            {"u": user_id},
        )
        data = ctx.load_snapshot_data(conn, user_id, now)

    # The test user signed up with locale en-US, so imperial (prd/02 §5.2).
    assert data.units == "imperial" and data.sex == "female" and data.height_cm == 165
    assert data.profile is not None and data.profile.goal == "lose_fat"
    assert data.injuries[0].region == "knee" and data.injuries[0].side == "left"
    assert data.plan is not None and data.plan.week_no >= 1 and data.plan.weeks == 4
    assert data.target is not None and data.target.method == "mifflin_st_jeor"  # F15
    assert data.trends.weight_kg_per_week is not None and data.trends.weight_kg_per_week < 0
    assert data.memory == ("trains before work",)
    out = ctx.render_snapshot(data)
    assert 'injuries="knee (left, mild)"' in out
    assert "- trains before work" in out
    assert "kg" not in out and 'height="5 ft 5 in (165 cm)"' in out  # C2
    assert ctx.estimate_tokens(out) <= ctx.SNAPSHOT_TOKEN_BUDGET
