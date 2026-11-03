"""
app/recognition/service.py
==========================

WHY THIS FILE EXISTS
--------------------
`POST /recognitions` (prd/02 §5.5, prd/03 §2) in one place: photo checks, the inference call,
the decision rules, the quota, the Claude fallback, resolution to foods, the recognition events
and, only with consent, keeping the photo. Nothing is logged as a meal here; that happens when
the user saves (`PUT /meals`), which confirms each recognition.

HOW IT WORKS
------------
Never an AI call inside a database transaction (prd/01 §15.3):

1. **No transaction:** check the photo (`quality.py`), then the inference service.
2. **tx1 (ms):** the user's setting, tier and consent; the decision plan (`rules.py`); and, when
   the fallback will run, one `ai_food_scan` unit reserved (`01 §15.2`). No unit left means
   `skipped_reason: "quota"`: **recognition never fails because of a quota.**
3. **No transaction (≤ 6 s):** Claude. A timeout, an error or a refusal refunds the unit; Claude
   saying "not food" when the gate said food keeps it (the call was made) and returns our own
   candidates (`disagreed`). Each outcome is in prd/03 §5.5's table.
4. **Storage, only with `images_train` consent (R12, D19):** the photo re-encoded as JPEG (which
   drops EXIF) under `u/{user}/food/...`.
5. **tx2 (ms):** resolve labels and Claude's items to foods; one `ml.recognition_event` per item;
   the `ops.ai_usage_event`; a `ml.training_sample` candidate when the photo was kept; the
   usage numbers for the response.

**Items:** a region the model accepts or asks about keeps its candidates. With the fallback,
Claude's items replace the regions it looked at (or the whole plate, in whole-plate mode), each
needing confirmation (R3) with no confidence number (R4). A fallback item's portion is its
`area_share` of its region's portion (or of the whole plate's), at the region's scale.
"""

from __future__ import annotations

import io
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from PIL import Image
from sqlalchemy import Connection, text

from app.core.uuid7 import new_id
from app.db.queries import billing
from app.db.queries import identity as identity_q
from app.db.session import Database
from app.recognition import resolve, rules
from app.recognition.fallback_llm import Call, FallbackClient, Hint
from app.recognition.inference_client import InferenceClient
from app.recognition.quality import load_image
from app.storage import Storage

FEATURE = "ai_food_scan"


