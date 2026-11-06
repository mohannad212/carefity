"""
app/coach/summary.py
====================

WHY THIS FILE EXISTS
--------------------
The coach's transcript is append-only (prd/05 §4.2), so a long conversation is shortened the
only allowed way: the next message opens a new **epoch** whose snapshot carries a summary of
the last one (§4.5). This file writes that summary. A job (`coach.summarise_epoch`) runs on
Haiku once an epoch passes 11,000 per-user tokens, so the summary is usually ready before the
14,000-token rollover needs it. It also proposes up to 5 new memory facts (§7).

HOW IT WORKS
------------
- **The input** is the epoch's visible chat (`coach.message` since the epoch started), the
  previous summary and the facts already remembered, all marked as data. The newest messages
  are kept when the chat is longer than the input budget.
- **The call** uses the summary route with structured output `{summary, new_memory_facts[],
  open_threads[]}` and thinking off: it's one bounded extraction, not a conversation, and
  nothing is replayed, so no thinking block needs binding.
- **Checks in code, not only in the prompt:** the summary is cut to 600 tokens, at most 5 facts
  are kept, and a fact the model marks `sensitive` is dropped unless the person asked for it to
  be remembered (§7). Facts are saved through `memory.save_fact` (the cap, near-duplicates).
- **Failures:** an unusable answer (an error, a timeout, a refusal, invalid JSON) is retried
  once; then a **rules-built summary** (the person's recent messages, abridged) is written
  instead, so a rollover never waits on the model. The same rules summary is what the chat
  uses when it must roll over before the job has finished (a new prompt version, a prefix
  mismatch, or a job that didn't finish in time).
- **Idempotent** (at-least-once delivery): the job does nothing if the epoch moved on or its
  summary is already written, and it checks again under the row lock before writing.
- Every call is metered in `ops.ai_usage_event` as `coach_summary`.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.coach import epochs, llm, memory
from app.coach.context import DATA_NOTE, estimate_tokens
from app.coach.llm import Outcome, Usage
from app.config import settings
from app.core.uuid7 import new_id
from app.db.queries.jobs import ClaimedJob

JOB_KIND = "coach.summarise_epoch"
PROMPT = (Path(__file__).parent / "prompts" / "summary_v1.md").read_text(encoding="utf-8")
SUMMARY_MAX_TOKENS = 600
MAX_NEW_FACTS = 5
MAX_THREADS = 5
INPUT_CHAR_BUDGET = 60_000
TIMEOUT_S = 20.0
RULES_MODEL = "rules"
RULES_MESSAGES = 8
END_OF_TIME = datetime.max.replace(tzinfo=UTC)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "new_memory_facts", "open_threads"],
    "properties": {
        "summary": {"type": "string"},
        "new_memory_facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "content", "sensitive", "user_asked"],
                "properties": {
                    "kind": {"type": "string", "enum": list(memory.KINDS)},
                    "content": {"type": "string"},
                    "sensitive": {"type": "boolean"},
                    "user_asked": {"type": "boolean"},
                },
            },
        },
        "open_threads": {"type": "array", "items": {"type": "string"}},
    },
}


@dataclass(frozen=True)
class Fact:
    kind: str
    content: str
    sensitive: bool
    user_asked: bool


@dataclass(frozen=True)
class Answer:
    summary: str
    facts: tuple[Fact, ...]
    threads: tuple[str, ...]


@dataclass(frozen=True)
class Call:
    """One summary call: the parsed answer (None when unusable) and what it cost."""

    answer: Answer | None
    usage: Usage
    model: str
    latency_ms: int
    outcome: Outcome


class SummaryModel(Protocol):
    def summarise(self, params: dict[str, Any]) -> Call: ...


@dataclass(frozen=True)
class Line:
    created_at: datetime
    role: str
    content: str


# ---- the request and its answer ----


def render_input(lines: Sequence[Line], previous: str, facts: Sequence[str]) -> str:
    """The user turn: the conversation (newest kept), the previous summary, known facts."""
    kept: list[str] = []
    used = 0
    for line in reversed(lines):
        entry = f"<{line.role}>{escape(line.content)}</{line.role}>"
        if used + len(entry) > INPUT_CHAR_BUDGET and kept:
            break
        kept.append(entry)
        used += len(entry)
    kept.reverse()
    known = "\n".join(f"- {escape(f)}" for f in facts)
    return (
        f"<conversation note={json.dumps(DATA_NOTE)}>\n" + "\n".join(kept) + "\n</conversation>\n"
        f"<previous_summary>{escape(previous)}</previous_summary>\n"
        f"<known_facts>\n{known}\n</known_facts>"
    )


def request(user_text: str) -> dict[str, Any]:
    """The summary route's parameters: structured output, thinking off, no binding beta."""
    params = llm.request_params(
        llm.route("summary"),
        system=llm.static_system(PROMPT),
        messages=[{"role": "user", "content": user_text}],
    )
    params["output_config"] = {**params["output_config"],
                               "format": {"type": "json_schema", "schema": SCHEMA}}  # fmt: skip
    params["thinking"] = {"type": "disabled"}
    betas = [b for b in params.pop("betas", []) if b != llm.THINKING_BINDING_BETA]
    if betas:
        params["betas"] = betas
    return params


