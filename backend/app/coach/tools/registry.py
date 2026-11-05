"""
app/coach/tools/registry.py
===========================

`CoachToolbox`, the toolbox the chat service uses (prd/05 §6):

1. **Validate** the input with the tool's Pydantic model. A bad input is an `is_error` result
   with the reason, so the model can correct itself (eager streaming means the API doesn't).
2. **Pro tools** answer `{"error": "pro_required"}` for a free user (a normal result, not an
   error): the coach explains once what Pro would do and carries on (§6).
3. **Run** the handler as the user in its own short transaction (`01 §15.3`).
4. **Fail softly:** an engine refusal the handler doesn't turn into a result, or any crash,
   becomes an `is_error` result with a generic reason; the model continues and the crash is
   logged (§15). The transaction rolls back, so a failed write leaves nothing behind.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from app.coach.tools import reads, writes
from app.coach.tools.base import ToolOutcome, ToolUser
from app.coach.tools.definitions import DEFINITIONS, INPUTS, PRO_TOOLS, STATUS
from app.core.problems import ApiError
from app.db.session import Database

logger = logging.getLogger(__name__)

Handler = Callable[..., Any]
READS: dict[str, Handler] = {
    "get_today": reads.get_today,
    "get_trends": reads.get_trends,
    "get_plan": reads.get_plan,
    "get_exercise_history": reads.get_exercise_history,
    "find_exercises": reads.find_exercises,
    "lookup_food": reads.lookup_food,
}
WRITES: dict[str, Handler] = {
    "propose_plan_change": writes.propose_plan_change,
    "propose_target_change": writes.propose_target_change,
    "log_weight": writes.log_weight,
    "record_injury": writes.record_injury,
    "resolve_injury": writes.resolve_injury,
    "record_food_exclusion": writes.record_food_exclusion,
    "remember": writes.remember,
    "forget": writes.forget,
    "schedule_checkin": writes.schedule_checkin,
    "flag_safety": writes.flag_safety,
}


def _dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)


def _error(reason: str, **extra: Any) -> ToolOutcome:
    return ToolOutcome(_dumps({"error": reason, **extra}), is_error=True)


class CoachToolbox:
    def definitions(self) -> list[dict[str, Any]]:
        return DEFINITIONS

    def status(self, name: str) -> str:
        return STATUS.get(name, "Thinking…")

    def run(
        self, db: Database, user: ToolUser, name: str, raw_input: Any, now: datetime
    ) -> ToolOutcome:
        model = INPUTS.get(name)
        if model is None:
            return _error("unknown_tool", tool=name)
        try:
            args = model.model_validate(raw_input or {})
        except ValidationError as exc:
            issues = [f"{'.'.join(map(str, e['loc'])) or 'input'}: {e['msg']}"
                      for e in exc.errors()[:5]]  # fmt: skip
            return _error("invalid_input", issues=issues)
        if name in PRO_TOOLS and user.tier != "pro":
            return ToolOutcome(_dumps({"error": "pro_required", "feature": name}))
        try:
            with db.transaction(user.id) as conn:
                if name in READS:
                    return ToolOutcome(_dumps(READS[name](conn, user, args, now)))
                result, action = WRITES[name](conn, user, args, now)
                return ToolOutcome(_dumps(result), action=action or None)
        except ApiError as err:
            if err.code == "PROFILE_REQUIRED":
                return ToolOutcome(_dumps({"error": "profile_required", **err.details}))
            return _error(err.code.lower(), message=err.message)
        except Exception:
            logger.exception("coach tool %s failed", name)
            return _error("tool_failed", message="That didn't work; carry on without it.")
