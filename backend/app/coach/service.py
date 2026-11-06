"""
app/coach/service.py
====================

WHY THIS FILE EXISTS
--------------------
One chat message, end to end (prd/05 §3, prd/02 §5.9): the checks, the lease and the quota in
a short first transaction; the model loop with no transaction open; and everything it
produced written in a short second transaction. Getting this order right is what makes the
coach safe to run under concurrency, cheap to retry and honest about usage.

HOW IT WORKS
------------
**`prepare()` is tx1 (milliseconds).**
1. The message's own idempotency key (`ops.idempotency_key`). A finished reply is replayed as
   JSON without calling the model; a reply that failed is retried with the same user message;
   a key still in progress answers `409 IDEMPOTENCY_IN_PROGRESS`. (The generic middleware skips
   this route: it can't replay a stream.)
2. `403 COACHING_PAUSED` while a safety event pauses coaching; `403 CONSENT_REQUIRED` without
   the `health_data` consent.
3. The lease: `coach.context_state.busy_until = now() + 2 min`, only if it's free
   (`409 COACH_BUSY`). A lease expires by itself, so a crashed worker frees it; an advisory lock
   would hold a pooled connection for the whole stream (§3).
4. The daily cost cap (§13.3: $0.03 free, $1.00 Pro) and one `coach_message` unit
   (`429 QUOTA_EXHAUSTED`, `daily_limit` for free, `fair_use` for Pro).
5. The user's message is saved. Any error rolls the whole transaction back, the lease included.

**`generate()` runs the reply (no transaction open while the model works, `01 §15.3`).**
- A short read builds the context: the epoch state, whether it must roll over (§4.5), the
  snapshot (§4.3), what changed since the last turn (§4.4) and the live context.
- The model loop: at most 4 tool rounds within 30 s; every tool call of a round is answered in
  one user turn. Text is passed to `emit` as it streams.
- **tx2** appends the new turns to the epoch exactly (`epochs.py`), saves the assistant
  message, writes one `ops.ai_usage_event` per model call, marks the key done and clears the
  lease.
- **Failures (§15):** before the first text, one retry after about a second; then
  `COACH_UNAVAILABLE`, the unit refunded and the message kept for "Tap to retry". During the
  stream, the partial reply is kept as `failed`, refunded too. Nothing is appended to the
  transcript for a failed reply, so a retry starts from the same history.
- **Haiku refusals (§8.6)** get our template and a refunded unit; Sonnet and Opus have the
  server-side fallback (C13), so a refusal there means every model declined.

**Safety (§8, `app/coach/safety/`).**
- **Pre-screen and classifier (§8.1-§8.2):** before any model call. A confirmed hit (or a
  classifier that failed, which fails closed) is answered with its template (A-E); the chat
  model is never called, the category's action runs (`safety/actions.py`), the unit is refunded
  (a safety reply never costs a message), and the user message and the template go into the
  transcript so the next reply knows what happened. A hit the classifier rejects goes on to the
  model as usual. The classifier call is metered as `safety_classifier`.
- **Output guard (§8.4):** every delta passes through `OutputGuard`, which releases whole
  sentences only. A sentence that breaks a rule is never sent: the stream is stopped, the safe
  ending is sent and saved after what was already shown, and a `safety_event` with `detector =
  output_guard` is recorded. The user did get a reply, so the unit isn't refunded.

`emit(event, data)` is how the route streams; it's called from the generation thread, which
carries on if the phone disconnects (§5.9: "the server keeps generating").
"""

from __future__ import annotations

import json
import logging
import math
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.api.v1.idempotency import fingerprint
from app.coach import context as ctx
from app.coach import epochs, llm, onboarding
from app.coach import summary as coach_summary
from app.coach.epochs import Turn
from app.coach.llm import Usage
from app.coach.model import (
    CoachModel,
    ModelReply,
    ModelUnavailable,
    PrefixMismatch,
    StreamStopped,
)
from app.coach.prompt import COACH_SYSTEM, COACH_SYSTEM_NAME, prompt_version, sorted_tools
from app.coach.safety import actions as safety_actions
from app.coach.safety import content as safety_content
from app.coach.safety.classifier import SafetyClassifier, Verdict
from app.coach.safety.output_guard import GuardStop, OutputGuard
from app.coach.safety.prescreen import Hit, screen
from app.coach.tools.base import Toolbox, ToolUser
from app.config import settings
from app.core.problems import ApiError
from app.core.uuid7 import id_time, new_id
from app.db.queries import billing
from app.db.queries import identity as identity_q
from app.db.session import Database
from app.engine.core.energy import floor_kcal

logger = logging.getLogger(__name__)

FEATURE = "coach_message"
PATH = "/v1/coach/messages"


