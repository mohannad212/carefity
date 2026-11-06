"""
app/api/v1/idempotency.py
=========================

WHY THIS FILE EXISTS
--------------------
A phone on a bad connection retries. Without protection a retried "send message" is sent
twice, and a retried "create" gets a confusing 409. Every mutating `/v1` request therefore
carries an `Idempotency-Key`, and a retry with the same key gets the **original** result
(prd/02 §7).

HOW IT WORKS
------------
For `POST`, `PUT`, `PATCH` and `DELETE` under `/v1`, except `/v1/auth/*` (the user may not be
signed in yet), `/v1/webhooks/*` (providers dedupe with their own event ids) and
`POST /v1/coach/messages`, which keeps its own key so a finished reply can be replayed as
JSON (prd/02 §5.9):

1. The key is required (`400 IDEMPOTENCY_KEY_REQUIRED`). The fingerprint is
   `sha256(method | path | canonical JSON body)`.
2. Insert `(user, key, fingerprint, 'in_progress')`. If the key exists:
   - a different fingerprint returns `422 IDEMPOTENCY_KEY_REUSED`;
   - still in progress returns `409 IDEMPOTENCY_IN_PROGRESS` with `Retry-After: 2`;
   - done replays the stored status and body.
3. Run the request. A 5xx deletes the key, so the retry starts over; anything else is stored
   as done, with its body when it's JSON and at most 64 KB (prd/02 Resolved questions). An
   SSE stream stores only its status.

A key still in progress after 5 minutes belonged to a request whose process died; the next
retry with the same request takes it over instead of waiting 48 hours. The database calls
run in the thread pool, so they never block the event loop.

The user comes from the access token. A request whose token doesn't verify passes through
untouched, and the handler answers it with 401.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import text
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.problems import ApiError, problem_json
from app.db.session import Database
from app.identity.tokens import verify_access_token

MUTATING = frozenset({b"POST", b"PUT", b"PATCH", b"DELETE"})
EXEMPT_PREFIXES = ("/v1/auth/", "/v1/webhooks/")
# The coach keeps its own key in tx1, so a resend of a finished reply returns the saved
# reply as JSON and a failed one can be retried with the same key (app/coach/service.py).
SELF_KEYED = frozenset({"/v1/coach/messages", "/v1/onboarding/messages"})
MAX_STORED_BODY = 64 * 1024
IN_PROGRESS_RETRY_AFTER = "2"
# A key left in progress this long belonged to a request whose process died; it's taken over.
ABANDONED_AFTER_SECONDS = 300

CLAIM = text("""
    INSERT INTO ops.idempotency_key (user_id, key, request_fingerprint, status)
    VALUES (:u, :k, :fp, 'in_progress')
    ON CONFLICT (user_id, key) DO NOTHING
    """)
EXISTING = text("""
    SELECT request_fingerprint, status, response_status, response_body,
           status = 'in_progress' AND created_at < now() - make_interval(secs => :abandoned)
             AS abandoned
      FROM ops.idempotency_key WHERE user_id = :u AND key = :k
    """)
TAKE_OVER = text("""
    UPDATE ops.idempotency_key SET created_at = now()
     WHERE user_id = :u AND key = :k AND status = 'in_progress'
    """)
COMPLETE = text("""
    UPDATE ops.idempotency_key SET status = 'done', response_status = :status,
           response_body = CAST(:body AS jsonb)
     WHERE user_id = :u AND key = :k
    """)
FORGET = text("DELETE FROM ops.idempotency_key WHERE user_id = :u AND key = :k")


def fingerprint(method: str, path: str, body: bytes) -> bytes:
    try:
        canonical = json.dumps(json.loads(body), sort_keys=True, separators=(",", ":")).encode()
    except ValueError:
        canonical = body  # not JSON (multipart): hash the bytes as they are
    return hashlib.sha256(method.encode() + b"|" + path.encode() + b"|" + canonical).digest()


async def _answer(send: Send, status: int, body: bytes, headers: list[tuple[bytes, bytes]]) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                *headers,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _problem(send: Send, code: str, headers: list[tuple[bytes, bytes]] | None = None) -> None:
    await _answer(send, ApiError(code).status, problem_json(code), headers or [])


class IdempotencyMiddleware:
    def __init__(self, app: ASGIApp, database: Database) -> None:
        self.app = app
        self.db = database

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope.get("path", "")
        if (
            scope["type"] != "http"
            or scope["method"].encode() not in MUTATING
            or not path.startswith("/v1/")
            or path.startswith(EXEMPT_PREFIXES)
            or (scope["method"] == "POST" and path in SELF_KEYED)
        ):
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        user_id = _user_from(headers.get(b"authorization", b"").decode("latin-1"))
        if user_id is None:
            await self.app(scope, receive, send)  # the handler answers 401
            return
        raw_key = headers.get(b"idempotency-key", b"").decode("latin-1")
        if not raw_key:
            await _problem(send, "IDEMPOTENCY_KEY_REQUIRED")
            return
        try:
            key = uuid.UUID(raw_key)
        except ValueError:
            await _problem(send, "IDEMPOTENCY_KEY_REQUIRED")
            return

        body = await _read_body(receive)
        fp = fingerprint(scope["method"], path, body)
        existing = await run_in_threadpool(self._claim, user_id, key, fp)
        if existing is not None:
            if bytes(existing.request_fingerprint) != fp:
                await _problem(send, "IDEMPOTENCY_KEY_REUSED")
            elif existing.status == "in_progress":
                await _problem(
                    send,
                    "IDEMPOTENCY_IN_PROGRESS",
                    [(b"retry-after", IN_PROGRESS_RETRY_AFTER.encode())],
                )
            else:
                stored = existing.response_body
                payload = b"" if stored is None else json.dumps(stored).encode()
                await _answer(
                    send, existing.response_status, payload, [(b"idempotent-replay", b"true")]
                )
            return

        captured: dict[str, Any] = {"status": 500, "chunks": [], "json": False, "stream": False}

        async def replay_receive() -> Message:
            return {"type": "http.request", "body": body, "more_body": False}

        async def capturing_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                captured["status"] = message["status"]
                content_type = dict(message.get("headers", [])).get(b"content-type", b"")
                captured["json"] = content_type.startswith(b"application/json")
                captured["stream"] = content_type.startswith(b"text/event-stream")
            elif message["type"] == "http.response.body" and not captured["stream"]:
                captured["chunks"].append(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, replay_receive, capturing_send)
        finally:
            await run_in_threadpool(self._finish, user_id, key, captured)

    def _claim(self, user_id: uuid.UUID, key: uuid.UUID, fp: bytes) -> Any:
        """None when this request owns the key now; otherwise the existing row."""
        params: dict[str, Any] = {"u": user_id, "k": key}
        with self.db.transaction(user_id) as conn:
            if conn.execute(CLAIM, {**params, "fp": fp}).rowcount == 1:
                return None
            existing = conn.execute(
                EXISTING, {**params, "abandoned": ABANDONED_AFTER_SECONDS}
            ).one()
            if existing.abandoned and bytes(existing.request_fingerprint) == fp:
                conn.execute(TAKE_OVER, params)
                return None
            return existing

    def _finish(self, user_id: uuid.UUID, key: uuid.UUID, captured: dict[str, Any]) -> None:
        params: dict[str, Any] = {"u": user_id, "k": key}
        with self.db.transaction(user_id) as conn:
            if captured["status"] >= 500:
                conn.execute(FORGET, params)
                return
            raw = b"".join(captured["chunks"])
            stored = (
                raw.decode() if captured["json"] and raw and len(raw) <= MAX_STORED_BODY else None
            )
            conn.execute(COMPLETE, {**params, "status": captured["status"], "body": stored})


def _user_from(authorization: str) -> uuid.UUID | None:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    try:
        return verify_access_token(token.strip()).user_id
    except ApiError:
        return None


async def _read_body(receive: Receive) -> bytes:
    chunks = []
    while True:
        message = await receive()
        chunks.append(message.get("body", b""))
        if not message.get("more_body"):
            return b"".join(chunks)
