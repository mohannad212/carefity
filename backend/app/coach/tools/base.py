"""
app/coach/tools/base.py
=======================

The contract between the chat service and the coach's tools (prd/05 §6): the definitions the
model sees, a status line shown while a tool runs (§14), and running one call. A `Toolbox`
never raises for a bad input or a failing tool: the result is a `tool_result` with
`is_error: true` and a short reason, so the model can correct itself (§6, §15).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from app.db.session import Database


@dataclass(frozen=True)
class ToolUser:
    id: uuid.UUID
    tier: str  # 'free' | 'pro'
    units: str  # 'metric' | 'imperial'
    timezone: str


@dataclass(frozen=True)
class ToolOutcome:
    content: str  # JSON text, sent as the tool_result content
    is_error: bool = False
    # An `action` SSE event for the app (a chip with Undo, a proposal to accept), or None.
    action: dict[str, Any] | None = None
    # Onboarding's `update_profile_draft`: the validated fields, merged and streamed by the
    # service as a `profile_draft` event; the service writes the tool_result content then.
    draft: dict[str, Any] | None = None


class Toolbox(Protocol):
    def definitions(self) -> list[dict[str, Any]]: ...

    def status(self, name: str) -> str: ...

    def run(
        self, db: Database, user: ToolUser, name: str, raw_input: Any, now: datetime
    ) -> ToolOutcome: ...


class NoTools:
    """A toolbox with nothing in it (tests of the service alone)."""

    def definitions(self) -> list[dict[str, Any]]:
        return []

    def status(self, name: str) -> str:
        return "Thinking…"

    def run(
        self, db: Database, user: ToolUser, name: str, raw_input: Any, now: datetime
    ) -> ToolOutcome:
        return ToolOutcome('{"error":"unknown_tool"}', is_error=True)