@dataclass(frozen=True)
class Channel:
    """Which conversation a message belongs to: the coach's chat, or onboarding (M6 S6).

    Both run the same loop (tx1, the model, tx2, safety); they differ in what they spend, the
    prompt and tools they use, and their epochs: the coach rolls over (§4.5), onboarding is
    epoch 0 for good (§9)."""

    name: str
    feature: str  # billing.usage_counter / plan_limit
    usage_feature: str  # ops.ai_usage_event.feature for the chat model's calls
    path: str
    period: str  # the allowance's period: 'day' or 'month'
    system_name: str
    system: str

    @property
    def is_onboarding(self) -> bool:
        return self.name == "onboarding"


COACH = Channel("coach", FEATURE, FEATURE, PATH, "day", COACH_SYSTEM_NAME, COACH_SYSTEM)
ONBOARDING = Channel("onboarding", "onboarding_message", "onboarding", "/v1/onboarding/messages",
                     "month", onboarding.PROMPT_NAME, onboarding.PROMPT)  # fmt: skip
MAX_CHARS = 4000
MAX_STORED_CHARS = 8000  # coach.message.content
LEASE = timedelta(minutes=2)
MAX_TOOL_ROUNDS = 4
DEADLINE_S = 30.0
RETRY_DELAY_S = 1.0
ABANDONED_AFTER = timedelta(minutes=5)
RESOURCES_URL = "https://findahelpline.com"
# §13.3, in micro-USD per day.
DAILY_COST_CAP = {"free": 30_000, "pro": 1_000_000}

REFUSAL_TEXT = (
    "I can't help with that one, but I'm happy to help with your training, your food or your "
    "plan. What would you like to work on?"
)
TOOL_LIMIT_RESULT = '{"error":"tool_round_limit","message":"No more tools in this reply."}'

Emit = Callable[[str, dict[str, Any]], None]


# ---- tx1 ----


@dataclass(frozen=True)
class UsageOut:
    used: int
    limit: int
    bonus: int

    def json(self) -> dict[str, int]:
        return {"used": self.used, "limit": self.limit, "bonus": self.bonus}


@dataclass(frozen=True)
class Accepted:
    user_id: uuid.UUID
    tier: str
    key: uuid.UUID
    message_id: uuid.UUID
    created_at: datetime
    content: str
    period: date
    usage: UsageOut
    units: str
    timezone: str
    channel: Channel = COACH

    def user_message(self) -> dict[str, Any]:
        return {"id": str(self.message_id), "created_at": _iso(self.created_at)}


@dataclass(frozen=True)
class Replay:
    body: dict[str, Any]


KEY_CLAIM = text("""
    INSERT INTO ops.idempotency_key (user_id, key, request_fingerprint, status)
    VALUES (:u, :k, :fp, 'in_progress') ON CONFLICT (user_id, key) DO NOTHING
    """)
KEY_EXISTING = text("""
    SELECT request_fingerprint, status, response_status, response_body, created_at
      FROM ops.idempotency_key WHERE user_id = :u AND key = :k FOR UPDATE
    """)
KEY_RECLAIM = text("""
    UPDATE ops.idempotency_key SET status = 'in_progress', response_status = NULL,
           response_body = CAST(:body AS jsonb), created_at = now()
     WHERE user_id = :u AND key = :k
    """)
KEY_BODY = text("""
    UPDATE ops.idempotency_key SET response_body = CAST(:body AS jsonb)
     WHERE user_id = :u AND key = :k
    """)
KEY_DONE = text("""
    UPDATE ops.idempotency_key SET status = 'done', response_status = :status,
           response_body = CAST(:body AS jsonb)
     WHERE user_id = :u AND key = :k
    """)
PAUSED = text("""
    SELECT category FROM coach.safety_event
     WHERE user_id = :u AND action = 'coaching_paused' AND resolved_at IS NULL
     ORDER BY created_at DESC LIMIT 1
    """)
USER = text("""
    SELECT quota_timezone, timezone, unit_system FROM identity.app_user WHERE id = :u
    """)
ENSURE_STATE = text("""
    INSERT INTO coach.context_state (user_id) VALUES (:u) ON CONFLICT (user_id) DO NOTHING
    """)
LEASE_TAKE = text("""
    UPDATE coach.context_state SET busy_until = now() + make_interval(secs => :secs)
     WHERE user_id = :u AND (busy_until IS NULL OR busy_until < now())
    """)
LEASE_FREE = text("UPDATE coach.context_state SET busy_until = NULL WHERE user_id = :u")
LIMIT = text("""SELECT limit_value FROM billing.plan_limit
                 WHERE tier = :t AND feature = :f AND period = :p""")
COUNTER = text("""SELECT used, bonus FROM billing.usage_counter
                   WHERE user_id = :u AND feature = :f AND period_start = :d""")
# Migration 0008: only the request user's own sum, never other rows.
SPENT_TODAY = text("SELECT ops.my_ai_cost_since(:since)")
INSERT_MESSAGE = text("""
    INSERT INTO coach.message (user_id, created_at, id, role, content, model, input_tokens,
        cached_input_tokens, output_tokens, cost_micro_usd, tool_calls, safety_category, status)
    VALUES (:u, :at, :id, :role, :content, :model, :input, :cached, :output, :cost,
            CAST(:tools AS jsonb), :safety, :status)
    """)


