"""
app/body/inbody/service.py
==========================

WHY THIS FILE EXISTS
--------------------
The InBody flow from upload to a confirmed reading (prd/07 §2, prd/02 §5.11). A reading only
affects targets once the user has confirmed it, and every number the validator doubts has
been looked at first (B1). The sheet is kept no longer than needed (B2).

HOW IT WORKS
------------
1. **Upload** (`POST /v1/inbody`, `start`): needs `health_data` consent. The file's type comes
   from its bytes: a JPEG or PNG is decoded (Pillow's 40-megapixel bomb guard), turned upright
   and re-encoded as a JPEG of at most 2,048 px with no EXIF, GPS or maker data; a PDF of at
   most 5 pages is rewritten page by page, which drops its document metadata. One unit of the
   monthly `inbody_extract` allowance is spent, the file is stored, and an `inbody_extract`
   job is queued in the same transaction as the spend. If that transaction fails, the file is
   deleted.
2. **The job** (`run_job`): Claude reads the sheet (`extract.py`), the call is metered, then
   `validate.py` checks it. The reading is saved with `confirmed_at = NULL`, its flags and the
   raw extraction. A model error or timeout is retried (3 attempts in all). Something that
   isn't an InBody sheet, or a sheet with no readable weight, ends the job `failed` with
   `INBODY_UNREADABLE`; so does a refusal. The allowance is refunded and the file deleted.
   Running out of attempts does the same with `SERVICE_UNAVAILABLE`. A retried job whose
   reading already exists stops.
3. **Review** (`PATCH /v1/inbody/{id}`, `correct`): the user corrects flagged values. The
   corrections are kept next to the raw extraction (`raw_extraction.corrections`), so the
   evaluation can count how often each field was corrected, and the rules run again.
4. **Confirm** (`POST /v1/inbody/{id}/confirm`, `confirm`): refused with `409
   CONFIRMATION_REQUIRED` until every field still needing review is listed in
   `reviewed_fields`. In one transaction: `confirmed_at`, `keep_source`, a `weight_entry` with
   `source = 'inbody'` and the reading's id, and today's target recomputed for the active plan
   (Katch-McArdle now that lean mass is known, F15). Confirming twice changes nothing.
5. **The sweep** (`sweep_sources`, nightly): clears `source_object_key` 30 days after
   confirmation unless the user kept the sheet, and 30 days after upload for a reading never
   confirmed. The `trg_inbody_gc` trigger queues the file for deletion.
"""

from __future__ import annotations

import io
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import Connection, text

from app.body.inbody.dates import PrintedDate, read_printed
from app.body.inbody.extract import PROMPT_VERSION, InBodyModel, Kind
from app.body.inbody.schema import (
    COLUMNS,
    DB_RANGES,
    FIELD_COLUMNS,
    INTEGER_COLUMNS,
    InBodyExtraction,
)
from app.body.inbody.validate import Normalised, Report, check, normalise, review_fields
from app.coach.llm import record_usage
from app.config import settings
from app.core.problems import ApiError
from app.core.uuid7 import new_id
from app.db.queries import billing
from app.db.queries import identity as identity_q
from app.db.queries.jobs import ClaimedJob
from app.db.session import Database
from app.engine.core.targets import compute_targets
from app.engine.service import UPSERT_TARGET, active_plan_id, load_input, local_today
from app.recognition import quality  # noqa: F401 - sets Pillow's 40-megapixel bomb guard
from app.storage import Storage
from app.worker import JobFailed

FEATURE = "inbody_extract"
JOB_KIND = "inbody_extract"
MAX_ATTEMPTS = 3
LONG_EDGE = 2048
JPEG_QUALITY = 90
RECENT_WEIGHT_DAYS = 30  # I9 compares with the latest app weight from this window
DATE_FLAG = "date:measured_at"  # the printed date was ambiguous, unreadable or missing
EXPLAINERS = Path(__file__).resolve().parents[3] / "content" / "body" / "inbody_explainers_v1.yaml"

