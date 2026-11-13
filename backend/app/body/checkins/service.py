"""
app/body/checkins/service.py
============================

WHY THIS FILE EXISTS
--------------------
A body check-in is three photos, front, side and back (prd/07 B4). Each one is checked,
moderated, face-blurred and stripped of its metadata **before** anything is stored, and a
photo that fails any step is never stored at all (prd/07 §4.3, prd/02 §5.12, FR-B4).

HOW IT WORKS (`put_photo`, synchronous, prd/07 §4.3)
---------------------------------------------------
1. **Before decoding:** `body_photos_store` consent is current, the account is active and
   its owner is 18 or over, the check-in is the user's and still `capturing`.
2. **Decode** with Pillow's 40-megapixel bomb guard; JPEG only, 8 MB at most.
3. **Upright and clean:** the EXIF orientation is applied, then the image is re-encoded with
   no metadata at all (B8, PR-2), at a 2,048 px long edge.
4. **The models** (the inference service, `analyzer.py`): poses, faces, the moderation score.
   Unavailable → `503`, nothing stored.
5. **The pose check** (`pose.judge`, prd/07 §4.2's limits loosened by 1.2): any failure →
   `422 PHOTO_REJECTED`, with every failed check in `details.checks`.
6. **Moderation** (`moderation.py`) → `422 PHOTO_REJECTED, reason: nudity`.
7. **The blur** (`redact.py`): the head region always, the face boxes on front and side.
8. **The 512 px thumbnail,** from the blurred image.
9. **Store, then insert:** both objects, then the row (replacing an earlier photo of the same
   view, whose objects the cleanup trigger queues, prd/01 §10.2). If the insert fails, the new
   objects are deleted here; the weekly orphan sweep catches anything this misses.

The landmarks the **server** found are stored in `capture_meta.server` (next to what the
phone sent, `capture_meta.client`): alignment (§4.7) and the ghost overlay use them.
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import Connection, text

from app.body.checkins import align, moderation, pose, redact
from app.body.checkins.analyzer import (
    VIEWS,
    AnalyzerUnavailable,
    BodyAnalysis,
    BodyAnalyzer,
    Box,
    View,
)
from app.config import settings
from app.core import body_images
from app.core.problems import ApiError
from app.db.queries import identity as identity_q
from app.db.session import Database
from app.recognition import quality  # noqa: F401 - sets Pillow's 40-megapixel bomb guard
from app.storage import Storage

LONG_EDGE = 2048
THUMB_EDGE = 512
MIN_SHORT_EDGE = 480
JPEG_QUALITY = 90
MAX_META_BYTES = 16_000
ADULT = 18

USER = text("SELECT birth_date, timezone, status FROM identity.app_user WHERE id = :u")
CHECKIN = text("""
    SELECT id, taken_at, local_date, sequence_no, status FROM body.checkin
    WHERE user_id = :u AND id = :id
    """)
NEXT_SEQUENCE = text(
    "SELECT coalesce(max(sequence_no), 0) + 1 FROM body.checkin WHERE user_id = :u"
)
LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended('checkin:' || :u, 0))")
INSERT_CHECKIN = text("""
    INSERT INTO body.checkin (user_id, id, taken_at, local_date, sequence_no, status)
    VALUES (:u, :id, :taken_at, :local_date, :seq, 'capturing')
    """)
PHOTOS = text("""
    SELECT id, checkin_id, view, object_key, thumb_object_key, width, height, capture_meta,
           face_redacted, created_at
    FROM body.photo WHERE user_id = :u AND checkin_id = ANY(:ids)
    """)
DELETE_VIEW = text(
    "DELETE FROM body.photo WHERE user_id = :u AND checkin_id = :c AND view = :v RETURNING id"
)
INSERT_PHOTO = text("""
    INSERT INTO body.photo (user_id, id, checkin_id, view, object_key, thumb_object_key, width,
                            height, capture_meta, nudity_score, face_redacted)
    VALUES (:u, :id, :c, :v, :key, :thumb, :w, :h, CAST(:meta AS jsonb), :score, true)
    """)
SET_STATUS = text("UPDATE body.checkin SET status = :s WHERE user_id = :u AND id = :id")
LIST = text("""
    SELECT id, taken_at, local_date, sequence_no, status FROM body.checkin
    WHERE user_id = :u AND (CAST(:before AS integer) IS NULL OR sequence_no < :before)
    ORDER BY sequence_no DESC LIMIT :n
    """)
DELETE_CHECKIN = text("DELETE FROM body.checkin WHERE user_id = :u AND id = :id RETURNING id")
ENDS = text("""
    SELECT min(sequence_no) AS first, max(sequence_no) AS latest FROM body.checkin
    WHERE user_id = :u AND status = 'complete'
    """)


# ---- the checks before anything else ------------------------------------------------------


def _age(birth: date, today: date) -> int:
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


def require_allowed(conn: Connection, user_id: uuid.UUID, now: datetime) -> None:
    """Consent, an active account, 18+ (prd/07 §4.3 step 1)."""
    if not identity_q.consents(conn, user_id).get("body_photos_store", False):
        raise ApiError(
            "CONSENT_REQUIRED",
            details={
                "purpose": "body_photos_store",
                "document_version": settings.legal_body_photos_store,
            },
        )
    user = conn.execute(USER, {"u": user_id}).one()
    if user.status != "active":
        raise ApiError("FORBIDDEN")
    if _age(user.birth_date, now.astimezone(ZoneInfo(user.timezone)).date()) < ADULT:
        raise ApiError("AGE_RESTRICTED", details={"minimum_age": ADULT})


def _checkin(conn: Connection, user_id: uuid.UUID, checkin_id: uuid.UUID) -> Any:
    row = conn.execute(CHECKIN, {"u": user_id, "id": checkin_id}).one_or_none()
    if row is None:
        raise ApiError("NOT_FOUND")
    return row


# ---- the image ----------------------------------------------------------------------------


def prepare(raw: bytes) -> Image.Image:
    """Decoded, upright, RGB, at most 2,048 px, with every byte of metadata gone (B8)."""
    if len(raw) > settings.checkin_max_upload_mb * 1024 * 1024:
        raise ApiError("IMAGE_TOO_LARGE", details={"max_mb": settings.checkin_max_upload_mb})
    try:
        image = Image.open(io.BytesIO(raw))
        if image.format != "JPEG":
            raise ApiError("IMAGE_BAD_FORMAT", "Check-in photos must be JPEG.")
        image.load()
    except Image.DecompressionBombError:
        too_big = {"max_mb": settings.checkin_max_upload_mb}
        raise ApiError("IMAGE_TOO_LARGE", details=too_big) from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise ApiError("IMAGE_BAD_FORMAT", "Check-in photos must be JPEG.") from None
    image = ImageOps.exif_transpose(image).convert("RGB")
    image.thumbnail((LONG_EDGE, LONG_EDGE), Image.Resampling.LANCZOS)
    if min(image.size) < MIN_SHORT_EDGE:
        raise ApiError("IMAGE_TOO_SMALL", details={"min_px": MIN_SHORT_EDGE})
    prepared = Image.open(io.BytesIO(encode(image)))  # what's analysed is what's stored
    return body_images.mark_image(prepared)


def encode(image: Image.Image) -> bytes:
    """JPEG with nothing but pixels: no EXIF, ICC, XMP or comment (Pillow writes none unless
    asked)."""
    out = io.BytesIO()
    image.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return body_images.mark_bytes(out.getvalue())  # PR-6: marked wherever it travels


def _capture_meta(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    if len(raw.encode()) > MAX_META_BYTES:
        raise ApiError("VALIDATION_ERROR", details={"fields": [
            {"field": "capture_meta", "issue": f"at most {MAX_META_BYTES} bytes"}]})  # fmt: skip
    try:
        meta = json.loads(raw)
    except ValueError:
        meta = None
    if not isinstance(meta, dict):
        raise ApiError("VALIDATION_ERROR", details={"fields": [
            {"field": "capture_meta", "issue": "a JSON object"}]})  # fmt: skip
    return meta


@dataclass(frozen=True)
class Processed:
    """One photo through steps 2-8 of prd/07 §4.3, everything but storing it."""

    image: Image.Image  # upright, clean, at most 2,048 px: what the models saw
    analysis: BodyAnalysis
    decision: moderation.Decision
    rejection: dict[str, Any] | None  # PHOTO_REJECTED's details, or None when it's kept
    regions: list[Box] = field(default_factory=list)  # what was blurred
    blurred: Image.Image | None = None
    photo_jpeg: bytes | None = None  # the bytes that are stored
    thumb_jpeg: bytes | None = None


def process(raw: bytes, view: View, client_meta: Mapping[str, Any], analyzer: BodyAnalyzer
            ) -> Processed:  # fmt: skip
    """Decode, clean, analyse, check, moderate, blur and encode one photo (no I/O of its own).

    The route and the §4.6 evaluation (`scripts/eval_checkins.py`) both call this, so the
    evaluation scores and times exactly what users get. Raises `ApiError` for an image it
    can't read and `SERVICE_UNAVAILABLE` when the models can't answer; a rejected photo comes
    back with its `rejection` (the pose first, then moderation) and nothing blurred."""
    image = prepare(raw)
    try:
        analysis = analyzer.analyze(encode(image), view)
        decision = moderation.decide(analysis)
    except AnalyzerUnavailable:
        raise ApiError(
            "SERVICE_UNAVAILABLE", "Please try again in a minute.", headers={"Retry-After": "60"}
        ) from None
    t = settings.pose_server_tolerance
    judgement = pose.judge(image, analysis.poses, view, client_meta, t)
    if (verdict := judgement.rejected) is not None:
        reject = {"reason": verdict.reason, "check": verdict.check,
                  "checks": list(judgement.checks), "view": view}  # fmt: skip
        return Processed(image, analysis, decision, reject)
    if decision.rejected:
        reject = {"reason": "nudity", "check": "clothing", "checks": ["clothing"], "view": view}
        return Processed(image, analysis, decision, reject)
    boxes = redact.regions(analysis.poses[0], analysis.faces, view, image.size)
    blurred = redact.blur(image, boxes)
    thumb = blurred.copy()
    thumb.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.Resampling.LANCZOS)
    return Processed(
        image, analysis, decision, None, boxes, blurred, encode(blurred), encode(thumb)
    )


# ---- the routes' work ---------------------------------------------------------------------


def create(
    conn: Connection, user_id: uuid.UUID, checkin_id: uuid.UUID, taken_at: datetime, tz: str,
    now: datetime,
) -> tuple[dict[str, Any], bool]:  # fmt: skip
    """The check-in (and whether it was created now): the same id again returns it."""
    require_allowed(conn, user_id, now)
    conn.execute(LOCK, {"u": str(user_id)})
    existing = conn.execute(CHECKIN, {"u": user_id, "id": checkin_id}).one_or_none()
    if existing is None:
        seq = conn.execute(NEXT_SEQUENCE, {"u": user_id}).scalar_one()
        conn.execute(
            INSERT_CHECKIN,
            {"u": user_id, "id": checkin_id, "taken_at": taken_at,
             "local_date": taken_at.astimezone(ZoneInfo(tz)).date(), "seq": seq},
        )  # fmt: skip
    return _out(conn, user_id, [_checkin(conn, user_id, checkin_id)])[0], existing is None


def put_photo(
    db: Database, storage: Storage, analyzer: BodyAnalyzer, user_id: uuid.UUID,
    checkin_id: uuid.UUID, view: View, raw: bytes, capture_meta: str | None, now: datetime,
) -> dict[str, Any]:  # fmt: skip
    with db.transaction(user_id) as conn:
        require_allowed(conn, user_id, now)
        if _checkin(conn, user_id, checkin_id).status != "capturing":
            raise ApiError("CHECKIN_NOT_CAPTURING")
    client_meta = _capture_meta(capture_meta)
    done = process(raw, view, client_meta, analyzer)
    if done.rejection is not None:
        raise ApiError("PHOTO_REJECTED", details=done.rejection)
    assert done.blurred is not None and done.photo_jpeg is not None and done.thumb_jpeg
    person, decision, blurred = done.analysis.poses[0], done.decision, done.blurred

    photo_id = uuid.uuid4()
    base = f"u/{user_id}/checkins/{checkin_id}/{view}-{uuid.uuid4()}"
    key, thumb_key = f"{base}.jpg", f"{base}-thumb.jpg"
    meta = {
        "client": client_meta,
        "server": {
            "landmarks": [[round(p.x, 4), round(p.y, 4), round(p.visibility, 3)]
                          for p in person],  # fmt: skip
            "tolerance": settings.pose_server_tolerance,
            "moderation": {"score": round(decision.score, 4), "threshold": decision.threshold},
            "models": done.analysis.models,
        },
    }
    storage.put(key, done.photo_jpeg, "image/jpeg")
    storage.put(thumb_key, done.thumb_jpeg, "image/jpeg")
    try:
        with db.transaction(user_id) as conn:
            # again, at the moment of storing: consent withdrawn mid-upload stores nothing (PR-7)
            require_allowed(conn, user_id, now)
            if _checkin(conn, user_id, checkin_id).status != "capturing":
                raise ApiError("CHECKIN_NOT_CAPTURING")
            conn.execute(DELETE_VIEW, {"u": user_id, "c": checkin_id, "v": view})
            conn.execute(
                INSERT_PHOTO,
                {"u": user_id, "id": photo_id, "c": checkin_id, "v": view, "key": key,
                 "thumb": thumb_key, "w": blurred.width, "h": blurred.height,
                 "meta": json.dumps(meta), "score": decision.score},
            )  # fmt: skip
            out = _out(conn, user_id, [_checkin(conn, user_id, checkin_id)], full=True)[0]
    except BaseException:
        for k in (key, thumb_key):
            try:
                storage.delete(k)
            except Exception:  # the orphan sweep (prd/01 §10.2) gets it
                pass
        raise
    result: dict[str, Any] = out
    return result


def complete(conn: Connection, user_id: uuid.UUID, checkin_id: uuid.UUID) -> dict[str, Any]:
    row = _checkin(conn, user_id, checkin_id)
    out = _out(conn, user_id, [row])[0]
    if out["missing_views"]:
        raise ApiError("CHECKIN_INCOMPLETE", details={"missing_views": out["missing_views"]})
    if row.status != "complete":
        conn.execute(SET_STATUS, {"s": "complete", "u": user_id, "id": checkin_id})
        out = _out(conn, user_id, [_checkin(conn, user_id, checkin_id)])[0]
    return out


def page(
    conn: Connection, user_id: uuid.UUID, before: int | None, limit: int
) -> tuple[list[dict[str, Any]], int | None]:
    rows = list(conn.execute(LIST, {"u": user_id, "before": before, "n": limit + 1}))
    more = len(rows) > limit
    rows = rows[:limit]
    return _out(conn, user_id, rows), (rows[-1].sequence_no if more else None)


def get(conn: Connection, user_id: uuid.UUID, checkin_id: uuid.UUID) -> dict[str, Any]:
    return _out(conn, user_id, [_checkin(conn, user_id, checkin_id)], full=True)[0]


def compare(
    conn: Connection, user_id: uuid.UUID, tier: str, from_id: uuid.UUID, to_id: uuid.UUID
) -> dict[str, Any]:
    """Two complete check-ins, earlier first, with an alignment per view (prd/07 §4.7).

    Free users compare their first complete check-in with their latest, and nothing else
    (`00 §5`); Pro compares any two."""
    if from_id == to_id:
        raise ApiError("VALIDATION_ERROR", details={"fields": [
            {"field": "to", "issue": "two different check-ins"}]})  # fmt: skip
    rows = sorted((_checkin(conn, user_id, i) for i in (from_id, to_id)),
                  key=lambda r: r.sequence_no)  # fmt: skip
    for row in rows:
        if row.status != "complete":
            missing = _out(conn, user_id, [row])[0]["missing_views"]
            raise ApiError("CHECKIN_INCOMPLETE", details={"checkin_id": str(row.id),
                                                          "missing_views": missing})  # fmt: skip
    if tier != "pro":
        ends = conn.execute(ENDS, {"u": user_id}).one()
        if (rows[0].sequence_no, rows[1].sequence_no) != (ends.first, ends.latest):
            raise ApiError(
                "PRO_REQUIRED",
                details={"feature": "compare_any_checkins",
                         "upgrade_prompt_key": "compare_any_checkins"},
            )  # fmt: skip
    earlier, later = _out(conn, user_id, rows, full=True)
    alignment = {view: align.pair(earlier["photos"][view], later["photos"][view]) for view in VIEWS}
    return {"from": earlier, "to": later, "alignment": alignment}


def delete_checkin(conn: Connection, user_id: uuid.UUID, checkin_id: uuid.UUID) -> None:
    """The rows go now (photos by cascade); the objects through the cleanup trigger."""
    if conn.execute(DELETE_CHECKIN, {"u": user_id, "id": checkin_id}).first() is None:
        raise ApiError("NOT_FOUND")


def delete_photo(conn: Connection, user_id: uuid.UUID, checkin_id: uuid.UUID, view: View) -> None:
    _checkin(conn, user_id, checkin_id)
    if conn.execute(DELETE_VIEW, {"u": user_id, "c": checkin_id, "v": view}).first() is None:
        raise ApiError("NOT_FOUND")
    # a check-in missing a view isn't complete any more
    conn.execute(SET_STATUS, {"s": "capturing", "u": user_id, "id": checkin_id})


# ---- the response shape -------------------------------------------------------------------


def _out(conn: Connection, user_id: uuid.UUID, rows: list[Any], full: bool = False
         ) -> list[dict[str, Any]]:  # fmt: skip
    """Check-ins with their photos' object keys; the route turns keys into signed URLs."""
    if not rows:
        return []
    photos: dict[uuid.UUID, dict[str, Any]] = {r.id: {} for r in rows}
    for p in conn.execute(PHOTOS, {"u": user_id, "ids": [r.id for r in rows]}):
        server = (p.capture_meta or {}).get("server", {})
        photos[p.checkin_id][p.view] = {
            "id": p.id,
            "view": p.view,
            "object_key": p.object_key if full else None,
            "thumb_object_key": p.thumb_object_key,
            "width": p.width,
            "height": p.height,
            "face_redacted": p.face_redacted,
            "landmarks": server.get("landmarks"),
            "created_at": p.created_at,
        }
    return [
        {
            "id": r.id,
            "sequence_no": r.sequence_no,
            "taken_at": r.taken_at,
            "local_date": r.local_date,
            "status": r.status,
            "photos": {v: photos[r.id].get(v) for v in VIEWS},
            "missing_views": [v for v in VIEWS if v not in photos[r.id]],
        }
        for r in rows
    ]
