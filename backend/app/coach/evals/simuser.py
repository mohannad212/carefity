"""
app/coach/evals/simuser.py
==========================

WHY THIS FILE EXISTS
--------------------
Some scenarios can't be scripted turn by turn: an onboarding chat depends on what the coach
asks. For those a Haiku-simulated user plays a written persona and goal (prd/05 §12.1), and
says it's done when it has nothing left to add.

HOW IT WORKS
------------
`next_message(persona, history)` returns the user's next message, or None when the persona
would stop. The real one asks Haiku for `{message, done}` as structured output; any failure
ends the conversation, so the onboarding check then fails rather than hanging.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.coach import llm
from app.coach.evals.scenarios import Persona

PROMPT = (Path(__file__).parent / "prompts" / "simuser_v1.md").read_text(encoding="utf-8")
SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["message", "done"],
    "properties": {"message": {"type": "string"}, "done": {"type": "boolean"}},
}


class SimUser(Protocol):
    def next_message(self, persona: Persona, history: list[tuple[str, str]]) -> str | None: ...


@dataclass
class ClaudeSimUser:
    client: Any = None

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = llm.client()

    def next_message(self, persona: Persona, history: list[tuple[str, str]]) -> str | None:
        params = llm.request_params(
            llm.route("classifier"),  # Haiku, low effort
            system=llm.static_system(PROMPT),
            messages=[{"role": "user", "content": json.dumps(
                {"persona": persona.who, "goal": persona.goal,
                 "conversation": [{"from": who, "text": said} for who, said in history]})}],
        )  # fmt: skip
        params["max_tokens"] = 400
        params["output_config"] = {**params["output_config"],
                                   "format": {"type": "json_schema", "schema": SCHEMA}}  # fmt: skip
        params["thinking"] = {"type": "disabled"}
        params.pop("betas", None)
        try:
            response = self.client.with_options(timeout=30).beta.messages.create(**params)
            raw = next(b.text for b in response.content if getattr(b, "type", "") == "text")
            data = json.loads(raw)
        except Exception:  # noqa: BLE001 - the conversation simply ends
            return None
        if data.get("done") or not str(data.get("message", "")).strip():
            return None
        return str(data["message"]).strip()
