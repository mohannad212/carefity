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
    SELECT task, id, version, artifact_uri, artifact_sha256, taxonomy, metrics
      FROM ml.model_version
     WHERE status = 'serving'
    """)

# Candidates in shadow testing (prd/03 §10.3): registered with `metrics.shadow_since`.
SHADOW_CANDIDATES = text("""
    SELECT task, id, version, artifact_uri, artifact_sha256, taxonomy, metrics
      FROM ml.model_version
     WHERE status = 'candidate' AND metrics ? 'shadow_since'
     ORDER BY created_at DESC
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


class PromotionError(ValueError):
    """No such version to promote, or nothing to roll back to."""


RETIRE_SERVING = text("""
    UPDATE ml.model_version SET status = 'retired', retired_at = now()
     WHERE task = :task AND status = 'serving'
    RETURNING id
    """)
SERVE = text("""
    UPDATE ml.model_version SET status = 'serving', promoted_at = now(), retired_at = NULL
     WHERE task = :task AND version = :version AND status IN ('candidate', 'retired')
    RETURNING id
    """)
PREVIOUS_SERVING = text("""
    SELECT version FROM ml.model_version
     WHERE task = :task AND status = 'retired' AND promoted_at IS NOT NULL
     ORDER BY retired_at DESC, promoted_at DESC
     LIMIT 1
    """)


def promote(conn: Connection, task: str, version: str) -> uuid.UUID:
    """Serve `version` for `task` and retire whatever served before, in the caller's one
    transaction (FR-X3). `ux_model_version__one_serving` guarantees a single winner."""
    conn.execute(RETIRE_SERVING, {"task": task})
    served = conn.execute(SERVE, {"task": task, "version": version}).scalar_one_or_none()
    if served is None:
        raise PromotionError(f"{task} has no candidate or retired version {version!r}")
    return uuid.UUID(str(served))


def roll_back(conn: Connection, task: str) -> str:
    """Serve the version that served before the current one; the same transaction, reversed."""
    previous = conn.execute(PREVIOUS_SERVING, {"task": task}).scalar_one_or_none()
    if previous is None:
        raise PromotionError(f"{task} has no earlier serving version to roll back to")
    promote(conn, task, previous)
    return str(previous)


def shadow_candidates(conn: Connection) -> dict[str, Row[Any]]:
    """The newest shadowed candidate of each task."""
    found: dict[str, Row[Any]] = {}
    for row in conn.execute(SHADOW_CANDIDATES):
        found.setdefault(row.task, row)
    return found


def serving_models(conn: Connection) -> dict[str, Row[Any]]:
    """Q31: the serving version of each task, by task name."""
    return {row.task: row for row in conn.execute(Q31_SERVING_MODELS)}


def evaluate(conn: Connection, version_id: uuid.UUID, since: datetime, until: datetime) -> Row[Any]:
    """Q32: top-1 agreement with users' choices and portion MAPE for one version and window."""
    params = {"version_id": version_id, "since": since, "until": until}
    return conn.execute(Q32_EVALUATION, params).one()
