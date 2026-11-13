"""
app/body/checkins/analyzer.py
=============================

WHY THIS FILE EXISTS
--------------------
The three models a check-in photo needs (MediaPipe Pose Landmarker, MediaPipe Face Detector
and the B6 moderation classifier) run in the inference service, where torch lives (prd/11
§4), not in the API image. This is the API's side of that call, behind `BodyAnalyzer`, so the
tests and a local run without the models use a stub.

HOW IT WORKS
------------
- **`InferenceBodyAnalyzer`:** `POST /internal/v1/body/analyze` (the shared secret, like
  recognition), multipart `image` (already EXIF-free and at 2,048 px) and `view`. Anything but
  a well-formed `200` is `AnalyzerUnavailable`, which the route answers with `503`: a photo
  is never stored without passing moderation (B6).
- **The answer:** up to 2 poses of 33 landmarks (`x`, `y` normalised to the image, and
  `visibility`), the face boxes (normalised), the moderation score (0-1) and the model
  versions that produced them.
- **`StubBodyAnalyzer`:** a standing person in the right pose for the view, no face box, a
  score of 0. For local runs only: production refuses to start with it (`from_settings`).
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx
from PIL import Image

from app.config import settings

View = Literal["front", "side", "back"]
VIEWS: tuple[View, ...] = ("front", "side", "back")
LANDMARKS = 33
Box = tuple[float, float, float, float]  # x0, y0, x1, y1, normalised


class AnalyzerUnavailable(Exception):
    """The models couldn't look at the photo, so it can't be checked or stored."""


class StubAnalyzerInProduction(RuntimeError):
    """Production refuses to store photos nothing has moderated (prd/07 §4.4)."""


@dataclass(frozen=True)
class Landmark:
    x: float
    y: float
    visibility: float


Pose = list[Landmark]


@dataclass(frozen=True)
class BodyAnalysis:
    poses: list[Pose]
    faces: list[Box]
    nsfw: float | None
    models: dict[str, str] = field(default_factory=dict)


class BodyAnalyzer(Protocol):
    def analyze(self, jpeg: bytes, view: View) -> BodyAnalysis: ...


def parse(body: Any) -> BodyAnalysis:
    """The inference service's JSON -> `BodyAnalysis`; anything malformed is unavailable."""
    try:
        poses = [
            [Landmark(float(x), float(y), float(v)) for x, y, v in pose["landmarks"]]
            for pose in body["poses"]
        ]
        if any(len(p) != LANDMARKS for p in poses):
            raise ValueError("a pose without 33 landmarks")
        faces: list[Box] = [
            (float(b[0]), float(b[1]), float(b[2]), float(b[3])) for b in body["faces"]
        ]
        nsfw = body["nsfw"]
        score = None if nsfw is None else float(nsfw)
        models = {str(k): str(v) for k, v in (body.get("models") or {}).items()}
    except (KeyError, TypeError, ValueError) as exc:
        raise AnalyzerUnavailable(f"malformed analysis: {exc}") from exc
    return BodyAnalysis(poses, faces, score, models)


class InferenceBodyAnalyzer:
    def __init__(self, http: httpx.Client, base_url: str | None = None) -> None:
        self.http = http
        self.base_url = (base_url or settings.inference_url).rstrip("/")

    def analyze(self, jpeg: bytes, view: View) -> BodyAnalysis:
        try:
            response = self.http.post(
                f"{self.base_url}/internal/v1/body/analyze",
                files={"image": ("photo.jpg", jpeg, "image/jpeg")},
                data={"view": view},
                headers={"X-Internal-Auth": settings.inference_secret},
                timeout=settings.inference_timeout_s,
            )
        except httpx.HTTPError as exc:
            raise AnalyzerUnavailable(str(exc)) from exc
        if response.status_code != 200:
            raise AnalyzerUnavailable(f"HTTP {response.status_code}")
        try:
            body = response.json()
        except json.JSONDecodeError as exc:
            raise AnalyzerUnavailable("not JSON") from exc
        return parse(body)


