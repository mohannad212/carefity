"""
app/body/checkins/moderation.py
===============================

WHY THIS FILE EXISTS
--------------------
The B6 decision (prd/07 §4.4): the inference service scores the photo with
`Marqo/nsfw-image-detection-384`, and this decides. A photo scoring at or above
`MODERATION_NSFW_MIN` is rejected; a photo with **no score is never stored**: no moderation
means no photo (the route answers 503).

The rule is pinned in `content/body/moderation_v1.yaml` against the model it was set for. When
the inference service reports a different moderation model than the file names, the photo is
refused as unavailable too: a threshold tuned for one model says nothing about another.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.body.checkins.analyzer import AnalyzerUnavailable, BodyAnalysis
from app.config import settings

CONTENT = Path(__file__).resolve().parents[3] / "content" / "body" / "moderation_v1.yaml"
TASK = "body_moderation"


@lru_cache(maxsize=1)
def rules() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(CONTENT.read_text())
    return data


@dataclass(frozen=True)
class Decision:
    rejected: bool
    score: float
    threshold: float


def decide(analysis: BodyAnalysis, threshold: float | None = None) -> Decision:
    if analysis.nsfw is None:
        raise AnalyzerUnavailable("no moderation score")
    model = analysis.models.get(TASK)
    pinned = rules()["model"]
    if model is not None and not model.startswith(pinned):
        raise AnalyzerUnavailable(f"moderation model {model!r} isn't the pinned {pinned!r}")
    limit = settings.moderation_nsfw_min if threshold is None else threshold
    score = min(max(analysis.nsfw, 0.0), 1.0)
    return Decision(score >= limit, score, limit)
