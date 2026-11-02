"""
app/core/logging.py
===================

WHY THIS FILE EXISTS
--------------------
Staging and production logs are read by machines first (Better Stack, `11 §7`), so each line
is one JSON object with a timestamp, a level, the event and a `request_id`. A support ticket
or a Sentry error can then be traced to every line the request wrote.

HOW IT WORKS
------------
`configure_logging()` routes the standard `logging` module through structlog's formatter, so
the existing `logging.getLogger(__name__)` calls produce the same JSON lines as new
`structlog.get_logger()` calls. Locally, `json_logs=False` prints readable console lines
instead.

`RequestIdMiddleware` takes the client's `X-Request-ID` header if it's a sane length, or makes
one. It binds the id into structlog's context variables for the length of the request, and
echoes it back in the response header.
"""

from __future__ import annotations

import logging
import uuid
from typing import TextIO

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER = "x-request-id"
_MAX_REQUEST_ID_LENGTH = 64

_SHARED_PROCESSORS: list[structlog.types.Processor] = [
    structlog.contextvars.merge_contextvars,
    structlog.stdlib.add_log_level,
    structlog.stdlib.add_logger_name,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
]


def configure_logging(json_logs: bool, level: str = "INFO", stream: TextIO | None = None) -> None:
    """Send every log line, stdlib or structlog, through one formatter to `stream` (stderr)."""
    renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer() if json_logs else structlog.dev.ConsoleRenderer()
    )
    structlog.configure(
        processors=[*_SHARED_PROCESSORS, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    handler = logging.StreamHandler(stream)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            # ExtraAdder keeps a stdlib record's `extra` fields (the access line's route,
            # status, latency and user) in the rendered line.
            foreign_pre_chain=[*_SHARED_PROCESSORS, structlog.stdlib.ExtraAdder()],
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.format_exc_info,
                renderer,
            ],
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)


class RequestIdMiddleware:
    """Bind a request id to every log line written while a request is handled."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = dict(scope["headers"]).get(REQUEST_ID_HEADER.encode(), b"").decode("latin-1")
        request_id = incoming if 0 < len(incoming) <= _MAX_REQUEST_ID_LENGTH else uuid.uuid4().hex

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                message["headers"].append((REQUEST_ID_HEADER.encode(), request_id.encode()))
            await send(message)

        with structlog.contextvars.bound_contextvars(request_id=request_id):
            await self.app(scope, receive, send_with_id)