UNREADABLE = (
    "INBODY_UNREADABLE",
    "We couldn't read an InBody result on that. Try a sharper photo, or enter the values.",
)
UNAVAILABLE = (
    "SERVICE_UNAVAILABLE",
    "We couldn't read your report right now. Please try again later.",
)


# ---- the upload ----


def sanitise(raw: bytes) -> tuple[Kind, bytes]:
    """The file as it will be stored and read: re-encoded, with no metadata."""
    if not raw:
        raise ApiError("IMAGE_BAD_FORMAT")
    if len(raw) > settings.inbody_max_upload_mb * 1024 * 1024:
        raise ApiError("IMAGE_TOO_LARGE", details={"max_mb": settings.inbody_max_upload_mb})
    if raw.startswith(b"%PDF-"):
        return "pdf", _clean_pdf(raw)
    try:
        image = Image.open(io.BytesIO(raw))
        if image.format not in ("JPEG", "PNG"):
            raise ApiError("IMAGE_BAD_FORMAT")
        image.load()
    except Image.DecompressionBombError:
        raise ApiError(
            "IMAGE_TOO_LARGE", details={"max_mb": settings.inbody_max_upload_mb}
        ) from None
    except (UnidentifiedImageError, OSError):
        raise ApiError("IMAGE_BAD_FORMAT") from None
    image = ImageOps.exif_transpose(image).convert("RGB")  # upright, before EXIF is dropped
    image.thumbnail((LONG_EDGE, LONG_EDGE))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=JPEG_QUALITY)  # Pillow writes no EXIF unless asked
    return "image", out.getvalue()


def _clean_pdf(raw: bytes) -> bytes:
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted:
            raise ApiError("IMAGE_BAD_FORMAT")
        pages = list(reader.pages)
    except (PdfReadError, ValueError, KeyError, OSError):
        raise ApiError("IMAGE_BAD_FORMAT") from None
    if not pages or len(pages) > settings.inbody_max_pdf_pages:
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "file",
                                 "issue": f"1 to {settings.inbody_max_pdf_pages} pages"}]},
        )  # fmt: skip
    writer = PdfWriter()
    for page in pages:  # pages only: no document info, no XMP, no attachments
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


USER = text("SELECT timezone, quota_timezone FROM identity.app_user WHERE id = :u")
LIMIT = text("""SELECT limit_value FROM billing.plan_limit
                 WHERE tier = :t AND feature = :f AND period = 'month'""")
USAGE = text("""SELECT used, bonus FROM billing.usage_counter
                 WHERE user_id = :u AND feature = :f AND period_start = :p""")
QUEUE = text("""
    INSERT INTO ops.job (id, kind, payload, user_id, status, max_attempts)
    VALUES (:id, :kind, CAST(:payload AS jsonb), :u, 'queued', :max)
    """)


def _require_consent(conn: Connection, user_id: uuid.UUID) -> None:
    if not identity_q.consents(conn, user_id).get("health_data", False):
        raise ApiError(
            "CONSENT_REQUIRED",
            details={"purpose": "health_data", "document_version": settings.legal_health_data},
        )


def _spend(conn: Connection, user_id: uuid.UUID, tier: str, now: datetime) -> date:
    """One unit of this month's allowance, or `429 QUOTA_EXHAUSTED`; returns the period."""
    quota_tz = conn.execute(USER, {"u": user_id}).one().quota_timezone
    period = local_today(quota_tz, now).replace(day=1)
    limit = int(conn.execute(LIMIT, {"t": tier, "f": FEATURE}).scalar_one_or_none() or 0)
    if billing.use_unit(conn, user_id, FEATURE, period, limit) is None:
        usage = conn.execute(USAGE, {"u": user_id, "f": FEATURE, "p": period}).one_or_none()
        nxt = (period + timedelta(days=32)).replace(day=1)
        resets = datetime.combine(nxt, datetime.min.time(), ZoneInfo(quota_tz))
        raise ApiError(
            "QUOTA_EXHAUSTED",
            details={
                "feature": FEATURE,
                "reason": "monthly_limit",
                "used": usage.used if usage else limit,
                "limit": limit,
                "bonus": usage.bonus if usage else 0,
                "resets_at": resets.astimezone(UTC).isoformat(),
                "options": ["upgrade"] if tier == "free" else [],
            },
        )
    return period