class RecognitionError(Exception):
    def __init__(self, code: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = details or {}


@dataclass
class Context:
    user_id: uuid.UUID
    tier: str
    allows_fallback: bool
    keeps_images: bool
    images_licence: str | None
    period: Any
    limit: int


@dataclass
class Item:
    segment_no: int
    bbox: list[float]
    candidates: list[dict[str, Any]]
    suggested: dict[str, Any] | None
    llm_suggestion: dict[str, Any] | None
    needs_confirmation: bool
    portion: dict[str, Any]
    cooking_methods: list[str]
    region: dict[str, Any]  # the inference region it came from (top-k, shadow)
    predicted_label: str
    llm: bool = False
    recognition_id: uuid.UUID = field(default_factory=new_id)


USER = text("SELECT ai_food_fallback, quota_timezone FROM identity.app_user WHERE id = :u")
LIMIT = text("""SELECT limit_value FROM billing.plan_limit
                 WHERE tier = :t AND feature = :f AND period = 'day'""")
COUNTER = text("""SELECT used, bonus FROM billing.usage_counter
                   WHERE user_id = :u AND feature = :f AND period_start = :d""")
LABELS = text("SELECT key, display_name FROM ml.label WHERE key = ANY(:keys)")
EVENT = text("""
    INSERT INTO ml.recognition_event (user_id, created_at, id, photo_id, segment_no,
        classifier_version_id, depth_source, gate_food_prob, top_k, llm_used, llm_model,
        predicted_label, portion_point_g, portion_min_g, portion_max_g, portion_method,
        latency_ms, image_object_key)
    VALUES (:u, :at, :id, :photo, :segment, :classifier, :depth, :gate, CAST(:top_k AS jsonb),
            :llm_used, :llm_model, :label, :point, :min, :max, :method, :latency, :image)
    """)
USAGE_EVENT = text("""
    INSERT INTO ops.ai_usage_event (created_at, id, user_id, tier, feature, model, input_tokens,
        cached_input_tokens, cache_write_tokens, output_tokens, cost_micro_usd, latency_ms, outcome)
    VALUES (now(), :id, :u, :tier, 'food_fallback', :model, :input, :cached, :written, :output,
            :cost, :latency, :outcome)
    """)
SAMPLE = text("""
    INSERT INTO ml.training_sample (id, user_id, source, licence, object_key, label_key,
                                    label_status)
    VALUES (:id, :u, 'user_contributed', :licence, :key, :label, :status)
    """)


def _context(conn: Connection, user_id: uuid.UUID, tier: str, now: datetime) -> Context:
    user = conn.execute(USER, {"u": user_id}).one()
    consent = {
        r.purpose: r for r in conn.execute(identity_q.Q24_CONSENTS, {"user_id": user_id})
    }.get("images_train")
    limit = conn.execute(LIMIT, {"t": tier, "f": FEATURE}).scalar_one_or_none() or 0
    return Context(
        user_id=user_id,
        tier=tier,
        allows_fallback=bool(user.ai_food_fallback),
        keeps_images=bool(consent and consent.granted),
        images_licence=(
            f"user consent images_train {consent.document_version}" if consent else None
        ),
        period=now.astimezone(ZoneInfo(user.quota_timezone)).date(),
        limit=int(limit),
    )


def _label_key(name: str, taxonomy: str | None) -> str:
    return name if "/" in name else f"{(taxonomy or 'food101').split('+')[0]}/{name}"


def recognise(
    db: Database,
    storage: Storage,
    inference: InferenceClient,
    fallback: FallbackClient | None,
    user_id: uuid.UUID,
    tier: str,
    raw: bytes,
    capture: dict[str, Any],
    depth_given: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    started = datetime.now().astimezone()
    now = now or started
    image = _checked(raw)
    analysis = inference.analyze(raw, json.dumps(capture))
    if not analysis["is_food"]:
        raise RecognitionError(
            "NO_FOOD_DETECTED", {"food_probability": analysis["gate"]["food_prob"]}
        )
    classifier = analysis["models"]["food_classifier"]
    taxonomy = classifier.get("taxonomy")
    regions = analysis["regions"]

    with db.transaction(user_id) as conn:
        ctx = _context(conn, user_id, tier, now)
        plan = rules.plan(
            [r["top_k"][0]["p"] for r in regions],
            analysis.get("person_detected"),
            ctx.allows_fallback,
            fallback is not None,
        )
        skipped = plan.skipped_reason
        reserved = False
        if plan.run:
            if (
                ctx.limit <= 0
                or billing.use_unit(conn, user_id, FEATURE, ctx.period, ctx.limit) is None
            ):
                skipped = "quota"
            else:
                reserved = True

    call: Call | None = None
    hints = [
        Hint(
            n + 1, _box(regions[i]["bbox"]), [(t["label"], t["p"]) for t in regions[i]["top_k"][:3]]
        )
        for n, i in enumerate(plan.eligible)
    ]
    if reserved:
        assert fallback is not None
        call = fallback.identify(image, hints, plan.mode)
        if call.outcome != "ok":
            skipped = "unavailable"
            with db.transaction(user_id) as conn:
                billing.refund_unit(conn, user_id, FEATURE, ctx.period)
        elif call.result is not None and not call.result.is_food:
            skipped = "disagreed"

    photo_id = uuid.UUID(str(capture["photo_id"]))
    object_key = None
    if ctx.keeps_images:
        object_key = f"u/{user_id}/food/{photo_id}-{uuid.uuid4()}.jpg"
        storage.put(object_key, _reencode(image), "image/jpeg")

    try:
        with db.transaction(user_id) as conn:
            used_llm = call is not None and call.outcome == "ok" and skipped is None
            items = _items(conn, regions, plan, taxonomy, call if used_llm else None)
            _describe_candidates(conn, items)
            created_at = conn.execute(text("SELECT statement_timestamp()")).scalar_one()
            latency = int((datetime.now().astimezone() - started) / timedelta(milliseconds=1))
            for index, item in enumerate(items):
                conn.execute(EVENT, {
                    "u": user_id, "at": created_at, "id": item.recognition_id, "photo": photo_id,
                    "segment": item.segment_no, "classifier": classifier["id"],
                    "depth": "monocular", "gate": analysis["gate"]["food_prob"],
                    "top_k": json.dumps({"model": item.region.get("top_k", []),
                                         "shadow": item.region.get("shadow")}),
                    "llm_used": item.llm, "llm_model": call.model if item.llm and call else None,
                    "label": item.predicted_label, "point": item.portion["point_g"],
                    "min": item.portion["min_g"], "max": item.portion["max_g"],
                    "method": item.portion["method"], "latency": latency,
                    "image": object_key if index == 0 else None,
                })  # fmt: skip
            if call is not None:
                conn.execute(USAGE_EVENT, {
                    "id": new_id(), "u": user_id, "tier": tier, "model": call.model,
                    "input": call.input_tokens, "cached": call.cache_read_tokens,
                    "written": call.cache_write_tokens, "output": call.output_tokens,
                    "cost": call.cost_micro_usd, "latency": call.latency_ms,
                    "outcome": call.outcome,
                })  # fmt: skip
            if object_key is not None and items:
                conn.execute(SAMPLE, {
                    "id": new_id(), "u": user_id, "licence": ctx.images_licence, "key": object_key,
                    "label": items[0].predicted_label,
                    "status": "llm" if items[0].llm else "model",
                })  # fmt: skip
            counter = conn.execute(
                COUNTER, {"u": user_id, "f": FEATURE, "d": ctx.period}
            ).one_or_none()
    except Exception:
        if object_key is not None:
            storage.delete(object_key)  # nothing points at it; don't leave an orphan
        raise

    return {
        "photo_id": str(photo_id),
        "depth_source": "monocular",
        "warnings": ["depth_ignored"] if depth_given else [],
        "items": [_item_out(i) for i in items],
        "fallback": {"used": call is not None and call.outcome == "ok" and skipped is None,
                     "skipped_reason": skipped},  # fmt: skip
        "usage": {
            "feature": FEATURE,
            "used": counter.used if counter else 0,
            "limit": ctx.limit if tier == "free" else None,
            "bonus": counter.bonus if counter else 0,
        },
    }


def _box(bbox: list[float]) -> tuple[float, float, float, float]:
    x, y, w, h = bbox
    return (x, y, w, h)


def _checked(raw: bytes) -> Image.Image:
    from app.recognition.quality import ImageRejected

    try:
        return load_image(raw)
    except ImageRejected as rejected:
        raise RecognitionError(rejected.code, rejected.details) from None


def _reencode(image: Image.Image) -> bytes:
    """JPEG at quality 85 from decoded pixels: no EXIF, no GPS, no camera serial (prd/02 §11)."""
    out = io.BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=85)
    return out.getvalue()


def _scaled(portion: dict[str, Any], share: float) -> dict[str, Any]:
    return {
        "point_g": round(portion["point_g"] * share, 1),
        "min_g": round(portion["min_g"] * share, 1),
        "max_g": round(portion["max_g"] * share, 1),
        "method": portion["method"],
    }


def _union(regions: list[dict[str, Any]]) -> list[float]:
    x0 = min(r["bbox"][0] for r in regions)
    y0 = min(r["bbox"][1] for r in regions)
    x1 = max(r["bbox"][0] + r["bbox"][2] for r in regions)
    y1 = max(r["bbox"][1] + r["bbox"][3] for r in regions)
    return [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)]


