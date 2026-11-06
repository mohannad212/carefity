"""
app/coach/prompt.py
===================

WHY THIS FILE EXISTS
--------------------
The coach's static prefix is one system prompt and one tool set for every user and every plan
(C4), byte-identical so the prompt cache is shared across all users (§4.6) and so an epoch's
history stays valid (§4.2). `prompt_version` names that prefix: it changes exactly when the
prompt or a tool definition changes, and a change rolls every user's epoch over at their next
message (§4.5, condition 3).

HOW IT WORKS
------------
- `COACH_SYSTEM` is `prompts/coach_system_v1.md` (prd/05 Appendix A), read once.
- `prompt_version(tools)` hashes the system text plus the canonical JSON of the tool
  definitions (keys sorted, no whitespace), so reordering a dict's keys in code doesn't
  count as a change, but any real edit does. The tools are sent in name order (C4); the
  hash uses the same order.
- Nothing that varies (the date, the user's name, an A/B variant) may be in the prefix. A
  test scans the prompt for date-like text and template placeholders.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

PROMPTS = Path(__file__).parent / "prompts"
COACH_SYSTEM_NAME = "coach_system_v1"
COACH_SYSTEM = (PROMPTS / f"{COACH_SYSTEM_NAME}.md").read_text(encoding="utf-8")


def sorted_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tools in name order: the order is part of the cached prefix (C4, §4.6)."""
    return sorted(tools, key=lambda t: str(t["name"]))


def prompt_version(
    tools: list[dict[str, Any]], system: str = COACH_SYSTEM, name: str = COACH_SYSTEM_NAME
) -> str:
    canonical = json.dumps(
        sorted_tools(tools), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    digest = hashlib.sha256((system + "\x00" + canonical).encode("utf-8")).hexdigest()
    return f"{name}:{digest[:16]}"
