"""
inference/builders.py
=====================

WHY THIS FILE EXISTS
--------------------
Turns a loaded artifact into the object the pipeline calls, reusing GP2's measured model
wrappers unchanged (`inference/ml/`): the food gate's class sums, the segmenter's transform,
the container classifier with its rim detectors, the COCO detector used for cutlery and for
the person check. The registry decides *which* artifact; this module knows *how* to wrap it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import settings

GATE_RESIZE, GATE_CROP = 232, 224  # torchvision's MobileNetV3-Large IMAGENET1K_V1 transform


def classifier_transform() -> Any:
    from inference.ml.transforms import build_eval_transform

    return build_eval_transform()


def gate_transform() -> Any:
    import torchvision.transforms as T

    return T.Compose(
        [
            T.Resize(GATE_RESIZE),
            T.CenterCrop(GATE_CROP),
            T.ToTensor(),
            T.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225]),
        ]
    )


def food_gate(module: Any, labels: dict[str, str], device: str) -> Any:
    from inference.ml.food_gate import FoodGate

    categories = [labels[str(i)] for i in range(len(labels))]
    return FoodGate(module, gate_transform(), categories, device)


def segmenter(module: Any, device: str) -> Any:
    import torch

    from inference.ml.portion.segmenter import FoodSegmenter, _build_seg_transform

    return FoodSegmenter(module, _build_seg_transform(), torch.device(device))


def container(module: Any, labels: dict[str, str], device: str) -> Any:
    import torch

    from inference.ml.portion.container_model import (
        ChainedRimDetector,
        ContainerClassifier,
        RimAreaDetector,
        SurfaceGrowthRimDetector,
        TrainedContainerModel,
        _build_container_transform,
    )

    classifier = ContainerClassifier(
        module, labels, _build_container_transform(), torch.device(device)
    )
    rim: Any = RimAreaDetector()
    if settings.rim_surface_growth_enabled:
        rim = ChainedRimDetector([rim, SurfaceGrowthRimDetector()])
    return TrainedContainerModel(classifier, rim_detector=rim)


def coco_detect_fn(path: Path, device: str) -> Any:
    """GP2's COCO detector (Faster R-CNN MobileNetV3-Large-320) from its weights file."""
    import torch
    import torchvision

    from inference.ml.portion.reference_detector import _make_torchvision_detect_fn

    weights = torchvision.models.detection.FasterRCNN_MobileNet_V3_Large_320_FPN_Weights.DEFAULT
    model = torchvision.models.detection.fasterrcnn_mobilenet_v3_large_320_fpn(
        weights=None, weights_backbone=None, num_classes=len(weights.meta["categories"])
    )
    model.load_state_dict(torch.load(str(path), map_location=device, weights_only=True))
    model.eval().to(torch.device(device))
    return _make_torchvision_detect_fn(
        model, list(weights.meta["categories"]), torch.device(device)
    )


def warm_up(models: Any, rounds: int) -> None:
    """Run each model on a dummy photo, so the first real request isn't the slow one."""
    from PIL import Image

    dummy = Image.new("RGB", (640, 480), (128, 110, 90))
    for _ in range(rounds):
        if models.gate is not None:
            models.gate.inspect(dummy)
        if models.classifier is not None:
            models.classifier.topk_batch([dummy])
        if models.shadow is not None:
            models.shadow.topk_batch([dummy])
        if models.segmenter is not None:
            models.segmenter.segment(dummy)
        if models.container is not None:
            models.container.classify(dummy)
        if models.detect_fn is not None:
            models.detect_fn(dummy)
        if getattr(models, "body_pose", None) is not None:
            models.body_pose.poses(dummy)
        if getattr(models, "face_detector", None) is not None:
            models.face_detector.faces(dummy)
        if getattr(models, "body_moderation", None) is not None:
            models.body_moderation.score(dummy)
