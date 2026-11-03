"""
app/db/queries/ml.py
====================

WHY THIS FILE EXISTS
--------------------
The inference service must know which model version serves each task (prd/03 §10.3, prd/11
§4), and offline jobs evaluate a version against what users actually confirmed (FR-X3).

HOW IT WORKS
------------
- **Q31, serving model per task:** `ux_model_version__one_serving` is partial and unique, so
  it holds at most one row per task. The inference service polls this every 60 seconds and
  hot-swaps when the answer changes.
- **Q32, evaluation by version:** `ix_recognition_event__eval` on (classifier_version_id,
  created_at). Offline jobs only; it scans a time range of one version's events, so callers
  always pass a window.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, Row, text

# Q31 (prd/01 §12.2).
Q31_SERVING_MODELS = text("""
    SELECT task, id, version, artifact_uri, artifact_sha256, taxonomy FROM ml.model_version
     WHERE status = 'serving'
    """)

# Q32 (prd/01 §12.2).
Q32_EVALUATION = text("""
    SELECT count(*) AS events,
           count(*) FILTER (WHERE chosen_label IS NOT NULL) AS labelled,
           count(*) FILTER (WHERE chosen_label IS NOT NULL AND NOT was_corrected) AS top1_correct,
           count(*) FILTER (WHERE confirmed_g IS NOT NULL AND portion_point_g IS NOT NULL)
             AS portions,
           avg(abs(portion_point_g - confirmed_g) / confirmed_g)
             FILTER (WHERE confirmed_g > 0 AND portion_point_g IS NOT NULL) AS portion_mape
      FROM ml.recognition_event
     WHERE classifier_version_id = :version_id AND created_at >= :since AND created_at < :until
    """)


def serving_models(conn: Connection) -> dict[str, Row[Any]]:
    """Q31: the serving version of each task, by task name."""
    return {row.task: row for row in conn.execute(Q31_SERVING_MODELS)}


def evaluate(conn: Connection, version_id: uuid.UUID, since: datetime, until: datetime) -> Row[Any]:
    """Q32: top-1 agreement with users' choices and portion MAPE for one version and window."""
    params = {"version_id": version_id, "since": since, "until": until}
    return conn.execute(Q32_EVALUATION, params).one()