def _iso(value: datetime) -> str:
    return value.astimezone(ZoneInfo("UTC")).isoformat().replace("+00:00", "Z")


def message_ids() -> tuple[uuid.UUID, datetime]:
    """A new message id and its created_at, which is the id's own time (lookups by id)."""
    mid = new_id()
    return mid, id_time(mid)


def prepare(
    db: Database,
    user_id: uuid.UUID,
    tier: str,
    key: uuid.UUID,
    content: str,
    now: datetime,
    channel: Channel = COACH,
) -> Accepted | Replay:
    """tx1 (§3). Raises `ApiError` for every refusal; nothing is spent then."""
    if len(content) > MAX_CHARS:
        raise ApiError("MESSAGE_TOO_LONG", details={"max_chars": MAX_CHARS})
    if not content.strip():
        raise ApiError("VALIDATION_ERROR", details={"fields": [{"field": "content",
                                                                 "issue": "empty"}]})  # fmt: skip
    fp = fingerprint("POST", channel.path, json.dumps({"content": content}).encode())
    with db.transaction(user_id) as conn:
        reuse = _claim_key(conn, user_id, key, fp)
        if isinstance(reuse, Replay):
            return reuse
        raise_if_paused(conn, user_id)
        if not identity_q.consents(conn, user_id).get("health_data", False):
            raise ApiError(
                "CONSENT_REQUIRED",
                details={
                    "purpose": "health_data",
                    "document_version": settings.legal_health_data,
                },
            )
        if channel.is_onboarding:
            onboarding.check_can_send(conn, user_id)  # epoch 0 only, 30 user messages
        conn.execute(ENSURE_STATE, {"u": user_id})
        if conn.execute(LEASE_TAKE, {"u": user_id, "secs": LEASE.total_seconds()}).rowcount != 1:
            raise ApiError("COACH_BUSY")
        user = conn.execute(USER, {"u": user_id}).one()
        quota_tz = ZoneInfo(user.quota_timezone)
        today = now.astimezone(quota_tz).date()
        period = today.replace(day=1) if channel.period == "month" else today
        usage = _use_quota(conn, user_id, tier, period, quota_tz, now, channel, today)
        if reuse is not None:
            message_id, created_at = reuse
        else:
            message_id, created_at = message_ids()
            conn.execute(
                INSERT_MESSAGE,
                {
                    "u": user_id,
                    "at": created_at,
                    "id": message_id,
                    "role": "user",
                    "content": content,
                    "model": None,
                    "input": None,
                    "cached": None,
                    "output": None,
                    "cost": None,
                    "tools": None,
                    "safety": None,
                    "status": "complete",
                },
            )
        accepted = Accepted(
            user_id=user_id,
            tier=tier,
            key=key,
            message_id=message_id,
            created_at=created_at,
            content=content,
            period=period,
            usage=usage,
            units=user.unit_system,
            timezone=user.timezone,
            channel=channel,
        )
        conn.execute(
            KEY_BODY,
            {
                "u": user_id,
                "k": key,
                "body": epochs.dumps({"user_message": accepted.user_message()}),
            },
        )
    return accepted


def raise_if_paused(conn: Connection, user_id: uuid.UUID) -> None:
    """`403 COACHING_PAUSED` while a safety event pauses coaching (§8.1)."""
    paused = conn.execute(PAUSED, {"u": user_id}).scalar_one_or_none()
    if paused is not None:
        details: dict[str, Any] = {"resources_url": RESOURCES_URL}
        if paused == "suspected_minor":  # the app asks for the birth date (template E)
            details["action_required"] = "confirm_age"
        raise ApiError("COACHING_PAUSED", details=details)


def _claim_key(
    conn: Connection, user_id: uuid.UUID, key: uuid.UUID, fp: bytes
) -> Replay | tuple[uuid.UUID, datetime] | None:
    """None: a new message. A (id, created_at): retry that message. Replay: the saved reply."""
    if conn.execute(KEY_CLAIM, {"u": user_id, "k": key, "fp": fp}).rowcount == 1:
        return None
    row = conn.execute(KEY_EXISTING, {"u": user_id, "k": key}).one()
    if bytes(row.request_fingerprint) != fp:
        raise ApiError("IDEMPOTENCY_KEY_REUSED")
    body: dict[str, Any] = row.response_body or {}
    if row.status == "done" and row.response_status == 200:
        return Replay(body)
    saved = body.get("user_message")
    abandoned = (
        row.status == "in_progress"
        and row.created_at < datetime.now(row.created_at.tzinfo) - ABANDONED_AFTER
    )
    retryable = row.status == "done" and body.get("retryable") is True
    if not (abandoned or retryable):
        raise ApiError("IDEMPOTENCY_IN_PROGRESS", headers={"Retry-After": "2"})
    conn.execute(KEY_RECLAIM, {"u": user_id, "k": key, "body": epochs.dumps(body)})
    if saved is None:
        return None
    mid = uuid.UUID(saved["id"])
    return mid, id_time(mid)


