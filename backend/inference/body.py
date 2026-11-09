"""
inference/body.py
=================

WHY THIS FILE EXISTS
--------------------
The models a body check-in photo needs (prd/07 §4.3-§4.5): the server pose check (B5), face
detection for the blur (B7) and moderation (B6, amended: no AWS). They run here, where torch
lives, and only measure; the API decides (`app/body/checkins/`). Nothing is kept: the image is
in memory for the length of the call.

HOW IT WORKS
------------
- **Pose:** MediaPipe Pose Landmarker, the "full" model, image mode, up to **2 poses** (so a
  second person is seen, not ignored). 33 landmarks each: `x`, `y` normalised, `visibility`.
- **Faces:** MediaPipe Face Detector, the full-range model (faces 2-3 m away), boxes normalised.
- **Moderation:** `Marqo/nsfw-image-detection-384` through `timm`, used as published: resized
  to 384 × 384 with the model's own mean and std, softmax, the probability of its `NSFW` label.
- Each comes from its registry row (`ml.model_version`, tasks `body_pose`, `face_detector`,
  `body_moderation`), checked against its sha256 before it's built (`registry.py`).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

MAX_POSES = 2
BODY_TASKS = ("body_pose", "face_detector", "body_moderation")


@dataclass
class PoseModel:
    landmarker: Any
    lock: threading.Lock  # a MediaPipe task isn't safe to call from two threads at once

    def poses(self, image: Image.Image) -> list[list[list[float]]]:
        import mediapipe as mp

        frame = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.asarray(image.convert("RGB")))
        with self.lock:
            result = self.landmarker.detect(frame)
        return [
            [[float(p.x), float(p.y), float(p.visibility or 0.0)] for p in pose]
            for pose in result.pose_landmarks
        ]


@dataclass
class FaceModel:
    detector: Any
    lock: threading.Lock

    def faces(self, image: Image.Image) -> list[list[float]]:
        import mediapipe as mp

        w, h = image.size
        frame = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.asarray(image.convert("RGB")))
        with self.lock:
            result = self.detector.detect(frame)
        boxes = []
        for d in result.detections:
            b = d.bounding_box  # pixels
            boxes.append([b.origin_x / w, b.origin_y / h, (b.origin_x + b.width) / w,
                          (b.origin_y + b.height) / h])  # fmt: skip
        return boxes


@dataclass
class ModerationModel:
    module: Any
    transform: Any
    nsfw_index: int

    def score(self, image: Image.Image) -> float:
        import torch

        with torch.inference_mode():
            batch = self.transform(image.convert("RGB")).unsqueeze(0)
            probs = torch.softmax(self.module(batch), dim=1)[0]
        return round(float(probs[self.nsfw_index]), 6)


def pose_model(path: Path) -> PoseModel:
    from mediapipe.tasks.python import BaseOptions, vision

    options = vision.PoseLandmarkerOptions(
        base_options=BaseOptions(model_asset_buffer=path.read_bytes()),
        running_mode=vision.RunningMode.IMAGE,
        num_poses=MAX_POSES,
    )
    return PoseModel(vision.PoseLandmarker.create_from_options(options), threading.Lock())


def face_model(path: Path) -> FaceModel:
    from mediapipe.tasks.python import BaseOptions, vision

    options = vision.FaceDetectorOptions(
        base_options=BaseOptions(model_asset_buffer=path.read_bytes()),
        running_mode=vision.RunningMode.IMAGE,
    )
    return FaceModel(vision.FaceDetector.create_from_options(options), threading.Lock())


def moderation_model(path: Path, metrics: dict[str, Any]) -> ModerationModel:
    """`metrics` carries the model's `architecture`, `labels`, `input_size`, `mean`, `std`
    (copied from its published `config.json` when it was registered)."""
    import timm
    import torch
    from safetensors.torch import load_file
    from torchvision import transforms

    labels: list[str] = list(metrics["labels"])
    module = timm.create_model(metrics["architecture"], pretrained=False, num_classes=len(labels))
    module.load_state_dict(load_file(str(path)))
    module.eval()
    torch.set_grad_enabled(False)
    size = int(metrics["input_size"])
    transform = transforms.Compose([
        transforms.Resize((size, size), interpolation=transforms.InterpolationMode.BICUBIC),
        transforms.ToTensor(),
        transforms.Normalize(metrics["mean"], metrics["std"]),
    ])  # fmt: skip
    return ModerationModel(module, transform, labels.index(metrics.get("nsfw_label", "NSFW")))


def analyze(models: Any, image: Image.Image) -> dict[str, Any]:
    """Everything the API needs to check, moderate and blur one photo."""
    return {
        "poses": [{"landmarks": p} for p in models.body_pose.poses(image)],
        "faces": models.face_detector.faces(image),
        "nsfw": models.body_moderation.score(image),
        "models": {task: _named(models.versions[task]) for task in BODY_TASKS},
    }


def _named(version: Any) -> str:
    """`<source>@<version>`: the API checks moderation's source against what it pins."""
    return f"{version.metrics.get('source', version.task)}@{version.version}"
