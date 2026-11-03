"""
app/recognition/rules.py
========================

WHY THIS FILE EXISTS
--------------------
When is our own model sure enough, and when does a photo go to the Claude fallback (prd/03
§3.5)? This is the one place that decides, as plain functions with no I/O, so the decision
table can be tested exhaustively (FR-N2). Thresholds live in settings and change only with
evidence.

HOW IT WORKS
------------
For each region, with calibrated `p1` (top-1):

| `p1`              | Result                                                  |
|-------------------|---------------------------------------------------------|
| ≥ 0.60            | **accept** top-1, no confirmation needed                |
| 0.25 – 0.60       | **ask**: top-3 with confirmation; eligible for fallback |
| < 0.25            | **unknown**: eligible for fallback                      |

The fallback runs **once per photo** when at least one region is eligible and nothing stops
it, checked in this order, each with its `skipped_reason`:
`disabled` (the server switch, the feature flag, or the user's setting) → `person_in_photo`
(a person was detected, or the check couldn't run: such a photo is never sent, §5.6) →
`unavailable` (no API key configured) → `quota` (decided later, when a unit is reserved).

With 3 or more regions and at least 2 eligible, the fallback describes the **whole plate**;
otherwise it identifies each numbered region.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.config import settings

Verdict = Literal["accept", "ask", "unknown"]


def verdict(p1: float) -> Verdict:
    if p1 >= settings.confidence_threshold:
        return "accept"
    if p1 >= settings.no_food_confidence_floor:
        return "ask"
    return "unknown"


@dataclass(frozen=True)
class Plan:
    verdicts: list[Verdict]
    eligible: list[int]  # region indexes the fallback would look at
    run: bool
    skipped_reason: str | None
    mode: Literal["regions", "whole_plate"]


def plan(
    top1: list[float],
    person_detected: bool | None,
    user_allows: bool,
    has_client: bool,
) -> Plan:
    verdicts = [verdict(p) for p in top1]
    eligible = [i for i, v in enumerate(verdicts) if v != "accept"]
    mode: Literal["regions", "whole_plate"] = (
        "whole_plate"
        if len(top1) >= settings.mixed_plate_min_regions and len(eligible) >= 2
        else "regions"
    )
    if not eligible:
        return Plan(verdicts, eligible, False, None, mode)
    reason = None
    if not (
        settings.llm_fallback_enabled and settings.feature_recognition_fallback and user_allows
    ):
        reason = "disabled"
    elif person_detected is not False:
        reason = "person_in_photo"
    elif not has_client:
        reason = "unavailable"
    return Plan(verdicts, eligible, reason is None, reason, mode)