def start(
    db: Database,
    storage: Storage,
    user_id: uuid.UUID,
    tier: str,
    raw: bytes,
    measured_at: datetime,
    timezone: str,
    now: datetime | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    """`POST /v1/inbody`: returns `(job_id, inbody_id)`."""
    now = now or datetime.now(UTC)
    with db.transaction(user_id) as conn:
        _require_consent(conn, user_id)
    kind, data = sanitise(raw)
    inbody_id, job_id = new_id(), new_id()
    ext = "pdf" if kind == "pdf" else "jpg"
    key = f"u/{user_id}/inbody/{inbody_id}-{uuid.uuid4().hex}.{ext}"
    storage.put(key, data, "application/pdf" if kind == "pdf" else "image/jpeg")
    try:
        with db.transaction(user_id) as conn:
            period = _spend(conn, user_id, tier, now)
            payload = {
                "inbody_id": str(inbody_id),
                "object_key": key,
                "kind": kind,
                "measured_at": measured_at.isoformat(),
                "timezone": timezone,
                "period": period.isoformat(),
                "tier": tier,
            }
            conn.execute(
                QUEUE,
                {"id": job_id, "kind": JOB_KIND, "u": user_id, "max": MAX_ATTEMPTS,
                 "payload": json.dumps(payload)},
            )  # fmt: skip
    except BaseException:
        storage.delete(key)  # nothing points at it
        raise
    return job_id, inbody_id


# ---- the job ----

EXISTS = text("SELECT 1 FROM body.inbody_result WHERE user_id = :u AND id = :id")
RECENT_WEIGHT = text("""
    SELECT weight_kg FROM body.weight_entry
     WHERE user_id = :u AND source <> 'inbody' AND measured_at >= :since
     ORDER BY measured_at DESC LIMIT 1
    """)
INSERT = text(f"""
    INSERT INTO body.inbody_result (user_id, id, measured_at, local_date, source, device_model,
        {", ".join(FIELD_COLUMNS)}, segmental, extraction_model, extraction_confidence,
        raw_extraction, validation_flags, source_object_key)
    VALUES (:u, :id, :measured_at, :local_date, :source, :device_model,
        {", ".join(":" + c for c in FIELD_COLUMNS)}, CAST(:segmental AS jsonb), :model,
        :confidence, CAST(:raw AS jsonb), :flags, :key)
    ON CONFLICT (user_id, id) DO NOTHING
    """)
JOB_RESULT = text("UPDATE ops.job SET result = CAST(:result AS jsonb) WHERE id = :id")


def _confidence(extraction: InBodyExtraction) -> float | None:
    """The share of the numbers read that the model rated clearly legible."""
    fields = [getattr(extraction, name) for name in COLUMNS]
    read = [f for f in fields if f.value is not None]
    return round(sum(f.confidence == "high" for f in read) / len(read), 3) if read else None


@dataclass
class Assessment:
    norm: Normalised
    printed: PrintedDate
    measured_at: datetime
    report: Report


def assess(
    extraction: InBodyExtraction, *, tz: str, fallback_at: datetime, today: date,
    recent_weight_kg: float | None,
) -> Assessment:  # fmt: skip
    """What the job makes of a sheet the model read: the columns, the test time, I1-I10.

    Pure, so the AI-8 evaluation (`scripts/eval_inbody.py`) scores exactly what users get."""
    norm = normalise(extraction)
    printed = read_printed(extraction.test_datetime, tz)
    measured_at = printed.at or fallback_at
    report = check(
        norm.values,
        low_confidence=norm.low_confidence,
        earlier_flags=norm.flags + ([] if printed.sure else [DATE_FLAG]),
        test_date=measured_at.astimezone(ZoneInfo(tz)).date(),
        today=today,
        recent_weight_kg=recent_weight_kg,
    )
    return Assessment(norm, printed, measured_at, report)


def unreadable(extraction: InBodyExtraction | None) -> bool:
    """The job answers `INBODY_UNREADABLE`: not a report, or no weight read from it."""
    return (
        extraction is None
        or not extraction.is_inbody_report
        or normalise(extraction).values["weight_kg"] is None
    )


def _fail(db: Database, storage: Storage, job: ClaimedJob, reason: tuple[str, str]) -> None:
    user_id = job.user_id
    assert user_id is not None
    with db.transaction() as conn:
        billing.refund_unit(conn, user_id, FEATURE, date.fromisoformat(job.payload["period"]))
    storage.delete(job.payload["object_key"])
    raise JobFailed(*reason)


def run_job(
    db: Database, storage: Storage, model: InBodyModel, job: ClaimedJob,
    now: datetime | None = None,
) -> dict[str, Any]:  # fmt: skip
    now = now or datetime.now(UTC)
    user_id = job.user_id
    assert user_id is not None
    p = job.payload
    inbody_id = uuid.UUID(p["inbody_id"])
    result = {"inbody_id": str(inbody_id)}
    with db.transaction() as conn:
        if conn.execute(EXISTS, {"u": user_id, "id": inbody_id}).first():
            return result  # a retried job: already saved
        recent = conn.execute(
            RECENT_WEIGHT, {"u": user_id, "since": now - timedelta(days=RECENT_WEIGHT_DAYS)}
        ).scalar_one_or_none()

    call = model.extract(p["kind"], storage.get(p["object_key"]))
    with db.transaction() as conn:
        record_usage(
            conn, user_id=user_id, tier=p.get("tier", "free"), feature=FEATURE,
            model=call.model, usage=call.usage, latency_ms=call.latency_ms, outcome=call.outcome,
        )  # fmt: skip
    if call.outcome in ("error", "timeout"):
        if job.attempts < MAX_ATTEMPTS:
            raise RuntimeError(f"inbody extraction {call.outcome}")  # the worker retries
        _fail(db, storage, job, UNAVAILABLE)
    extraction = call.extraction
    if call.outcome == "refusal" or unreadable(extraction):
        _fail(db, storage, job, UNREADABLE)
    assert extraction is not None

    tz = p["timezone"]
    seen = assess(
        extraction,
        tz=tz,
        fallback_at=datetime.fromisoformat(p["measured_at"]),
        today=now.astimezone(ZoneInfo(tz)).date(),
        recent_weight_kg=float(recent) if recent is not None else None,
    )
    norm, printed, measured_at, report = seen.norm, seen.printed, seen.measured_at, seen.report
    raw = {
        "prompt_version": PROMPT_VERSION,
        "extraction": extraction.model_dump(mode="json"),
        "measured_at_from": "sheet" if printed.at else "upload",
        "printed_test_datetime": extraction.test_datetime,
        "notes": report.notes,
        "corrections": {},
    }
    with db.transaction() as conn:
        conn.execute(
            INSERT,
            {
                "u": user_id,
                "id": inbody_id,
                "measured_at": measured_at,
                "local_date": measured_at.astimezone(ZoneInfo(tz)).date(),
                "source": "pdf_extract" if p["kind"] == "pdf" else "photo_extract",
                "device_model": (extraction.device_model or "")[:80] or None,
                **_db_values(report.values),
                "segmental": json.dumps(norm.segmental) if norm.segmental else None,
                "model": call.model,
                "confidence": _confidence(extraction),
                "raw": json.dumps(raw),
                "flags": report.flags,
                "key": p["object_key"],
            },
        )
        conn.execute(JOB_RESULT, {"id": job.id, "result": json.dumps(result)})
    return result


def _db_values(values: dict[str, float | None]) -> dict[str, Any]:
    return {
        c: (int(v) if c in INTEGER_COLUMNS else v) if v is not None else None
        for c, v in values.items()
    }


def handle(ctx: Any, job: ClaimedJob) -> None:
    """`ops.job` handler for `inbody_extract`."""
    from app.body.inbody.extract import ClaudeInBodyModel
    from app.storage import from_settings

    model = ctx.clients.get("inbody_model") or ClaudeInBodyModel()
    storage = ctx.clients.get("storage") or from_settings()
    run_job(ctx.db, storage, model, job)


# ---- reading, correcting and confirming ----

COLUMNS_SQL = (
    "id, measured_at, local_date, source, device_model, "
    + ", ".join(FIELD_COLUMNS)
    + ", segmental, raw_extraction, validation_flags, confirmed_at, keep_source, row_version"
)
ONE = text(f"SELECT {COLUMNS_SQL} FROM body.inbody_result WHERE user_id = :u AND id = :id")
ONE_FOR_UPDATE = text(
    f"SELECT {COLUMNS_SQL} FROM body.inbody_result WHERE user_id = :u AND id = :id FOR UPDATE"
)


@lru_cache(maxsize=1)
def explainers() -> dict[str, str]:
    data = yaml.safe_load(EXPLAINERS.read_text())
    return {k: " ".join(str(v).split()) for k, v in data["fields"].items()}


def _values(row: Any) -> dict[str, float | None]:
    return {
        c: float(getattr(row, c)) if getattr(row, c) is not None else None for c in FIELD_COLUMNS
    }


def _extracted(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """What the model read, as printed: shown next to a field the user has to review."""
    out = {}
    for name, (column, _) in COLUMNS.items():
        f = raw["extraction"].get(name) or {}
        if f.get("value") is not None:
            out[column] = {"value": f["value"], "unit": f.get("unit"),
                           "confidence": f.get("confidence")}  # fmt: skip
    return out


def reading_out(row: Any) -> dict[str, Any]:
    flags = list(row.validation_flags)
    return {
        "id": row.id,
        "measured_at": row.measured_at,
        "local_date": row.local_date,
        "source": row.source,
        "device_model": row.device_model,
        "values": _values(row),
        "segmental": row.segmental,
        "extracted": _extracted(row.raw_extraction) if row.raw_extraction else {},
        "corrected_fields": sorted((row.raw_extraction or {}).get("corrections", {})),
        "validation_flags": flags,
        "fields_needing_review": review_fields(flags),
        "weight_mismatch": any(f.startswith("I9:") for f in flags),
        "notes": (row.raw_extraction or {}).get("notes", []),
        "confirmed": row.confirmed_at is not None,
        "confirmed_at": row.confirmed_at,
        "keep_source": row.keep_source,
        "row_version": row.row_version,
        "explainers": explainers(),
    }


def get(conn: Connection, user_id: uuid.UUID, inbody_id: uuid.UUID) -> dict[str, Any]:
    row = conn.execute(ONE, {"u": user_id, "id": inbody_id}).one_or_none()
    if row is None:
        raise ApiError("NOT_FOUND", details={"inbody_id": str(inbody_id)})
    return reading_out(row)


def _locked(conn: Connection, user_id: uuid.UUID, inbody_id: uuid.UUID, version: int | None) -> Any:
    row = conn.execute(ONE_FOR_UPDATE, {"u": user_id, "id": inbody_id}).one_or_none()
    if row is None:
        raise ApiError("NOT_FOUND", details={"inbody_id": str(inbody_id)})
    if version is not None and row.row_version != version and row.confirmed_at is None:
        raise ApiError("VERSION_CONFLICT", details={"current": _jsonable(reading_out(row))})
    return row


def _jsonable(out: dict[str, Any]) -> dict[str, Any]:
    back: dict[str, Any] = json.loads(json.dumps(out, default=str))
    return back


UPDATE_VALUES = text(f"""
    UPDATE body.inbody_result SET {", ".join(f"{c} = :{c}" for c in FIELD_COLUMNS)},
           measured_at = :measured_at, local_date = :local_date,
           raw_extraction = CAST(:raw AS jsonb), validation_flags = :flags,
           row_version = row_version + 1
     WHERE user_id = :u AND id = :id
    """)


def _recheck(
    conn: Connection, user_id: uuid.UUID, row: Any, values: dict[str, float | None],
    corrected: set[str], now: datetime, measured_at: datetime,
) -> Report:  # fmt: skip
    """The rules again over the current values; a corrected field loses its reading flags.

    The test date and today are read in the same zone (the profile's), so a reading taken just
    after midnight isn't "in the future" for a profile behind the upload's zone (I8)."""
    raw = row.raw_extraction
    norm = normalise(InBodyExtraction.model_validate(raw["extraction"]))
    earlier = [f for f in norm.flags if f.split(":", 1)[1] not in corrected]
    if DATE_FLAG in row.validation_flags and "measured_at" not in corrected:
        earlier.append(DATE_FLAG)
    tz = conn.execute(USER, {"u": user_id}).one().timezone
    recent = conn.execute(
        RECENT_WEIGHT, {"u": user_id, "since": now - timedelta(days=RECENT_WEIGHT_DAYS)}
    ).scalar_one_or_none()
    return check(
        values,
        low_confidence=norm.low_confidence - corrected,
        earlier_flags=earlier,
        test_date=measured_at.astimezone(ZoneInfo(tz)).date(),
        today=local_today(tz, now),
        recent_weight_kg=float(recent) if recent is not None else None,
    )


def correct(
    conn: Connection, user_id: uuid.UUID, inbody_id: uuid.UUID, version: int,
    changes: dict[str, float | None], now: datetime | None = None,
    measured_at: datetime | None = None,
) -> dict[str, Any]:  # fmt: skip
    """`PATCH /v1/inbody/{id}`: the user's corrections (values, the test date) before confirming."""
    now = now or datetime.now(UTC)
    row = _locked(conn, user_id, inbody_id, version)
    if row.confirmed_at is not None:
        raise ApiError("INBODY_ALREADY_CONFIRMED")
    problems = []
    if measured_at is not None and measured_at > now:
        problems.append({"field": "measured_at", "issue": "not in the future"})
    for column, value in changes.items():
        if value is None:
            if column == "weight_kg":
                problems.append({"field": column, "issue": "required"})
            continue
        lo, hi = DB_RANGES[column]
        if not lo <= value <= hi:
            problems.append({"field": column, "issue": f"between {lo} and {hi}"})
    values = {**_values(row), **changes}
    w, lean, fat = values["weight_kg"], values["lean_body_mass_kg"], values["body_fat_mass_kg"]
    if w is not None and lean is not None and fat is not None and abs(lean + fat - w) > 0.5:
        issue = "lean mass + fat mass must be within 0.5 kg of the weight"
        problems.append({"field": "lean_body_mass_kg", "issue": issue})
    if w is not None and fat is not None and fat >= w:
        problems.append({"field": "body_fat_mass_kg", "issue": "below the weight"})
    if problems:
        raise ApiError("VALIDATION_ERROR", details={"fields": problems})
    raw = dict(row.raw_extraction)
    raw["corrections"] = {**raw.get("corrections", {}), **changes}
    when, local_date = row.measured_at, row.local_date
    if measured_at is not None:
        tz = conn.execute(USER, {"u": user_id}).one().timezone
        when, local_date = measured_at, measured_at.astimezone(ZoneInfo(tz)).date()
        raw["corrections"]["measured_at"] = measured_at.isoformat()
    report = _recheck(conn, user_id, row, values, set(raw["corrections"]), now, when)
    conn.execute(
        UPDATE_VALUES,
        {"u": user_id, "id": inbody_id, **_db_values(report.values), "raw": json.dumps(raw),
         "flags": report.flags, "measured_at": when, "local_date": local_date},
    )  # fmt: skip
    return get(conn, user_id, inbody_id)


CONFIRM = text("""
    UPDATE body.inbody_result SET confirmed_at = :now, keep_source = :keep,
           row_version = row_version + 1
     WHERE user_id = :u AND id = :id
    """)
WEIGHT_ENTRY = text("""
    INSERT INTO body.weight_entry (user_id, id, measured_at, local_date, weight_kg, source)
    VALUES (:u, :id, :measured_at, :local_date, :weight, 'inbody')
    ON CONFLICT (user_id, id) DO NOTHING
    """)


def confirm(
    conn: Connection, user_id: uuid.UUID, inbody_id: uuid.UUID, version: int,
    reviewed: list[str], keep_source: bool, now: datetime | None = None,
) -> dict[str, Any]:  # fmt: skip
    """`POST /v1/inbody/{id}/confirm`: the reading starts to count (prd/02 §5.11)."""
    now = now or datetime.now(UTC)
    row = _locked(conn, user_id, inbody_id, version)
    if row.confirmed_at is not None:
        return {"reading": reading_out(row), "targets": None}  # confirmed already
    missing = sorted(set(review_fields(list(row.validation_flags))) - set(reviewed))
    if missing:
        raise ApiError(
            "CONFIRMATION_REQUIRED",
            details={"confirm_field": "reviewed_fields", "missing": missing},
        )
    conn.execute(CONFIRM, {"u": user_id, "id": inbody_id, "now": now, "keep": keep_source})
    conn.execute(
        WEIGHT_ENTRY,
        {"u": user_id, "id": inbody_id, "measured_at": row.measured_at,
         "local_date": row.local_date, "weight": row.weight_kg},
    )  # fmt: skip
    return {"reading": get(conn, user_id, inbody_id), "targets": recalculate(conn, user_id, now)}


def recalculate(conn: Connection, user_id: uuid.UUID, now: datetime) -> dict[str, Any] | None:
    """Today's target for the active plan, now with the confirmed reading (F15)."""
    plan_id = active_plan_id(conn, user_id)
    if plan_id is None:
        return None
    today = local_today(conn.execute(USER, {"u": user_id}).one().timezone, now)
    try:
        inp = load_input(conn, user_id, today)
    except ApiError:  # PROFILE_REQUIRED: nothing to recompute from yet
        return None
    t = compute_targets(inp)
    conn.execute(
        UPSERT_TARGET,
        {"u": user_id, "day": today, "kcal": t.kcal, "protein": t.protein_g, "carbs": t.carbs_g,
         "fat": t.fat_g, "method": t.method, "plan_id": plan_id,
         "inputs": json.dumps(t.inputs, default=str)},
    )  # fmt: skip
    return {"effective_from": today.isoformat(), "kcal": t.kcal, "method": t.method}


LIST = text(f"""
    SELECT {COLUMNS_SQL} FROM body.inbody_result
     WHERE user_id = :u AND (CAST(:t AS timestamptz) IS NULL OR (measured_at, id) < (:t, :after))
     ORDER BY measured_at DESC, id DESC LIMIT :n
    """)


def page(
    conn: Connection, user_id: uuid.UUID, before: tuple[datetime, uuid.UUID] | None, limit: int
) -> tuple[list[dict[str, Any]], tuple[datetime, uuid.UUID] | None]:
    t, after = before if before else (None, None)
    rows = list(conn.execute(LIST, {"u": user_id, "t": t, "after": after, "n": limit + 1}))
    items = [reading_out(r) for r in rows[:limit]]
    for item in items:
        item.pop("explainers")
    nxt = (rows[limit - 1].measured_at, rows[limit - 1].id) if len(rows) > limit else None
    return items, nxt


DELETE_READING = text("DELETE FROM body.inbody_result WHERE user_id = :u AND id = :id")
DELETE_WEIGHT = text(
    "DELETE FROM body.weight_entry WHERE user_id = :u AND id = :id AND source = 'inbody'"
)


def delete(conn: Connection, user_id: uuid.UUID, inbody_id: uuid.UUID) -> None:
    """The reading and its weight entry; the sheet goes through `trg_inbody_gc`."""
    if conn.execute(DELETE_READING, {"u": user_id, "id": inbody_id}).rowcount == 0:
        raise ApiError("NOT_FOUND", details={"inbody_id": str(inbody_id)})
    conn.execute(DELETE_WEIGHT, {"u": user_id, "id": inbody_id})


# ---- the nightly sweep (B2) ----

SWEEP = text("""
    UPDATE body.inbody_result SET source_object_key = NULL
     WHERE source_object_key IS NOT NULL
       AND ((confirmed_at IS NOT NULL AND NOT keep_source AND confirmed_at < :cutoff)
            OR (confirmed_at IS NULL AND created_at < :cutoff))
    """)


def sweep_sources(conn: Connection, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=settings.inbody_source_keep_days)
    return {"cleared": conn.execute(SWEEP, {"cutoff": cutoff}).rowcount}
