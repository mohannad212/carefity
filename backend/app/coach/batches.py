"""
app/coach/batches.py
====================

WHY THIS FILE EXISTS
--------------------
The weekly review, the 4-week block review and the check-in text are written off the request
path through the Message Batches API (prd/05 §10, C15: half price, nothing waits on it). All
three need the same plumbing: name each item so its result finds its user, submit once,
wait for the batch to end, and hand every result to the code that writes it. That plumbing
lives here; what each kind asks and writes lives in `coach/reviews.py`.

HOW IT WORKS
------------
- **`custom_id` = `<kind>_<user_id>_<period>`** (prd/05 §10 writes `kind:user:period`; the
  API only accepts `[a-zA-Z0-9_-]{1,64}`, so the separator is `_`). A result is matched by
  this id, never by its position, because results come back in any order.
- **Submitting** (`submit`): the ids already in a `coach.collect_batch` job are left out, so a
  re-run of a cron submits nothing twice. The API call is made outside any transaction
  (prd/01 §15.3); then one job is queued with the batch id, the kind, the ids and a deadline.
- **Collecting** (`collect`, the job's handler): while the batch is still running the job
  queues itself again in 5 minutes. Once it has ended, each result goes to its kind's
  `apply` in its own transaction, so one bad item can't undo the others. An id that's
  unknown, malformed or of another kind is ignored and counted. An id with no result at all
  (or a batch still unfinished after its 24 hours) is handed over as `expired`.
- **Writing is the kind's job, and it must be idempotent:** at-least-once delivery means the
  same result can arrive twice (a retried job, a batch resubmitted after a crash).
- **The client** is behind `BatchClient`, so the tests run on a scripted fake that returns
  results out of order, with errors and expiries (decision 2: no key in CI).

DISCUSSION / DEFENSE QUESTIONS
------------------------------
Q: "Why not a table for batches?"
A: The job queue already records exactly what's needed (what was sent, under which batch,
   until when) and already retries. A table would duplicate it and need its own clean-up.

Q: "What if the API call succeeds and the database then fails to queue the job?"
A: The next run submits those items again. Every write is idempotent, so the user gets one
   review; the cost is paid twice for those items, and the usage rows say so.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, Protocol

from sqlalchemy import Connection, text

from app.coach import llm
from app.coach.llm import Usage
from app.core.uuid7 import new_id

JOB_KIND = "coach.collect_batch"
Kind = Literal["weekly", "block", "checkin"]
KINDS: tuple[Kind, ...] = ("weekly", "block", "checkin")
ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
POLL_EVERY = timedelta(minutes=5)
BATCH_LIMIT = timedelta(hours=24)  # the API expires what isn't done by then

ResultStatus = Literal["succeeded", "errored", "canceled", "expired"]


# ---- ids ----


@dataclass(frozen=True)
class ItemId:
    kind: Kind
    user_id: uuid.UUID
    period: date

    def __str__(self) -> str:
        return custom_id(self.kind, self.user_id, self.period)


def custom_id(kind: Kind, user_id: uuid.UUID, period: date) -> str:
    cid = f"{kind}_{user_id}_{period.isoformat()}"
    assert ID_PATTERN.match(cid), cid
    return cid


def parse_custom_id(cid: str) -> ItemId | None:
    parts = cid.split("_")
    if len(parts) != 3 or parts[0] not in KINDS:
        return None
    try:
        return ItemId(parts[0], uuid.UUID(parts[1]), date.fromisoformat(parts[2]))
    except ValueError:
        return None


# ---- the client ----


@dataclass(frozen=True)
class Request:
    custom_id: str
    params: dict[str, Any]  # `llm.request_params` output, betas included


@dataclass
class Result:
    custom_id: str
    status: ResultStatus
    content: list[Any] = field(default_factory=list)
    stop_reason: str | None = None
    usage: Usage = field(default_factory=Usage)
    model: str = ""

    def text(self) -> str:
        parts = []
        for block in self.content:
            b = block if isinstance(block, dict) else block.model_dump(mode="json")
            if b.get("type") == "text":
                parts.append(b.get("text", ""))
        return "".join(parts)

    def json(self) -> dict[str, Any] | None:
        """The structured answer, or None when there isn't a usable one."""
        if self.status != "succeeded" or self.stop_reason == "refusal":
            return None
        try:
            data = json.loads(self.text())
        except ValueError:
            return None
        return data if isinstance(data, dict) else None


class BatchClient(Protocol):
    def submit(self, requests: Sequence[Request]) -> str: ...

    def ended(self, batch_id: str) -> bool: ...

    def results(self, batch_id: str) -> Iterable[Result]: ...


def batch_body(requests: Sequence[Request]) -> dict[str, Any]:
    """The `batches.create` arguments: betas are a header, so they're lifted to the batch."""
    betas: list[str] = []
    items = []
    for r in requests:
        params = dict(r.params)
        for b in params.pop("betas", []):
            if b not in betas:
                betas.append(b)
        items.append({"custom_id": r.custom_id, "params": params})
    body: dict[str, Any] = {"requests": items}
    if betas:
        body["betas"] = betas
    return body


