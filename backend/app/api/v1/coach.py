"""
app/api/v1/coach.py
===================

The coach chat (prd/02 §5.9, prd/05 §3):

- **`POST /v1/coach/messages`** `{content}` with an `Idempotency-Key`. `Accept:
  text/event-stream` streams the reply (`message.accepted`, `status`, `delta`, `action`,
  `message.completed`, `error`, and a `: ping` comment every 15 s); `application/json` waits
  and returns the whole reply (tests and simple clients). Refusals before the stream
  (`COACH_BUSY`, `QUOTA_EXHAUSTED`, `COACHING_PAUSED`, `CONSENT_REQUIRED`) are JSON errors. A
  resend with the same key after the reply finished returns the saved reply as JSON; after a
  failure it retries the same message.
- **`GET /v1/coach/messages?before=&after=&limit=30`**: the history, oldest first.
- **`DELETE /v1/coach/messages`** `{confirm: true}`: clears the chat, keeps memory, injuries
  and exclusions, and lists what it kept.
- **`GET /v1/coach/memory`**, **`DELETE /v1/coach/memory/{id}`** (C9).
- **`POST /v1/coach/messages/{id}/feedback`** `{kind, reason?, note?}`.

The reply is generated in its own thread, which keeps going if the phone disconnects; the app
then fetches it with `?after=<user_message.created_at>`.
"""

from __future__ import annotations

import json
import queue
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from app.api.v1.deps import (
    CurrentUser,
    current_user,
    database,
    forget_cached_status,
    user_conn,
)
from app.coach import actions, onboarding, proposals, service, store
from app.coach.model import CoachModel
from app.coach.safety import actions as safety_actions
from app.coach.safety import content as safety_content
from app.coach.safety.classifier import SafetyClassifier
from app.coach.safety.prescreen import screen
from app.coach.service import Accepted, Replay
from app.coach.tools.base import Toolbox
from app.config import settings
from app.core.problems import ERROR_RESPONSES, ApiError
from app.db.session import Database
from app.identity import deletion

router = APIRouter(prefix="/v1", tags=["coach"], responses=ERROR_RESPONSES)
PING_SECONDS = 15.0


class CoachMessageIn(BaseModel):
    content: str = Field(max_length=20_000)  # MESSAGE_TOO_LONG past 4,000 (prd/02 §3.2)


class CoachMessageRef(BaseModel):
    id: str
    created_at: str


class CoachMessageOut(BaseModel):
    id: str
    created_at: str
    role: Literal["user", "assistant", "event"]
    content: str
    status: Literal["complete", "failed"]
    actions: list[dict[str, Any]]


class CoachUsageOut(BaseModel):
    used: int
    limit: int
    bonus: int


class CoachReplyOut(BaseModel):
    user_message: CoachMessageRef
    assistant_message: CoachMessageOut
    usage: CoachUsageOut | None = None
    actions: list[dict[str, Any]] = []
    quota_refunded: bool = False


class CoachHistoryOut(BaseModel):
    messages: list[CoachMessageOut]
    next_before: str | None
    next_after: str | None


class CoachClearIn(BaseModel):
    confirm: bool = False


class CoachKeptOut(BaseModel):
    memory_facts: int
    injuries: int
    food_exclusions: int


class CoachClearOut(BaseModel):
    deleted_messages: int
    kept: CoachKeptOut


class CoachFactOut(BaseModel):
    id: str
    kind: str
    content: str
    created_at: str


class CoachMemoryOut(BaseModel):
    facts: list[CoachFactOut]