def _model_item(conn: Connection, segment: int, region: dict[str, Any], verdict: str,
                taxonomy: str | None) -> Item:  # fmt: skip
    top = region["top_k"]
    label = _label_key(top[0]["label"], taxonomy)
    resolved = resolve.for_label(conn, label)
    suggested = None
    if verdict != "unknown" and resolved.food is not None:
        suggested = {"food_id": str(resolved.food.id), "display_name": resolved.food.name,
                     "cooking_method": resolved.cooking_method}  # fmt: skip
    return Item(
        segment_no=segment,
        bbox=region["bbox"],
        candidates=[
            {"label": _label_key(t["label"], taxonomy), "confidence": t["p"], "source": "model"}
            for t in top[:3]
        ],
        suggested=suggested,
        llm_suggestion=None,
        needs_confirmation=verdict != "accept",
        portion={k: region["portion"][k] for k in ("point_g", "min_g", "max_g", "method")},
        cooking_methods=resolved.cooking_methods if len(resolved.cooking_methods) > 1 else [],
        region=region,
        predicted_label=label,
    )


def _items(conn: Connection, regions: list[dict[str, Any]], plan: rules.Plan,
           taxonomy: str | None, call: Call | None) -> list[Item]:  # fmt: skip
    if call is None or call.result is None:
        return [_model_item(conn, i, r, plan.verdicts[i], taxonomy) for i, r in enumerate(regions)]
    result = call.result
    whole = {"point_g": sum(r["portion"]["point_g"] for r in regions),
             "min_g": sum(r["portion"]["min_g"] for r in regions),
             "max_g": sum(r["portion"]["max_g"] for r in regions),
             "method": regions[0]["portion"]["method"]}  # fmt: skip
    largest = max(regions, key=lambda r: r["area_px"])
    items: list[Item] = []
    if plan.mode == "regions":
        replaced = set(plan.eligible)
        for i, region in enumerate(regions):
            if i not in replaced:
                items.append(_model_item(conn, len(items), region, plan.verdicts[i], taxonomy))
    by_number = {n + 1: i for n, i in enumerate(plan.eligible)}
    for llm_item in result.items:
        index = (
            by_number.get(llm_item.region)
            if plan.mode == "regions" and llm_item.region is not None
            else None
        )
        region = regions[index] if index is not None else largest
        portion = _scaled(region["portion"] if index is not None else whole, llm_item.area_share)
        resolved = resolve.resolve_item(conn, llm_item)
        food = resolved.food
        items.append(
            Item(
                segment_no=len(items),
                bbox=region["bbox"] if index is not None else _union(regions),
                candidates=[
                    {"label": _label_key(t["label"], taxonomy), "confidence": t["p"],
                     "source": "model"} for t in region["top_k"][:3]
                ] if index is not None else [],  # fmt: skip
                suggested=None if food is None else {
                    "food_id": str(food.id), "display_name": llm_item.display_name,
                    "cooking_method": resolved.cooking_method},  # fmt: skip
                llm_suggestion={
                    "display_name": llm_item.display_name,
                    "food_id": None if food is None else str(food.id),
                    "source": "llm",
                    "certainty": llm_item.certainty,
                    "search_terms": llm_item.search_terms,
                },
                needs_confirmation=True,  # R3: the fallback's answer always waits for the user
                portion=portion,
                cooking_methods=(
                    resolved.cooking_methods if len(resolved.cooking_methods) > 1 else []
                ),
                region=region,
                predicted_label=resolved.label_key,
                llm=True,
            )
        )
    return items


def _describe_candidates(conn: Connection, items: list[Item]) -> None:
    keys = {c["label"] for i in items for c in i.candidates}
    names: dict[str, str] = (
        {key: name for key, name in conn.execute(LABELS, {"keys": list(keys)})} if keys else {}
    )
    for item in items:
        for candidate in item.candidates:
            candidate["display_name"] = names.get(
                candidate["label"], candidate["label"].split("/")[-1].replace("_", " ").capitalize()
            )


def _item_out(item: Item) -> dict[str, Any]:
    return {
        "recognition_id": str(item.recognition_id),
        "segment_no": item.segment_no,
        "bbox": item.bbox,
        "candidates": item.candidates,
        "llm_suggestion": item.llm_suggestion,
        "suggested": item.suggested,
        "needs_confirmation": item.needs_confirmation,
        "portion": item.portion,
        "cooking_methods": item.cooking_methods,
    }