@dataclass
class ClaudeBatchClient:
    client: Any = None

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = llm.client()

    def submit(self, requests: Sequence[Request]) -> str:
        batch = self.client.beta.messages.batches.create(**batch_body(requests))
        return str(batch.id)

    def ended(self, batch_id: str) -> bool:
        batch = self.client.beta.messages.batches.retrieve(batch_id)
        return bool(batch.processing_status == "ended")

    def results(self, batch_id: str) -> Iterable[Result]:
        for entry in self.client.beta.messages.batches.results(batch_id):
            r = entry.result
            if r.type != "succeeded":
                yield Result(entry.custom_id, r.type)
                continue
            m = r.message
            yield Result(
                entry.custom_id,
                "succeeded",
                list(m.content),
                m.stop_reason,
                Usage.of(m.usage),
                getattr(m, "model", "") or "",
            )


# ---- submitting ----

SUBMITTED = text("""
    SELECT jsonb_array_elements_text(payload->'custom_ids') AS cid FROM ops.job
     WHERE kind = :kind AND payload->'custom_ids' ?| CAST(:ids AS text[])
    """)
QUEUE_COLLECT = text("""
    INSERT INTO ops.job (id, kind, payload, status, run_at, max_attempts)
    VALUES (:id, :kind, CAST(:payload AS jsonb), 'queued', :run_at, 5)
    """)


def already_submitted(conn: Connection, ids: Sequence[str]) -> set[str]:
    if not ids:
        return set()
    # The period is part of every id, so an old job can't match a new item by accident.
    rows = conn.execute(SUBMITTED, {"kind": JOB_KIND, "ids": list(ids)})
    return {r.cid for r in rows} & set(ids)


def queue_collect(conn: Connection, payload: dict[str, Any], run_at: datetime) -> None:
    conn.execute(
        QUEUE_COLLECT,
        {"id": new_id(), "kind": JOB_KIND, "payload": json.dumps(payload), "run_at": run_at},
    )


def submit(
    db: Any, client: BatchClient, kind: Kind, requests: Sequence[Request], now: datetime
) -> dict[str, Any]:
    """Submit the items not submitted yet, and queue the job that collects them."""
    with db.transaction() as conn:
        done = already_submitted(conn, [r.custom_id for r in requests])
    fresh = [r for r in requests if r.custom_id not in done]
    if not fresh:
        return {"kind": kind, "submitted": 0, "already": len(done), "batch_id": None}
    batch_id = client.submit(fresh)  # outside any transaction
    payload = {
        "batch_id": batch_id,
        "kind": kind,
        "custom_ids": [r.custom_id for r in fresh],
        "deadline": (now + BATCH_LIMIT + POLL_EVERY).isoformat(),
    }
    with db.transaction() as conn:
        queue_collect(conn, payload, now + POLL_EVERY)
    return {"kind": kind, "submitted": len(fresh), "already": len(done), "batch_id": batch_id}


# ---- collecting ----

Apply = Callable[[Connection, ItemId, Result, datetime], str]


def collect(
    db: Any,
    client: BatchClient,
    payload: dict[str, Any],
    appliers: dict[str, Apply],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Write every result of one batch through its kind's `apply`; returns the counts."""
    now = now or datetime.now(UTC)
    kind = payload["kind"]
    batch_id = payload["batch_id"]
    expected = set(payload["custom_ids"])
    deadline = datetime.fromisoformat(payload["deadline"])
    if not client.ended(batch_id):
        if now < deadline:
            with db.transaction() as conn:
                queue_collect(conn, payload, now + POLL_EVERY)
            return {"batch_id": batch_id, "status": "waiting"}
        results: list[Result] = []  # past its 24 hours: everything left counts as expired
    else:
        results = list(client.results(batch_id))

    apply = appliers[kind]
    counts: dict[str, int] = {"ignored": 0}
    seen: set[str] = set()
    for result in results:
        item = parse_custom_id(result.custom_id)
        if item is None or item.kind != kind or result.custom_id not in expected:
            counts["ignored"] += 1
            continue
        if result.custom_id in seen:  # the same id twice in one batch: write it once
            counts["ignored"] += 1
            continue
        seen.add(result.custom_id)
        with db.transaction() as conn:
            outcome = apply(conn, item, result, now)
        counts[outcome] = counts.get(outcome, 0) + 1
    for cid in sorted(expected - seen):
        item = parse_custom_id(cid)
        if item is None:
            continue
        with db.transaction() as conn:
            outcome = apply(conn, item, Result(cid, "expired"), now)
        counts[outcome] = counts.get(outcome, 0) + 1
    return {"batch_id": batch_id, "status": "collected", **counts}