def _use_quota(
    conn: Connection,
    user_id: uuid.UUID,
    tier: str,
    period: date,
    quota_tz: ZoneInfo,
    now: datetime,
    channel: Channel = COACH,
    today: date | None = None,
) -> UsageOut:
    feature = channel.feature
    limit_row = conn.execute(LIMIT, {"t": tier, "f": feature, "p": channel.period})
    limit = int(limit_row.scalar_one_or_none() or 0)
    day_start = datetime.combine(today or period, datetime.min.time(), quota_tz)
    if channel.period == "month":
        next_period = (period + timedelta(days=32)).replace(day=1)
        resets = _iso(datetime.combine(next_period, datetime.min.time(), quota_tz))
        reason = "monthly_limit"
    else:
        resets = _iso(day_start + timedelta(days=1))
        reason = "daily_limit" if tier == "free" else "fair_use"
    spent = conn.execute(SPENT_TODAY, {"since": day_start}).scalar_one()
    counter = conn.execute(COUNTER, {"u": user_id, "f": feature, "d": period}).one_or_none()
    used, bonus = (counter.used, counter.bonus) if counter else (0, 0)

    def exhausted(why: str) -> ApiError:
        return ApiError(
            "QUOTA_EXHAUSTED",
            details={
                "feature": feature,
                "reason": why,
                "used": used,
                "limit": limit,
                "bonus": bonus,
                "resets_at": resets,
                "options": ["upgrade"] if tier == "free" and why == "daily_limit" else [],
            },
        )

    if spent >= DAILY_COST_CAP.get(tier, DAILY_COST_CAP["free"]):
        raise exhausted("fair_use")
    if limit <= 0:
        raise exhausted(reason)
    got = billing.use_unit(conn, user_id, feature, period, limit)
    if got is None:
        raise exhausted(reason)
    return UsageOut(got.used, limit, got.bonus)


# ---- the reply ----


@dataclass
class _Call:
    reply: ModelReply | None
    outcome: llm.Outcome
    usage: Usage
    model: str
    latency_ms: int
    feature: str | None = None  # None: the channel's chat model


@dataclass
class Result:
    status: str  # 'complete' | 'failed' | 'unavailable'
    assistant_message: dict[str, Any] | None
    actions: list[dict[str, Any]] = field(default_factory=list)
    error: dict[str, Any] | None = None


SEX = text("SELECT sex FROM identity.app_user WHERE id = :u")
LIVE_TODAY = text("""
    SELECT kcal, target_kcal FROM nutrition.daily_summary WHERE user_id = :u AND local_date = :d
    """)
LIVE_TARGET = text("""
    SELECT kcal FROM nutrition.target WHERE user_id = :u AND effective_from <= :d
     ORDER BY effective_from DESC LIMIT 1
    """)
LIVE_SESSION = text("""
    SELECT s.title, EXISTS (SELECT 1 FROM training.workout w
                             WHERE w.user_id = s.user_id AND w.plan_session_id = s.id
                               AND w.ended_at IS NOT NULL) AS done
      FROM training.plan_session s JOIN training.plan p
        ON p.user_id = s.user_id AND p.id = s.plan_id AND p.status = 'active'
     WHERE s.user_id = :u AND s.scheduled_on = :d
     ORDER BY s.day_no LIMIT 1
    """)


def load_live(conn: Connection, a: Accepted, now: datetime) -> ctx.LiveData:
    local = now.astimezone(ZoneInfo(a.timezone))
    today = local.date()
    day = conn.execute(LIVE_TODAY, {"u": a.user_id, "d": today}).one_or_none()
    target = day.target_kcal if day is not None and day.target_kcal is not None else None
    if target is None:
        target = conn.execute(LIVE_TARGET, {"u": a.user_id, "d": today}).scalar_one_or_none()
    session = conn.execute(LIVE_SESSION, {"u": a.user_id, "d": today}).one_or_none()
    return ctx.LiveData(
        local_time=local.replace(tzinfo=None),
        tier=a.tier,
        messages_left_today=(
            max(0, a.usage.limit + a.usage.bonus - a.usage.used)
            if a.tier == "free" and not a.channel.is_onboarding
            else None
        ),
        today_kcal=float(day.kcal) if day is not None else 0.0,
        target_kcal=float(target) if target is not None else None,
        today_session=(
            "rest day"
            if session is None
            else f"{session.title} (done)" if session.done else session.title
        ),
    )


def static_tokens(tools: list[dict[str, Any]]) -> int:
    """Roughly the shared prefix (system + tools), subtracted from the prompt for §4.5."""
    return math.ceil((len(COACH_SYSTEM) + len(json.dumps(tools))) / 4)


