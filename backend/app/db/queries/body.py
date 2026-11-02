"""
app/db/queries/body.py
======================

WHY THIS FILE EXISTS
--------------------
The Progress tab and the adaptive engine read the weight trend and the latest body-composition
reading (prd/07). Both are small, frequent reads.

HOW IT WORKS
------------
- **Q18, weight entries for the trend** (90 days by default): `ix_weight_entry__user_time`
  carries `INCLUDE (weight_kg)`, so the answer comes from the index alone.
- **Q19, latest InBody reading:** `ix_inbody_result__user_time` is partial (`confirmed_at
  IS NOT NULL`). A reading waiting for the user's confirmation is never used, because the
  engine must not act on a sheet that may have been misread.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, Row, text

TREND_WINDOW = timedelta(days=90)

# Q18 (prd/01 §12.2).
Q18_WEIGHTS = text("""
    SELECT measured_at, weight_kg FROM body.weight_entry
     WHERE user_id = :user_id AND measured_at > now() - :window
     ORDER BY measured_at DESC
    """)

# Q19 (prd/01 §12.2).
Q19_LATEST_INBODY = text("""
    SELECT id, measured_at, local_date, weight_kg, skeletal_muscle_mass_kg, body_fat_mass_kg,
           lean_body_mass_kg, percent_body_fat, bmr_kcal, confirmed_at
      FROM body.inbody_result
     WHERE user_id = :user_id AND confirmed_at IS NOT NULL
     ORDER BY measured_at DESC
     LIMIT 1
    """)


def weights(
    conn: Connection, user_id: uuid.UUID, window: timedelta = TREND_WINDOW
) -> list[Row[Any]]:
    """Q18: weight entries in the window, newest first."""
    return list(conn.execute(Q18_WEIGHTS, {"user_id": user_id, "window": window}))


def latest_inbody(conn: Connection, user_id: uuid.UUID) -> Row[Any] | None:
    """Q19: the most recent InBody reading the user has confirmed."""
    return conn.execute(Q19_LATEST_INBODY, {"user_id": user_id}).one_or_none()
