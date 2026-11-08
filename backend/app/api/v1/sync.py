"""
app/api/v1/sync.py
==================

WHY THIS FILE EXISTS
--------------------
A user can log offline and on two phones (prd/02 §5.14, prd/01 §10.8). Each phone asks "what
changed since my last pull?", including deletions, and merges by id, keeping the higher
`row_version`. `GET /jobs/{id}` is how the app follows work that runs in the background.

HOW IT WORKS
------------
- **The cursor** is base64url JSON `{t, v: 1}`, signed with an HMAC so a tampered cursor is
  refused. A new pull reads from `t` minus 2 minutes (Q30's overlap): a transaction that
  commits after the last pull can carry an older `updated_at`, and the overlap still catches
  it (DB-15). The next cursor is the database time when this pull started.
- **Pages:** meals come in `updated_at, id` order, `limit` at a time. While `has_more`, the
  cursor also carries the last `(updated_at, id)` and the next page continues strictly after
  it, with no overlap, so a burst of more than `limit` changes in two minutes can't make the
  phone read the same page forever. Deletions come with the first page of each pull.
- **No cursor, or one older than 30 days:** a full resync of the last 90 days.
- **Jobs:** only the user's own are visible; anything else is `404`. A dead job reads as
  `failed`, and its internal error is never shown.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import Connection, text

from app.api.v1.deps import CurrentUser, current_user, user_conn
from app.api.v1.meals import MealOut
from app.config import settings
from app.core.problems import ERROR_RESPONSES, ApiError
from app.db.queries import meals as meal_queries
from app.db.queries.sync import OVERLAP
from app.nutrition import meals

router = APIRouter(prefix="/v1", tags=["sync"], responses=ERROR_RESPONSES)

FULL_RESYNC_AFTER = timedelta(days=30)
FULL_RESYNC_WINDOW = timedelta(days=90)


class Deleted(BaseModel):
    entity: str
    id: uuid.UUID
    deleted_at: str


class Changes(BaseModel):
    meals: list[MealOut]
    workouts: list[dict[str, Any]]
    weights: list[dict[str, Any]]
    deleted: list[Deleted]
    next_cursor: str
    has_more: bool


class JobError(BaseModel):
    code: str
    message: str


class JobOut(BaseModel):
    id: uuid.UUID
    kind: str
    status: str
    result: dict[str, Any] | None
    error: JobError | None
    poll_after_ms: int


def _key() -> bytes:
    return hashlib.sha256(b"sync-cursor:" + settings.secret_key.encode()).digest()


def encode_cursor(t: datetime, after: uuid.UUID | None = None) -> str:
    payload: dict[str, Any] = {"t": t.isoformat(), "v": 1}
    if after is not None:
        payload["id"] = str(after)
    raw = json.dumps(payload, separators=(",", ":")).encode()
    sig = hmac.new(_key(), raw, hashlib.sha256).digest()[:16]
    return f"{_b64(raw)}.{_b64(sig)}"


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID | None]:
    try:
        body, sig = cursor.split(".")
        raw = _unb64(body)
        if not hmac.compare_digest(
            _unb64(sig), hmac.new(_key(), raw, hashlib.sha256).digest()[:16]
        ):
            raise ValueError("bad signature")
        payload = json.loads(raw)
        if payload.get("v") != 1:
            raise ValueError("unknown version")
        t = datetime.fromisoformat(payload["t"])
        return t, uuid.UUID(payload["id"]) if "id" in payload else None
    except (ValueError, KeyError, TypeError, binascii.Error):
        raise ApiError(
            "VALIDATION_ERROR", details={"fields": [{"field": "cursor", "issue": "invalid"}]}
        ) from None


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


MEALS_SINCE = text(f"""
    SELECT {meal_queries.MEAL_COLUMNS}, updated_at FROM nutrition.meal
     WHERE user_id = :u AND updated_at > :since
     ORDER BY updated_at, id LIMIT :n
    """)
MEALS_AFTER = text(f"""
    SELECT {meal_queries.MEAL_COLUMNS}, updated_at FROM nutrition.meal
     WHERE user_id = :u AND (updated_at, id) > (:t, :id)
     ORDER BY updated_at, id LIMIT :n
    """)
WORKOUTS_SINCE = text("""
    SELECT id, updated_at, row_version FROM training.workout
     WHERE user_id = :u AND updated_at > :since ORDER BY updated_at, id
    """)
WEIGHTS_SINCE = text("""
    SELECT id, updated_at FROM body.weight_entry
     WHERE user_id = :u AND updated_at > :since ORDER BY updated_at, id
    """)
TOMBSTONES_SINCE = text("""
    SELECT entity, entity_id, deleted_at FROM ops.sync_tombstone
     WHERE user_id = :u AND deleted_at > :since ORDER BY deleted_at
    """)
NOW = text("SELECT statement_timestamp()")


@router.get("/sync/changes", response_model=Changes)
def changes(
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Changes:
    started: datetime = conn.execute(NOW).scalar_one()
    t, after = decode_cursor(cursor) if cursor else (None, None)
    if t is None or t < started - FULL_RESYNC_AFTER:
        t, after, since = None, None, started - FULL_RESYNC_WINDOW
    else:
        since = t - OVERLAP
    if after is not None and t is not None:
        rows = list(conn.execute(MEALS_AFTER, {"u": user.id, "t": t, "id": after, "n": limit + 1}))
    else:
        rows = list(conn.execute(MEALS_SINCE, {"u": user.id, "since": since, "n": limit + 1}))
    page, has_more = rows[:limit], len(rows) > limit
    first_page = after is None
    params = {"u": user.id, "since": since}
    deleted = list(conn.execute(TOMBSTONES_SINCE, params)) if first_page else []
    workouts = list(conn.execute(WORKOUTS_SINCE, params)) if first_page else []
    weights = list(conn.execute(WEIGHTS_SINCE, params)) if first_page else []
    if has_more:
        next_cursor = encode_cursor(page[-1].updated_at, page[-1].id)
    else:
        next_cursor = encode_cursor(started)
    return Changes(
        meals=[MealOut(**m) for m in meals.meals_out(conn, user.id, page)],
        workouts=[
            {"id": str(w.id), "updated_at": w.updated_at.isoformat(), "row_version": w.row_version}
            for w in workouts
        ],
        weights=[{"id": str(w.id), "updated_at": w.updated_at.isoformat()} for w in weights],
        deleted=[
            Deleted(entity=d.entity, id=d.entity_id, deleted_at=d.deleted_at.isoformat())
            for d in deleted
        ],
        next_cursor=next_cursor,
        has_more=has_more,
    )


JOB = text("""
    SELECT id, kind, status, result, created_at FROM ops.job WHERE id = :id AND user_id = :u
    """)


def poll_after_ms(age: timedelta) -> int:
    """1 s for the first 5 s, then 2 s, then 5 s (prd/02 §5.14)."""
    seconds = age.total_seconds()
    return 1000 if seconds < 5 else 2000 if seconds < 30 else 5000


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(
    job_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> JobOut:
    row = conn.execute(JOB, {"id": job_id, "u": user.id}).one_or_none()
    if row is None:
        raise ApiError("NOT_FOUND", details={"job_id": str(job_id)})
    status = "failed" if row.status in ("failed", "dead") else row.status
    error = None
    if status == "failed":  # a handler's own failure (JobFailed) says why; a crash doesn't
        own = (row.result or {}).get("error") if row.status == "failed" else None
        error = (
            JobError(code=own["code"], message=own["message"])
            if own
            else JobError(code="INTERNAL_ERROR", message="The job failed.")
        )
    return JobOut(
        id=row.id,
        kind=row.kind,
        status=status,
        result=row.result if status == "succeeded" else None,
        error=error,
        poll_after_ms=poll_after_ms(datetime.now(UTC) - row.created_at),
    )