def generate(
    db: Database,
    model: CoachModel | None,
    toolbox: Toolbox,
    a: Accepted,
    emit: Emit,
    now: datetime | None = None,
    sleep: Callable[[float], None] = time.sleep,
    classifier: SafetyClassifier | None = None,
) -> Result:
    """The reply to an accepted message. Always frees the lease; never raises."""
    now = now or datetime.now(ZoneInfo("UTC"))
    try:
        return _generate(db, model, toolbox, a, emit, now, sleep, classifier)
    except Exception:  # a bug must not keep the lease or the unit
        logger.exception("coach reply failed")
        return _fail(db, a, emit, [], partial="", code="INTERNAL_ERROR")


def _generate(
    db: Database,
    model: CoachModel | None,
    toolbox: Toolbox,
    a: Accepted,
    emit: Emit,
    now: datetime,
    sleep: Callable[[float], None],
    classifier: SafetyClassifier | None,
) -> Result:
    content = safety_content.load(settings.app_env)
    hit = screen(a.content, content).first
    verdict = _classify(classifier, a.content, hit) if hit is not None else None
    ch = a.channel
    tools = sorted_tools(toolbox.definitions())
    version = prompt_version(tools, ch.system, ch.system_name)
    route = llm.route("onboarding") if ch.is_onboarding else llm.chat_route(a.tier)

    draft: dict[str, Any] = {}
    with db.transaction(a.user_id) as conn:
        state = epochs.load_state(conn, a.user_id)
        if ch.is_onboarding:  # epoch 0 starts with its first message and never rolls over
            rollover: epochs.RolloverReason | None = "first" if state.started_at is None else None
            draft = onboarding.load_draft(conn, a.user_id)
        else:
            rollover = _rollover(conn, a, state, now, version)
        data = ctx.load_snapshot_data(conn, a.user_id, now)  # after any summary was written
        live = load_live(conn, a, now)
        history = [] if rollover else epochs.load_messages(conn, a.user_id)
        sex = conn.execute(SEX, {"u": a.user_id}).scalar_one_or_none()

    live_text = ctx.render_live(live)
    new_turns = _opening_turns(a, data, state, rollover, live_text)

    calls: list[_Call] = []
    if verdict is not None:
        if verdict.model is not None:
            calls.append(_Call(None, verdict.outcome, verdict.usage, verdict.model,
                               verdict.latency_ms, "safety_classifier"))  # fmt: skip
        if verdict.is_genuine:
            assert hit is not None
            category = hit.category if verdict.failed else verdict.category
            return _safety_reply(db, a, emit, content, category, new_turns, rollover is not None,
                                 version, data, calls)  # fmt: skip

    if model is None:  # no model configured: only a safety reply could be given (above)
        return _fail(db, a, emit, calls, partial="")

    tool_user = ToolUser(a.user_id, a.tier, a.units, a.timezone)
    system = llm.static_system(ch.system)
    actions: list[dict[str, Any]] = []
    texts: list[str] = []
    streamed = {"any": False}
    sent: list[str] = []  # every sentence that reached the user, kept if the stream breaks
    deadline = time.monotonic() + DEADLINE_S
    refused = False
    guard = OutputGuard(content, floor_kcal(sex, 0.0))

    def release(sentences: list[str] | str) -> None:
        for sentence in [sentences] if isinstance(sentences, str) else sentences:
            if sentence:
                streamed["any"] = True
                sent.append(sentence)
                emit("delta", {"text": sentence})

    def on_text(delta: str) -> None:
        release(guard.feed(delta))

    healed = False
    round_no = -1
    while round_no < MAX_TOOL_ROUNDS:
        round_no += 1
        params = llm.request_params(
            route,
            system=system,
            messages=history + [t.message() for t in new_turns],
            tools=tools or None,
        )
        try:
            reply = _call(model, params, on_text, streamed, calls, route.model, sleep)
            if reply is not None:
                release(guard.flush())
        except PrefixMismatch:
            if healed or round_no > 0 or not history or streamed["any"]:
                return _fail(db, a, emit, calls, partial="".join(sent), streamed=streamed["any"])
            # §4.2.5: alert, open a new epoch from a summary, retry once.
            healed = True
            logger.error("coach_prefix_mismatch: user %s epoch %s; opening a new epoch",
                         a.user_id, state.epoch_no)  # fmt: skip
            with db.transaction(a.user_id) as conn:
                state = epochs.load_state(conn, a.user_id)
                if not state.summary_ready:
                    coach_summary.write_rules_summary(conn, a.user_id, state, a.created_at)
                data = ctx.load_snapshot_data(conn, a.user_id, now)
            rollover = "prefix_mismatch"
            history = []
            new_turns = _opening_turns(a, data, state, rollover, live_text)
            round_no = -1
            continue
        except (GuardStop, StreamStopped) as exc:
            stop = exc.cause if isinstance(exc, StreamStopped) else exc
            if not isinstance(stop, GuardStop):
                raise
            if isinstance(exc, StreamStopped):
                calls.append(_Call(None, "ok", exc.usage, exc.model, exc.latency_ms))
            return _guarded(db, a, emit, content, stop, new_turns, rollover is not None, version,
                            data, calls, "".join(sent), actions, tools)  # fmt: skip
        if reply is None:
            try:  # the sentence the guard was still holding: shown and kept if it's safe
                release(guard.flush())
            except GuardStop:
                pass
            return _fail(db, a, emit, calls, partial="".join(sent), streamed=streamed["any"])
        new_turns.append(epochs.assistant_turn(reply.content))
        if reply.stop_reason == "refusal":
            refused = True
            if not reply.text():
                streamed["any"] = True
                emit("delta", {"text": REFUSAL_TEXT})
                texts.append(REFUSAL_TEXT)
            else:
                texts.append(reply.text())
            break
        texts.append(reply.text())
        uses = reply.tool_uses()
        if reply.stop_reason != "tool_use" or not uses:
            break
        results = []
        out_of_rounds = round_no == MAX_TOOL_ROUNDS or time.monotonic() > deadline
        for use in uses:
            if out_of_rounds:
                results.append(_tool_result(use["id"], TOOL_LIMIT_RESULT, True))
                continue
            emit("status", {"text": toolbox.status(use["name"])})
            outcome = toolbox.run(db, tool_user, use["name"], use.get("input"), now)
            if outcome.draft is not None:  # onboarding: merge, stream the draft (02 §5.4)
                draft = onboarding.merge(draft, outcome.draft)
                emit("profile_draft", onboarding.event(draft))
                outcome = replace(outcome, content=onboarding.tool_result(draft))
            results.append(_tool_result(use["id"], outcome.content, outcome.is_error))
            if outcome.action is not None:
                actions.append(outcome.action)
                emit("action", outcome.action)
        new_turns.append(epochs.tool_results_turn(results))
        if out_of_rounds:
            break

    reply_text = "".join(texts).strip() or REFUSAL_TEXT
    return _complete(db, a, emit, new_turns, rollover is not None, version, data, calls,
                     reply_text, actions, refused, tools)  # fmt: skip