def cut(value: str, max_tokens: int = SUMMARY_MAX_TOKENS) -> str:
    """At most `max_tokens` (by the snapshot's high estimate), ending at a sentence if it can."""
    value = value.strip()
    if estimate_tokens(value) <= max_tokens:
        return value
    head = value[: max_tokens * 3]
    stop = max(head.rfind(". "), head.rfind(".\n"), head.rfind("! "), head.rfind("? "))
    return (head[: stop + 1] if stop > len(head) // 2 else head.rstrip() + "…").strip()


def parse(content: Sequence[Any]) -> Answer | None:
    """The structured answer from the response's text block, or None if it isn't usable."""
    raw = next(
        (_get(b, "text") for b in content if _get(b, "type") == "text" and _get(b, "text")), None
    )
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    summary, facts, threads = (
        data.get("summary"), data.get("new_memory_facts"), data.get("open_threads")
    )  # fmt: skip
    if not isinstance(summary, str) or not summary.strip():
        return None
    if not isinstance(facts, list) or not isinstance(threads, list):
        return None
    parsed: list[Fact] = []
    for f in facts:
        if not isinstance(f, dict):
            continue
        kind, body = f.get("kind"), f.get("content")
        if kind not in memory.KINDS or not isinstance(body, str) or not body.strip():
            continue
        parsed.append(Fact(kind, body, f.get("sensitive") is True, f.get("user_asked") is True))
    return Answer(
        cut(summary),
        tuple(parsed),
        tuple(t.strip() for t in threads if isinstance(t, str) and t.strip())[:MAX_THREADS],
    )


def _get(block: Any, key: str) -> Any:
    return block.get(key) if isinstance(block, dict) else getattr(block, key, None)


def keep_facts(facts: Sequence[Fact]) -> list[Fact]:
    """§7: no sensitive category unless the person asked; at most 5 per epoch."""
    return [f for f in facts if not f.sensitive or f.user_asked][:MAX_NEW_FACTS]


def render_summary(answer: Answer) -> str:
    if not answer.threads:
        return answer.summary
    threads = "\n".join(f"- {t}" for t in answer.threads)
    return f"{answer.summary}\n\nOpen threads:\n{threads}"


def rules_summary(lines: Sequence[Line], previous: str) -> str:
    """The fallback: no model, just the person's recent messages, abridged (§4.5)."""
    said = [line for line in lines if line.role == "user"][-RULES_MESSAGES:]
    parts: list[str] = []
    if said:
        first, last = said[0].created_at.date(), said[-1].created_at.date()
        span = first.isoformat() if first == last else f"{first.isoformat()} to {last.isoformat()}"
        bullets = "\n".join(f"- {_abridge(line.content)}" for line in said)
        parts.append(
            f"An automatic outline, not a summary. From {span} the person wrote:\n{bullets}"
        )
    if previous.strip():
        budget = SUMMARY_MAX_TOKENS - estimate_tokens("\n\n".join(parts)) - 10
        if budget > 50:
            parts.append("Before that: " + cut(previous, budget))
    return cut("\n\n".join(parts)) if parts else ""


def _abridge(value: str, limit: int = 140) -> str:
    value = " ".join(value.split())
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def summarise(
    model: SummaryModel | None, lines: Sequence[Line], previous: str, facts: Sequence[str]
) -> tuple[Answer | None, list[Call]]:
    """Two tries at a usable answer (§4.5: retry once); None means use the rules summary."""
    calls: list[Call] = []
    if model is None or not lines:
        return None, calls
    params = request(render_input(lines, previous, facts))
    for _ in (1, 2):
        call = model.summarise(params)
        calls.append(call)
        if call.answer is not None:
            return call.answer, calls
    return None, calls


@dataclass
class ClaudeSummaryModel:
    client: Any = None

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = llm.client()

    def summarise(self, params: dict[str, Any]) -> Call:
        import anthropic

        started = time.perf_counter()
        model = params["model"]
        try:
            response = self.client.with_options(timeout=TIMEOUT_S).beta.messages.create(**params)
        except anthropic.APITimeoutError:
            return Call(None, Usage(), model, llm.elapsed_ms(started), "timeout")
        except (anthropic.APIStatusError, anthropic.APIConnectionError):
            return Call(None, Usage(), model, llm.elapsed_ms(started), "error")
        usage = Usage.of(response.usage)
        served = getattr(response, "model", None) or model
        latency = llm.elapsed_ms(started)
        if response.stop_reason == "refusal":
            return Call(None, usage, served, latency, "refusal")
        answer = parse(list(response.content))
        return Call(answer, usage, served, latency, "ok" if answer else "error")


# ---- the database side ----

EPOCH_LINES = text("""
    SELECT created_at, role, content FROM coach.message
     WHERE user_id = :u AND created_at >= :since AND created_at < :before
       AND role IN ('user', 'assistant') AND status = 'complete'
     ORDER BY created_at, id
    """)
FACT_TEXT = text("""
    SELECT content FROM coach.memory_fact
     WHERE user_id = :u AND superseded_at IS NULL ORDER BY created_at
    """)
LOCK_STATE = text("SELECT 1 FROM coach.context_state WHERE user_id = :u FOR UPDATE")
QUEUE = text("""
    INSERT INTO ops.job (id, kind, payload, user_id, dedupe_key, max_attempts)
    VALUES (:id, :kind, CAST(:payload AS jsonb), :u, :dedupe, 3)
    ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running')
    DO NOTHING
    """)
STATUSES = text("SELECT status FROM ops.job WHERE dedupe_key = :dedupe")


def dedupe_key(user_id: uuid.UUID, epoch_no: int) -> str:
    return f"coach_summary:{user_id}:{epoch_no}"


def queue(conn: Connection, user_id: uuid.UUID, epoch_no: int, tier: str) -> bool:
    """Queue the epoch's summary job once; True while it's pending.

    An epoch gets one job. If it already ran (or died) without leaving a summary, this
    returns False and the chat stops waiting for it: the rollover uses the rules summary."""
    key = dedupe_key(user_id, epoch_no)
    statuses = set(conn.execute(STATUSES, {"dedupe": key}).scalars())
    if statuses:
        return bool(statuses & {"queued", "running"})
    payload = json.dumps({"epoch_no": epoch_no, "tier": tier})
    conn.execute(QUEUE, {"id": new_id(), "kind": JOB_KIND, "payload": payload, "u": user_id,
                         "dedupe": key})  # fmt: skip
    return True


def epoch_lines(
    conn: Connection,
    user_id: uuid.UUID,
    state: epochs.EpochState,
    before: datetime = END_OF_TIME,
) -> list[Line]:
    if state.started_at is None:
        return []
    params = {"u": user_id, "since": state.started_at, "before": before}
    rows = conn.execute(EPOCH_LINES, params)
    return [Line(r.created_at, r.role, r.content) for r in rows]


def write_rules_summary(
    conn: Connection, user_id: uuid.UUID, state: epochs.EpochState, before: datetime
) -> str:
    """The chat's fallback when it must roll over before the job has written a summary.

    `before` is the new message's time: the epoch it opens starts then, so the summary must
    cover only what came before it, and must read as not covering the new epoch."""
    lines = epoch_lines(conn, user_id, state, before)
    value = rules_summary(lines, state.summary) or state.summary
    through = before - timedelta(microseconds=1)
    epochs.write_summary(conn, user_id, state, value, through=through, model=RULES_MODEL)
    return value


def run_job(
    db: Any, job: ClaimedJob, model: SummaryModel | None, now: datetime | None = None
) -> dict[str, Any]:
    """The worker's handler body; safe to run more than once for the same epoch."""
    now = now or datetime.now(ZoneInfo("UTC"))
    user_id = job.user_id
    assert user_id is not None
    epoch_no = int(job.payload["epoch_no"])
    tier = str(job.payload.get("tier", "free"))

    with db.transaction(user_id) as conn:
        state = epochs.load_state(conn, user_id)
        if state.epoch_no != epoch_no or state.summary_ready or state.started_at is None:
            return {"skipped": "done_or_moved_on"}
        lines = epoch_lines(conn, user_id, state)
        known = list(conn.execute(FACT_TEXT, {"u": user_id}).scalars())
        previous = state.summary
    if not lines:
        return {"skipped": "no_messages"}

    answer, calls = summarise(model, lines, previous, known)

    with db.transaction(user_id) as conn:
        for c in calls:
            llm.record_usage(conn, user_id=user_id, tier=tier, feature="coach_summary",
                             model=c.model, usage=c.usage, latency_ms=c.latency_ms,
                             outcome=c.outcome)  # fmt: skip
        conn.execute(LOCK_STATE, {"u": user_id})
        state = epochs.load_state(conn, user_id)
        if state.epoch_no != epoch_no or state.summary_ready:
            return {"skipped": "written_meanwhile"}
        through = lines[-1].created_at
        if answer is None:
            value, used = rules_summary(lines, previous), RULES_MODEL
            facts: list[Fact] = []
        else:
            value, used = render_summary(answer), calls[-1].model
            facts = keep_facts(answer.facts)
        epochs.write_summary(conn, user_id, state, value, through=through, model=used)
        saved = sum(
            memory.save_fact(conn, user_id, f.kind, f.content, now=now,
                             source_message_at=through).status == "saved"
            for f in facts
        )  # fmt: skip
    return {"model": used, "facts_saved": saved, "calls": len(calls)}


def handle(ctx: Any, job: ClaimedJob) -> None:
    """`ops.job` handler for `coach.summarise_epoch`. Without a key it writes the rules one."""
    model = ctx.clients.get("summary_model")
    if model is None and settings.anthropic_api_key:
        model = ClaudeSummaryModel()
    run_job(ctx.db, job, model)
