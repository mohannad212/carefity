"""
app/coach/actions.py
====================

`POST /v1/coach/undo {type, id}`: the Undo on a chip the coach's tools showed (prd/05 §6). It
takes back one write the coach made in the last 5 minutes:

| type | Undo |
|---|---|
| `weight_logged` | deletes the manual weight entry |
| `injury_recorded` | deletes the injury the coach recorded |
| `injury_resolved` | reopens the injury |
| `food_exclusion_recorded` | deletes the exclusion |
| `memory_saved` | deletes the memory fact |

Only rows the coach wrote qualify (`source = 'coach_chat'`, a manual weight), within the window
measured from when the row was written. After that the user edits them in Settings as usual.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import Connection, text

from app.core.problems import ApiError

WINDOW = timedelta(minutes=5)
Kind = Literal[
    "weight_logged",
    "injury_recorded",
    "injury_resolved",
    "food_exclusion_recorded",
    "memory_saved",
]

UNDO = {
    "weight_logged": text("""
        DELETE FROM body.weight_entry WHERE user_id = :u AND id = :id AND source = 'manual'
           AND created_at > :since"""),
    "injury_recorded": text("""
        DELETE FROM coach.injury WHERE user_id = :u AND id = :id AND source = 'coach_chat'
           AND created_at > :since"""),
    "injury_resolved": text("""
        UPDATE coach.injury SET resolved_on = NULL
         WHERE user_id = :u AND id = :id AND resolved_on IS NOT NULL AND updated_at > :since"""),
    "food_exclusion_recorded": text("""
        DELETE FROM coach.food_exclusion WHERE user_id = :u AND id = :id
           AND created_at > :since"""),
    "memory_saved": text("""
        DELETE FROM coach.memory_fact WHERE user_id = :u AND id = :id AND created_at > :since"""),
}


def undo(
    conn: Connection, user_id: uuid.UUID, kind: Kind, row_id: uuid.UUID, now: datetime
) -> None:
    done = conn.execute(UNDO[kind], {"u": user_id, "id": row_id, "since": now - WINDOW}).rowcount
    if done != 1:
        raise ApiError("UNDO_NOT_AVAILABLE", details={"type": kind, "id": str(row_id)})