def _rollover(
    conn: Connection, a: Accepted, state: epochs.EpochState, now: datetime, version: str
) -> epochs.RolloverReason | None:
    """§4.5: whether this message opens a new epoch, and the summary it will carry.

    A rollover for size or age waits one message for the summary job when it's still
    pending (the old epoch is still valid). Anything that can't wait (a new prompt version)
    or a job that never came uses the rules-built summary instead."""
    reason = epochs.rollover_reason(state, now=now, prompt_version=version)
    if reason is None or reason == "first" or state.summary_ready:
        return reason
    if reason in ("tokens", "age") and epochs.can_wait(state, now):
        if coach_summary.queue(conn, a.user_id, state.epoch_no, a.tier):
            return None
    coach_summary.write_rules_summary(conn, a.user_id, state, a.created_at)
    return reason


def _opening_turns(
    a: Accepted,
    data: ctx.SnapshotData,
    state: epochs.EpochState,
    rollover: epochs.RolloverReason | None,
    live_text: str,
) -> list[Turn]:
    """The turns this message appends: the snapshot when an epoch opens, the user's text with
    any update (§4.4), and the live context."""
    new_turns: list[Turn] = []
    if rollover and not a.channel.is_onboarding:  # onboarding has no profile to show yet
        new_turns.append(epochs.user_turn([epochs.text_block(ctx.render_snapshot(data))]))
    blocks = [epochs.text_block(a.content)]
    update = (
        None
        if rollover or a.channel.is_onboarding
        else ctx.render_update(data, state.context_hashes)
    )
    if update:
        # A system message must sit just before an assistant turn (or last), so the permanent
        # update rides in the user's turn as data; the live context is the turn-scoped one.
        blocks.append(epochs.text_block(update))
    if settings.coach_beta_clear_at:
        new_turns.append(epochs.user_turn(blocks))
        new_turns.append(epochs.system_turn(live_text, clear_at_next_user=True))
    else:
        blocks.append(epochs.text_block(live_text))  # retained, never deleted (§4.4)
        new_turns.append(epochs.user_turn(blocks))
    return new_turns


def _tool_result(tool_use_id: str, content: str, is_error: bool) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "tool_result", "tool_use_id": tool_use_id,
                              "content": content}  # fmt: skip
    if is_error:
        result["is_error"] = True
    return result


def _call(
    model: CoachModel,
    params: dict[str, Any],
    on_text: Callable[[str], None],
    streamed: dict[str, bool],
    calls: list[_Call],
    model_id: str,
    sleep: Callable[[float], None],
) -> ModelReply | None:
    """One model call, retried once if nothing has reached the user yet (§15)."""
    for attempt in (1, 2):
        started = time.perf_counter()
        try:
            reply = model.run(params, on_text)
        except PrefixMismatch:
            calls.append(_Call(None, "error", Usage(), model_id, llm.elapsed_ms(started)))
            raise
        except ModelUnavailable as exc:
            outcome: llm.Outcome = "timeout" if exc.kind == "timeout" else "error"
            calls.append(_Call(None, outcome, Usage(), model_id, llm.elapsed_ms(started)))
            if attempt == 1 and not (exc.text_started or streamed["any"]):
                sleep(RETRY_DELAY_S)
                continue
            return None
        outcome = "refusal" if reply.stop_reason == "refusal" else "ok"
        calls.append(_Call(reply, outcome, reply.usage, reply.model, reply.latency_ms))
        return reply
    return None