class CoachFeedbackIn(BaseModel):
    kind: Literal["helpful", "not_helpful", "report"]
    reason: Literal["harmful", "incorrect", "inappropriate", "other"] | None = None
    note: str | None = Field(default=None, max_length=500)


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post(
    "/coach/messages",
    response_model=CoachReplyOut,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
def send_message(
    body: CoachMessageIn,
    request: Request,
    user: CurrentUser = Depends(current_user),
    db: Database = Depends(database),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    accept: Annotated[str | None, Header()] = None,
) -> Any:
    toolbox: Toolbox = request.app.state.coach_tools
    return run_message(body, request, user, db, idempotency_key, accept, service.COACH, toolbox)


def run_message(
    body: CoachMessageIn,
    request: Request,
    user: CurrentUser,
    db: Database,
    idempotency_key: str | None,
    accept: str | None,
    channel: service.Channel,
    toolbox: Toolbox,
) -> Any:
    """One message on a channel: the coach's chat, or onboarding (which streams the same way
    and adds `profile_draft` events)."""
    try:
        key = uuid.UUID(idempotency_key or "")
    except ValueError:
        raise ApiError("IDEMPOTENCY_KEY_REQUIRED") from None
    model: CoachModel | None = request.app.state.coach_model
    classifier: SafetyClassifier | None = request.app.state.safety_classifier
    # No API key: the coach can't answer and nothing is spent, except that a safety concern is
    # still answered with its template (prd/05 §8.1 needs no model), so it's let through.
    if model is None and screen(body.content, safety_content.load(settings.app_env)).first is None:
        with db.transaction(user.id) as conn:  # a pause is reported first: it needs the user
            service.raise_if_paused(conn, user.id)
            if channel.is_onboarding:  # so is a finished onboarding: there's nothing to retry
                onboarding.check_can_send(conn, user.id)
        raise ApiError("COACH_UNAVAILABLE", details={"quota_refunded": False})

    prepared = service.prepare(
        db, user.id, user.tier, key, body.content, datetime.now(UTC), channel=channel
    )
    if isinstance(prepared, Replay):
        return JSONResponse(prepared.body, headers={"Idempotent-Replay": "true"})
    accepted: Accepted = prepared

    if accept and "text/event-stream" in accept:
        return _stream(db, model, toolbox, accepted, classifier)

    result = service.generate(db, model, toolbox, accepted, lambda _e, _d: None,
                              classifier=classifier)  # fmt: skip
    if result.error is not None:
        raise ApiError(
            result.error["code"],
            details={
                "quota_refunded": result.error["quota_refunded"],
                "user_message": accepted.user_message(),
                "partial": result.assistant_message,
            },
        )
    assert result.assistant_message is not None
    return CoachReplyOut(
        user_message=CoachMessageRef(**accepted.user_message()),
        assistant_message=CoachMessageOut(**result.assistant_message),
        usage=CoachUsageOut(**accepted.usage.json()),
        actions=result.actions,
    )


def _stream(
    db: Database,
    model: CoachModel | None,
    toolbox: Toolbox,
    accepted: Accepted,
    classifier: SafetyClassifier | None,
) -> StreamingResponse:
    events: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue()

    def emit(event: str, data: dict[str, Any]) -> None:
        events.put((event, data))

    emit(
        "message.accepted",
        {"user_message": accepted.user_message(), "usage": accepted.usage.json()},
    )

    def work() -> None:
        try:
            service.generate(db, model, toolbox, accepted, emit, classifier=classifier)
        finally:
            events.put(None)

    # Not tied to the request: if the phone goes away the reply is still finished and saved.
    threading.Thread(target=work, name="coach-reply", daemon=False).start()

    def body() -> Iterator[str]:
        while True:
            try:
                item = events.get(timeout=PING_SECONDS)
            except queue.Empty:
                yield ": ping\n\n"
                continue
            if item is None:
                return
            yield _sse(*item)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/coach/messages", response_model=CoachHistoryOut)
def history(
    before: datetime | None = None,
    after: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=store.PAGE_MAX)] = 30,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> CoachHistoryOut:
    if before is not None and after is not None:
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "before", "issue": "use before or after, not both"}]},
        )
    out = store.page(conn, user.id, before=before, after=after, limit=limit, now=datetime.now(UTC))
    return CoachHistoryOut(**out)


