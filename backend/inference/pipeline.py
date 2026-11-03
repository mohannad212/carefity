"""
inference/pipeline.py
=====================

WHY THIS FILE EXISTS
--------------------
One photo in, everything the API needs to decide out (prd/03 §2): is it food, where are the
foods, what each one probably is, how much of it there is, and whether a person is in the
picture. The API applies the decision rules (§3.5) and owns the fallback; this side only
measures.

HOW IT WORKS
------------
1. **Gate:** the ImageNet MobileNetV3's food and dining probability (GP2's open-set gate).
   Below `FOOD_GATE_MIN_PROB` the answer stops at `is_food: false`.
2. **One COCO detection pass,** shared by the cutlery reference (portion) and the person check:
   a person scored 0.5 or more means the photo must never go to the fallback (prd/03 §5.6).
3. **Segment, then split** into food regions (`regions.py`). An empty mask falls back to the
   portion estimator's classical segmentation, as in GP2.
4. **Classify** every region crop, plus the whole photo under the one-piece check, in one batch,
   with the model's temperature (R9). For a one-piece plate the more confident of the two
   answers is kept.
5. **Portion** for each region at one shared scale, with its top label's shape prior; the area
   in cm² is returned too, so the API can re-portion a fallback item.
6. **Shadow:** on `shadow_share` of photos a shadowed candidate classifies the same crops; its
   answer is returned for logging only (prd/03 §10.3).
"""

from __future__ import annotations

import random
import time
from typing import Any

import numpy as np
from PIL import Image

from app.config import settings
from inference import regions as region_split
from inference.ml.portion import PortionEstimator
from inference.ml.portion.reference_detector import (
    CardReferenceDetector,
    CocoReferenceDetector,
    CompositeReferenceDetector,
)
from inference.registry import ModelSet

PERSON_MIN_SCORE = 0.5


def _crop(image: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    return image.crop(box)


def analyze(
    models: ModelSet, image: Image.Image, rng: random.Random | None = None
) -> dict[str, Any]:
    started = time.perf_counter()
    rng = rng or random.Random()
    versions = {
        task: {"id": str(v.id), "version": v.version, "taxonomy": v.taxonomy}
        for task, v in models.versions.items()
    }
    out: dict[str, Any] = {
        "models": versions,
        "image": {"width": image.width, "height": image.height},
    }

    verdict = models.gate.inspect(image) if models.gate is not None else None
    food_prob = verdict.food_probability if verdict is not None else 1.0
    out["gate"] = {
        "food_prob": food_prob,
        "top_label": verdict.top_label if verdict is not None else None,
    }
    out["is_food"] = food_prob >= settings.food_gate_min_prob
    if not out["is_food"]:
        out.update(regions=[], person_detected=None, latency_ms=_ms(started))
        return out

    detections = models.detect_fn(image) if models.detect_fn is not None else None
    out["person_detected"] = (
        None
        if detections is None
        else any(label == "person" and score >= PERSON_MIN_SCORE for label, score, _ in detections)
    )

    estimator = PortionEstimator(
        container_model=models.container,
        reference_detector=reference_detector(detections),
        segmenter=models.segmenter,
    )
    mask = estimator._segment(image)  # trained segmenter, else GP2's classical fallbacks
    split = region_split.split(mask)
    regions = split.regions or [_whole_region(image)]

    assert models.classifier is not None
    crops = [_crop(image, r.crop) for r in regions]
    if split.whole_image:
        crops.append(image)
    answers = models.classifier.topk_batch(crops)
    if split.whole_image and answers[-1][0][1] > answers[0][0][1]:
        answers[0] = answers[-1]
    shadow = None
    if models.shadow is not None and rng.random() < settings.shadow_share:
        shadow = models.shadow.topk_batch(crops[: len(regions)])

    labelled = [(answers[i][0][0], r.mask) for i, r in enumerate(regions)]
    portions = estimator.estimate_regions(
        image, labelled, split.food_mask if split.regions else regions[0].mask
    )
    out["regions"] = []
    for i, region in enumerate(regions):
        portion, area_cm2 = portions[i]
        out["regions"].append(
            {
                "segment_no": region.segment_no,
                "bbox": [round(v, 4) for v in region.bbox],
                "area_px": region.area_px,
                "area_share": region.area_share,
                "area_cm2": round(area_cm2, 2),
                "top_k": [{"label": label, "p": p} for label, p in answers[i]],
                "portion": {
                    "point_g": portion.point_g,
                    "min_g": portion.min_g,
                    "max_g": portion.max_g,
                    "method": portion.method,
                    "reference": portion.reference,
                },
                "shadow": (
                    None
                    if shadow is None or models.shadow is None
                    else {
                        "version_id": str(models.shadow.version.id),
                        "top_k": [{"label": label, "p": p} for label, p in shadow[i]],
                    }
                ),
            }
        )
    out["whole_image_checked"] = split.whole_image
    out["latency_ms"] = _ms(started)
    return out


def reference_detector(detections: list[Any] | None) -> Any:
    """The card detector (portion M1, exact 85.60 mm) before cutlery from this photo's single
    COCO pass, so the detector never runs twice."""
    found: list[Any] = []
    if settings.card_reference_enabled:
        found.append(
            CardReferenceDetector(
                ratio_tol=settings.card_ratio_tol, min_long_px=settings.card_min_long_px
            )
        )
    if detections is not None and settings.reference_detector_enabled:
        found.append(
            CocoReferenceDetector(
                lambda _image: detections, score_threshold=settings.reference_score_threshold
            )
        )
    if not found:
        return None
    return found[0] if len(found) == 1 else CompositeReferenceDetector(found)


def _whole_region(image: Image.Image) -> region_split.Region:
    mask = np.ones((image.height, image.width), dtype=bool)
    side = min(image.width, image.height)
    left, top = (image.width - side) // 2, (image.height - side) // 2
    return region_split.Region(0, mask, (0.0, 0.0, 1.0, 1.0), (left, top, left + side, top + side),
                               int(mask.sum()), 1.0)  # fmt: skip


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