def _record_calls(conn: Connection, a: Accepted, calls: list[_Call]) -> tuple[Usage, int]:
    total = Usage()
    cost = 0
    for c in calls:
        total = total + c.usage
        cost += llm.record_usage(
            conn,
            user_id=a.user_id,
            tier=a.tier,
            feature=c.feature or a.channel.usage_feature,
            model=c.model,
            usage=c.usage,
            latency_ms=c.latency_ms,
            outcome=c.outcome,
        )
    return total, cost


def _assistant_row(
    a: Accepted,
    content: str,
    status: str,
    total: Usage,
    cost: int,
    model: str | None,
    actions: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    mid, at = message_ids()
    while at <= a.created_at:  # the reply sorts after its message; the id stays its own time
        time.sleep(0.001)
        mid, at = message_ids()
    row = {
        "u": a.user_id,
        "at": at,
        "id": mid,
        "role": "assistant",
        "content": content[:MAX_STORED_CHARS],
        "model": model,
        "input": total.input_tokens,
        "cached": total.cache_read_tokens,
        "output": total.output_tokens,
        "cost": cost,
        "tools": epochs.dumps(actions) if actions else None,
        "safety": None,
        "status": status,
    }
    out = {
        "id": str(mid),
        "created_at": _iso(at),
        "role": "assistant",
        "content": row["content"],
        "status": status,
        "actions": actions,
    }
    return row, out


def _complete(
    db: Database,
    a: Accepted,
    emit: Emit,
    new_turns: list[Turn],
    new_epoch: bool,
    version: str,
    data: ctx.SnapshotData,
    calls: list[_Call],
    reply_text: str,
    actions: list[dict[str, Any]],
    refused: bool,
    tools: list[dict[str, Any]],
) -> Result:
    last = next((c for c in reversed(calls) if c.reply is not None), None)
    with db.transaction(a.user_id) as conn:
        state = _epoch_for(conn, a, new_epoch, version)
        epochs.append_turns(conn, a.user_id, state, new_turns, at=a.created_at)
        if last is not None and not a.channel.is_onboarding:
            per_user = max(0, last.usage.prompt_tokens - static_tokens(tools))
            epochs.record_prompt_tokens(conn, a.user_id, state, per_user)
            if state.summary_due and not state.summary_ready:  # §4.5: ready before 14,000
                coach_summary.queue(conn, a.user_id, state.epoch_no, a.tier)
        epochs.save_hashes(conn, a.user_id, state, ctx.section_hashes(data))
        total, cost = _record_calls(conn, a, calls)
        row, message = _assistant_row(
            a, reply_text, "complete", total, cost, last.model if last else None, actions
        )
        conn.execute(INSERT_MESSAGE, row)
        refunded = False
        if refused and a.tier == "free":  # §8.6: Haiku has no server-side fallback
            refunded = billing.refund_unit(conn, a.user_id, a.channel.feature, a.period)
        body = {"user_message": a.user_message(), "assistant_message": message,
                "quota_refunded": refunded}  # fmt: skip
        conn.execute(
            KEY_DONE, {"u": a.user_id, "k": a.key, "status": 200, "body": epochs.dumps(body)}
        )
        conn.execute(LEASE_FREE, {"u": a.user_id})
    emit("message.completed", {"assistant_message": message})
    return Result("complete", message, actions)


def _epoch_for(conn: Connection, a: Accepted, new_epoch: bool, version: str) -> epochs.EpochState:
    """The epoch tx2 appends to: the current one, or a new one (coach: n+1; onboarding: epoch
    0 gets its start time and prompt version)."""
    if not new_epoch:
        return epochs.load_state(conn, a.user_id)
    if a.channel.is_onboarding:
        return epochs.start_onboarding(conn, a.user_id, now=a.created_at, prompt_version=version)
    return epochs.open_epoch(conn, a.user_id, now=a.created_at, prompt_version=version)


def _classify(classifier: SafetyClassifier | None, message: str, hit: Hit) -> Verdict:
    """§8.2. No classifier configured counts as a failed one: the hit is genuine."""
    if classifier is None:
        return Verdict.fail_closed(hit, "error")
    try:
        return classifier.classify(message, hit)
    except Exception:  # fails closed, whatever went wrong
        return Verdict.fail_closed(hit, "error")


def _finish(
    db: Database,
    a: Accepted,
    emit: Emit,
    new_turns: list[Turn],
    new_epoch: bool,
    version: str,
    data: ctx.SnapshotData,
    calls: list[_Call],
    *,
    reply: Callable[[Connection], Written],
    safety: str | None,
    refund: bool,
) -> Result:
    """tx2 for a reply the server wrote (a safety template or a guarded ending): the turns, the
    message and its safety category, the calls, the key and the lease, in one transaction. The
    events in `Written.announce` are sent once it has committed."""
    with db.transaction(a.user_id) as conn:
        written = reply(conn)
        text_, actions = written.text, written.actions
        new_turns = [*new_turns, epochs.assistant_turn([epochs.text_block(text_)])]
        state = _epoch_for(conn, a, new_epoch, version)
        epochs.append_turns(conn, a.user_id, state, new_turns, at=a.created_at)
        epochs.save_hashes(conn, a.user_id, state, ctx.section_hashes(data))
        total, cost = _record_calls(conn, a, calls)
        model_id = next((c.model for c in reversed(calls) if c.feature is None), None)
        row, message = _assistant_row(a, text_, "complete", total, cost, model_id, actions)
        row["safety"] = safety
        conn.execute(INSERT_MESSAGE, row)
        refunded = (
            billing.refund_unit(conn, a.user_id, a.channel.feature, a.period) if refund else False
        )
        body = {"user_message": a.user_message(), "assistant_message": message,
                "quota_refunded": refunded}  # fmt: skip
        conn.execute(
            KEY_DONE, {"u": a.user_id, "k": a.key, "status": 200, "body": epochs.dumps(body)}
        )
        conn.execute(LEASE_FREE, {"u": a.user_id})
    for event, payload in written.announce:
        emit(event, payload)
    emit("message.completed", {"assistant_message": message})
    return Result("complete", message, actions)


@dataclass(frozen=True)
class Written:
    text: str
    actions: list[dict[str, Any]]
    announce: list[tuple[str, dict[str, Any]]]


def _safety_reply(
    db: Database,
    a: Accepted,
    emit: Emit,
    content: safety_content.SafetyContent,
    category: str,
    new_turns: list[Turn],
    new_epoch: bool,
    version: str,
    data: ctx.SnapshotData,
    calls: list[_Call],
) -> Result:
    """§8.1: a confirmed pre-screen hit gets its template; the chat model isn't called."""

    def reply(conn: Connection) -> Written:
        action = safety_actions.apply(conn, content, a.user_id, category, detector="prescreen",
                                      now=a.created_at, message_at=a.created_at)  # fmt: skip
        event = action.event()
        return Written(action.text, [event],
                       [("action", event), ("delta", {"text": action.text})])  # fmt: skip

    return _finish(db, a, emit, new_turns, new_epoch, version, data, calls, reply=reply,
                   safety=category, refund=True)  # fmt: skip


def _guarded(
    db: Database,
    a: Accepted,
    emit: Emit,
    content: safety_content.SafetyContent,
    stop: GuardStop,
    new_turns: list[Turn],
    new_epoch: bool,
    version: str,
    data: ctx.SnapshotData,
    calls: list[_Call],
    shown: str,
    actions: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> Result:
    """§8.4: the withheld sentence is dropped, the generation is already stopped, and the safe
    ending follows what the user has seen."""
    ending = safety_actions.safe_ending(content)
    if shown and not shown[-1].isspace():
        ending = " " + ending
    emit("delta", {"text": ending})
    event = {"type": "safety", "category": "other", "detector": "output_guard",
             "rule": stop.rule}  # fmt: skip

    def reply(conn: Connection) -> Written:
        safety_actions.record_event(conn, a.user_id, category="other", action="resources_shown",
                                    detector="output_guard", now=a.created_at,
                                    message_at=a.created_at)  # fmt: skip
        return Written((shown + ending).strip(), [*actions, event], [("action", event)])

    return _finish(db, a, emit, new_turns, new_epoch, version, data, calls, reply=reply,
                   safety="other", refund=False)  # fmt: skip


def _fail(
    db: Database,
    a: Accepted,
    emit: Emit,
    calls: list[_Call],
    *,
    partial: str,
    streamed: bool = False,
    code: str = "COACH_UNAVAILABLE",
) -> Result:
    """§15: refund, keep the message for a retry, free the lease; a partial reply is `failed`."""
    message = None
    with db.transaction(a.user_id) as conn:
        total, cost = _record_calls(conn, a, calls)
        if streamed and partial.strip():
            row, message = _assistant_row(a, partial, "failed", total, cost, None, [])
            conn.execute(INSERT_MESSAGE, row)
        refunded = billing.refund_unit(conn, a.user_id, a.channel.feature, a.period)
        body = {"user_message": a.user_message(), "retryable": True}
        conn.execute(
            KEY_DONE, {"u": a.user_id, "k": a.key, "status": 503, "body": epochs.dumps(body)}
        )
        conn.execute(LEASE_FREE, {"u": a.user_id})
    error = {
        "code": code,
        "message": (
            "Your coach got cut off. Tap to retry."
            if message is not None
            else "Your coach is temporarily unavailable. Tap to retry."
        ),
        "quota_refunded": refunded,
    }
    emit("error", error)
    return Result("failed" if message else "unavailable", message, error=error)