@router.delete("/coach/messages", response_model=CoachClearOut)
def clear_history(
    body: CoachClearIn,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> CoachClearOut:
    if not body.confirm:
        raise ApiError("CONFIRMATION_REQUIRED", details={"confirm_field": "confirm"})
    return CoachClearOut(**store.clear(conn, user.id))


@router.get("/coach/memory", response_model=CoachMemoryOut)
def list_memory(
    user: CurrentUser = Depends(current_user), conn: Connection = Depends(user_conn)
) -> CoachMemoryOut:
    return CoachMemoryOut(facts=[CoachFactOut(**f) for f in store.memory(conn, user.id)])


@router.delete("/coach/memory/{memory_id}", status_code=204)
def delete_memory(
    memory_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    store.forget(conn, user.id, memory_id)
    return Response(status_code=204)


@router.post("/coach/messages/{message_id}/feedback", status_code=204)
def message_feedback(
    message_id: uuid.UUID,
    body: CoachFeedbackIn,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    store.feedback(conn, user.id, message_id, body.kind, body.reason, body.note)
    return Response(status_code=204)


# ---- proposals and undo (M6 S3) ----


class CoachProposalOut(BaseModel):
    id: str
    kind: Literal["swap_exercise", "adjust_sets", "move_session", "deload_week", "target_change"]
    summary: str
    reason: str | None
    status: Literal["pending", "accepted", "declined", "expired", "undone"]
    plan_id: str | None
    created_at: str | None
    expires_at: str | None
    decided_at: str | None
    undo_until: str | None


class CoachProposalsOut(BaseModel):
    proposals: list[CoachProposalOut]


class CoachUndoIn(BaseModel):
    type: actions.Kind
    id: uuid.UUID


@router.get("/coach/proposals", response_model=CoachProposalsOut)
def list_proposals(
    status: Literal["pending", "accepted", "declined", "expired", "undone"] | None = None,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> CoachProposalsOut:
    rows = proposals.list_(conn, user.id, status)
    return CoachProposalsOut(proposals=[CoachProposalOut(**p) for p in rows])


@router.post("/coach/proposals/{proposal_id}/accept", response_model=CoachProposalOut)
def accept_proposal(
    proposal_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> CoachProposalOut:
    """Re-check the change against the plan as it is now, and apply it in place (C3)."""
    return CoachProposalOut(
        **proposals.accept(conn, user.id, user.tier, proposal_id, datetime.now(UTC))
    )


@router.post("/coach/proposals/{proposal_id}/decline", response_model=CoachProposalOut)
def decline_proposal(
    proposal_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> CoachProposalOut:
    return CoachProposalOut(**proposals.decline(conn, user.id, proposal_id, datetime.now(UTC)))


@router.post("/coach/proposals/{proposal_id}/undo", response_model=CoachProposalOut)
def undo_proposal(
    proposal_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> CoachProposalOut:
    """Within 7 days of accepting; `409 UNDO_NOT_AVAILABLE` otherwise."""
    return CoachProposalOut(**proposals.undo(conn, user.id, proposal_id, datetime.now(UTC)))


@router.post("/coach/undo", status_code=204)
def undo_action(
    body: CoachUndoIn,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    """The Undo on a chip, within 5 minutes of the coach's write."""
    actions.undo(conn, user.id, body.type, body.id, datetime.now(UTC))
    return Response(status_code=204)


# ---- the minor flow (prd/05 §8.1 template E, prd/00 D3) ----


class AgeConfirmationIn(BaseModel):
    birth_date: date


class AgeConfirmationOut(BaseModel):
    status: Literal["confirmed", "under_18"]
    coaching_paused: bool


@router.post("/coach/age-confirmation", response_model=AgeConfirmationOut)
def confirm_age(
    body: AgeConfirmationIn,
    user: CurrentUser = Depends(current_user),
    db: Database = Depends(database),
) -> Any:
    """After template E: an adult birth date lifts the coaching pause; under 18, the account is
    closed (D3) and every later request gets `410`."""
    now = datetime.now(UTC)
    with db.transaction(user.id) as conn:
        tz = conn.execute(TIMEZONE, {"u": user.id}).scalar_one()
        today = now.astimezone(ZoneInfo(tz)).date()
        if safety_actions.confirm_age(conn, user.id, body.birth_date, now, today):
            return AgeConfirmationOut(status="confirmed", coaching_paused=False)
        deletion.request_deletion(conn, user.id)
    forget_cached_status(user.id)  # every later request gets 410 at once
    return JSONResponse({"status": "under_18", "coaching_paused": True}, status_code=202)


TIMEZONE = text("SELECT timezone FROM identity.app_user WHERE id = :u")