# ---- a standing person, for the stub and the tests -----------------------------------------
# MediaPipe's indices: 0 nose, 1-6 eyes, 7-8 ears, 9-10 mouth, 11-12 shoulders, 13-14 elbows,
# 15-16 wrists, 17-22 hands, 23-24 hips, 25-26 knees, 27-28 ankles, 29-32 feet. "Left" is the
# person's left: on the image's right when they face the camera.

_FRONT: dict[int, tuple[float, float]] = {
    0: (0.50, 0.15), 1: (0.51, 0.14), 2: (0.515, 0.14), 3: (0.52, 0.14), 4: (0.49, 0.14),
    5: (0.485, 0.14), 6: (0.48, 0.14), 7: (0.53, 0.15), 8: (0.47, 0.15), 9: (0.51, 0.17),
    10: (0.49, 0.17), 11: (0.58, 0.25), 12: (0.42, 0.25), 13: (0.63, 0.38), 14: (0.37, 0.38),
    15: (0.66, 0.50), 16: (0.34, 0.50), 17: (0.67, 0.52), 18: (0.33, 0.52), 19: (0.67, 0.53),
    20: (0.33, 0.53), 21: (0.66, 0.52), 22: (0.34, 0.52), 23: (0.55, 0.50), 24: (0.45, 0.50),
    25: (0.555, 0.69), 26: (0.445, 0.69), 27: (0.56, 0.88), 28: (0.44, 0.88), 29: (0.56, 0.89),
    30: (0.44, 0.89), 31: (0.57, 0.90), 32: (0.43, 0.90),
}  # fmt: skip


def standing_pose(view: View) -> Pose:
    """A person 2.5 m away in the guided pose for `view`, every landmark visible."""
    if view == "front":
        return [Landmark(x, y, 0.95) for _, (x, y) in sorted(_FRONT.items())]
    if view == "back":  # mirrored: the person's left is on the image's left; the face hidden
        return [
            Landmark(1 - x, y, 0.1 if i <= 10 else 0.95) for i, (x, y) in sorted(_FRONT.items())
        ]
    # side, facing the image's left: the shoulders, hips, knees and ankles overlap, the arms
    # hang slightly forward of the torso
    pose = []
    for i, (x, y) in sorted(_FRONT.items()):
        if i <= 10:
            x = 0.44 + (x - 0.5) * 0.3
        elif i in (13, 14):
            x = 0.48
        elif 15 <= i <= 22:
            x = 0.46
        else:
            x = 0.5 + (x - 0.5) * 0.12
        pose.append(Landmark(x, y, 0.95))
    return pose


STUB_ASPECT = 3 / 4  # the frame `standing_pose` is drawn for (width / height)


def fit_pose(pose: Pose, width: int, height: int) -> Pose:
    """`pose` moved into a `width` x `height` frame keeping its 3:4 geometry in pixels.

    The pose rules measure angles in pixels, so the same normalised pose in a narrow photo has
    steeper arms and closer feet; scaling x around the centre keeps every angle as drawn.
    """
    k = STUB_ASPECT / (width / height) if width > 0 and height > 0 else 1.0
    return [Landmark(min(max(0.5 + (p.x - 0.5) * k, 0.0), 1.0), p.y, p.visibility) for p in pose]


class StubBodyAnalyzer:
    """Accepts every photo: a standing person in the right pose, no face box, score 0."""

    def analyze(self, jpeg: bytes, view: View) -> BodyAnalysis:
        with Image.open(io.BytesIO(jpeg)) as image:  # the header only: the photo's shape
            width, height = image.size
        pose = fit_pose(standing_pose(view), width, height)
        return BodyAnalysis([pose], [], 0.0, {"stub": "stub"})


def from_settings(http: httpx.Client | None = None) -> BodyAnalyzer:
    if settings.body_analyzer == "stub":
        if settings.app_env == "production":
            raise StubAnalyzerInProduction(
                "production refuses the stub body analyzer: no photo is stored unmoderated "
                "(prd/07 §4.4); set BODY_ANALYZER=inference"
            )
        return StubBodyAnalyzer()
    return InferenceBodyAnalyzer(http or httpx.Client())
