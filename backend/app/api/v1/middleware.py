"""
app/api/v1/middleware.py
========================

WHY THIS FILE EXISTS
--------------------
Two checks apply to every request before any handler runs (prd/02 §2.3, §4.8, §9.2, §12.2):

- **Security headers:** `X-Content-Type-Options: nosniff` and HSTS on everything, and
  `Cache-Control: no-store` on `/v1` responses, which carry user data. A catalogue response
  that sets its own `Cache-Control` (`/v1/meta/config`) keeps it.
- **Minimum app version:** a request whose `X-App-Version` is below the platform's
  `min_supported_version` gets `426 UPGRADE_REQUIRED` with the store link, so a broken old
  build can be cut off without breaking new ones. `/v1/meta/config`, `/health`, `/ready` and
  the webhooks are exempt: the app must still be able to learn that it's too old, and
  providers aren't apps.

HOW IT WORKS
------------
Plain ASGI middleware (not `BaseHTTPMiddleware`), so a streamed response isn't buffered. The
version check answers with the standard error envelope itself, because it runs before
routing.
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.problems import ApiError, problem_json
from app.identity.tokens import verify_access_token

logger = logging.getLogger(__name__)
access_logger = logging.getLogger("app.access")

HSTS = b"max-age=31536000; includeSubDomains"
VERSION_EXEMPT_PREFIXES = ("/v1/meta/config", "/health", "/ready", "/v1/webhooks/")


def parse_version(value: str) -> tuple[int, ...] | None:
    """'1.4.2' -> (1, 4, 2); None for anything that isn't dotted numbers."""
    parts = value.strip().split(".")
    if not parts or not all(p.isdigit() for p in parts) or len(parts) > 4:
        return None
    return tuple(int(p) for p in parts)


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_v1 = scope["path"].startswith("/v1/")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                names = {name.lower() for name, _ in headers}
                headers.append((b"x-content-type-options", b"nosniff"))
                headers.append((b"strict-transport-security", HSTS))
                if is_v1 and b"cache-control" not in names:
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)


class AppVersionMiddleware:
    """426 UPGRADE_REQUIRED below the platform's minimum (prd/02 §9.2)."""

    def __init__(
        self,
        app: ASGIApp,
        minimums: Callable[[], dict[str, str]],
        store_urls: Callable[[], dict[str, str]],
    ) -> None:
        self.app = app
        self.minimums = minimums
        self.store_urls = store_urls

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if (
            scope["type"] != "http"
            or not path.startswith("/v1/")
            or path.startswith(VERSION_EXEMPT_PREFIXES)
        ):
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        platform = headers.get(b"x-platform", b"").decode("latin-1").lower()
        version = parse_version(headers.get(b"x-app-version", b"").decode("latin-1"))
        minimum_text = self.minimums().get(platform)
        minimum = parse_version(minimum_text) if minimum_text else None
        if version is not None and minimum is not None and version < minimum:
            body = problem_json(
                "UPGRADE_REQUIRED",
                min_version=minimum_text,
                store_url=self.store_urls().get(platform),
            )
            await send(
                {
                    "type": "http.response.start",
                    "status": 426,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


class UnhandledErrorMiddleware:
    """Turn an unexpected exception into `500 INTERNAL_ERROR` inside the request-id scope.

    Starlette's own catch-all runs outside every middleware, where the request id is already
    gone, so a crash would leave no id for the user to quote. Added innermost, this answers
    with the envelope instead and logs the traceback under the request's id.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception:
            logger.exception("unhandled error on %s", scope.get("path"))
            if started:
                raise
            body = problem_json("INTERNAL_ERROR")
            await send(
                {
                    "type": "http.response.start",
                    "status": 500,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})


class TokenBucket:
    """A refilling bucket: `capacity` requests at once, refilled at `rate` per second."""

    def __init__(self, capacity: float, rate: float) -> None:
        self.capacity = capacity
        self.rate = rate
        self.tokens = capacity
        self.updated = time.monotonic()

    def take(self) -> float:
        """Spend one token; 0 when allowed, else the seconds until one is available."""
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = now
        if self.tokens >= 1:
            self.tokens -= 1
            return 0.0
        return (1 - self.tokens) / self.rate


class UserRateLimitMiddleware:
    """The general per-user abuse limit: 120 a minute, bursts of 60 (prd/02 §8).

    In memory, per process: with N instances the real limit is N x 120, which is fine for
    stopping abuse because nobody is promised an exact number. Exact limits (quotas, login)
    live in Postgres. Requests without a valid token aren't counted here.
    """

    def __init__(
        self, app: ASGIApp, per_minute: int = 120, burst: int = 60, max_users: int = 50_000
    ) -> None:
        self.app = app
        self.rate = per_minute / 60.0
        self.burst = burst
        self.max_users = max_users
        self.buckets: OrderedDict[uuid.UUID, TokenBucket] = OrderedDict()

    def _bucket(self, user_id: uuid.UUID) -> TokenBucket:
        bucket = self.buckets.pop(user_id, None) or TokenBucket(self.burst, self.rate)
        self.buckets[user_id] = bucket  # most recently used last
        while len(self.buckets) > self.max_users:
            self.buckets.popitem(last=False)
        return bucket

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith("/v1/"):
            await self.app(scope, receive, send)
            return
        user_id = user_from_scope(scope)
        if user_id is not None:
            scope.setdefault("state", {})["user_id"] = str(user_id)
            wait = self._bucket(user_id).take()
            if wait > 0:
                body = problem_json("RATE_LIMITED")
                await send(
                    {
                        "type": "http.response.start",
                        "status": 429,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()),
                            (b"retry-after", str(math.ceil(wait)).encode()),
                            (b"ratelimit-limit", str(self.burst).encode()),
                            (b"ratelimit-remaining", b"0"),
                            (b"ratelimit-reset", str(math.ceil(wait)).encode()),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


class RequestLogMiddleware:
    """One structured line per request, and never a body (prd/02 §12.2, PR-3).

    The line holds the request id (from the context), method, route template (so ids don't
    end up in the logs), status, latency and the pseudonymous user id. Bodies are never read
    here, so no route can leak a password, a message or a measurement into the logs.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 500

        async def tracking_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        finally:
            route = scope.get("route")
            access_logger.info(
                "request",
                extra={
                    "method": scope.get("method"),
                    "route": getattr(route, "path", "unmatched"),
                    "status": status,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "user_id": scope.get("state", {}).get("user_id"),
                },
            )


def user_from_scope(scope: Scope) -> uuid.UUID | None:
    authorization = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    try:
        return verify_access_token(token.strip()).user_id
    except ApiError:
        return None
