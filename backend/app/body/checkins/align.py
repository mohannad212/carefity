"""
app/body/checkins/align.py
==========================

WHY THIS FILE EXISTS
--------------------
Two check-ins only compare well when the person is the same size and in the same place in
both (prd/07 §4.7, FR-B5): a photo taken a step closer would otherwise look like change. The
server works out a crop for each photo from the landmarks it measured; the app applies it.

HOW IT WORKS
------------
For each photo, from its stored landmarks (normalised) and its pixel size:
- **height** = nose to mid-ankle, in pixels;
- **centre** = the mid-hip point;
- **the crop** is `height / PERSON_SHARE` tall (the person fills 75 % of it) and
  `ASPECT` × that wide, centred on the mid-hip.

Scaled to any common output height, both crops then show the person at exactly the same
height and the hips at the same point (FR-B5's "within 3 %" is met by construction; the test
checks it). A crop can reach past the photo's edge when the person stood near it: the box is
returned as is (normalised, so below 0 or above 1) with `padded: true`, and the app fills the
margin, rather than cropping the two photos differently.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

ASPECT = 3 / 4  # width / height of every crop, so the two sit side by side or overlaid
PERSON_SHARE = 0.75
NOSE, L_HIP, R_HIP, L_ANK, R_ANK = 0, 23, 24, 27, 28


def crop(landmarks: Sequence[Sequence[float]], width: int, height: int) -> dict[str, Any] | None:
    """The crop box (normalised to the photo) for one photo, or None without landmarks."""
    if not landmarks or len(landmarks) < 33:
        return None
    nose_y = landmarks[NOSE][1] * height
    ankle_y = (landmarks[L_ANK][1] + landmarks[R_ANK][1]) / 2 * height
    person = ankle_y - nose_y
    if person <= 0:
        return None
    cx = (landmarks[L_HIP][0] + landmarks[R_HIP][0]) / 2 * width
    cy = (landmarks[L_HIP][1] + landmarks[R_HIP][1]) / 2 * height
    box_h = person / PERSON_SHARE
    box_w = box_h * ASPECT
    box = (
        (cx - box_w / 2) / width,
        (cy - box_h / 2) / height,
        (cx + box_w / 2) / width,
        (cy + box_h / 2) / height,
    )
    return {
        "box": [round(v, 4) for v in box],
        "padded": box[0] < 0 or box[1] < 0 or box[2] > 1 or box[3] > 1,
    }


def pair(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, Any] | None:
    """The alignment for one view of two check-ins (photo dicts with landmarks and size)."""
    if a is None or b is None:
        return None
    from_crop = crop(a.get("landmarks") or [], a["width"], a["height"])
    to_crop = crop(b.get("landmarks") or [], b["width"], b["height"])
    if from_crop is None or to_crop is None:
        return None
    return {"aspect": round(ASPECT, 4), "from": from_crop, "to": to_crop}
