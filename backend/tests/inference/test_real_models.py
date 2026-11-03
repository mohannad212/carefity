"""
FR-N1 on the real models (prd/03 §13): the current model, registered and served by the
inference service, gives the same answers as running it offline.

Needs GP2's weights in `backend/models/` (gitignored, about 120 MB) and torchvision's cached
ImageNet and COCO weights, so it runs on a developer machine and is skipped in CI. The photos
are the weighed set in `backend/data/weighed/` (6 of the 20 FR-N1 asks for: the other 14 are
the owner's to take).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
import torch
from PIL import Image
from sqlalchemy import text

from inference.ml.transforms import build_eval_transform
from inference.pipeline import analyze
from inference.registry import Registry
from scripts.register_model import build_artifact, register

BACKEND = Path(__file__).resolve().parents[2]
MODELS = BACKEND / "models"
PHOTOS = BACKEND / "data" / "weighed"
CACHE = Path.home() / ".cache" / "torch" / "hub" / "checkpoints"
MANIFEST = "training/manifests/food101-2026-09.json"

pytestmark = pytest.mark.skipif(
    not (MODELS / "food101_efficientnet_b4.pth").exists()
    or not (CACHE / "mobilenet_v3_large-8738ca79.pth").exists(),
    reason="the real model weights aren't on this machine",
)


@pytest.fixture(scope="module")
def served(registry_database, tmp_path_factory):
    from app.storage import LocalStorage

    with registry_database.engine.begin() as conn:
        conn.execute(text("DELETE FROM ml.model_version"))
    storage = LocalStorage(tmp_path_factory.mktemp("store"))
    labels = json.loads((MODELS / "labels_food101.json").read_text())
    sources = {
        "food_classifier": (str(MODELS / "food101_efficientnet_b4.pth"), labels),
        "segmenter": (str(MODELS / "food_segmenter.pth"), None),
        "container": (
            str(MODELS / "container_classifier.pth"),
            json.loads((MODELS / "labels_container.json").read_text()),
        ),
        "food_gate": ("torchvision:mobilenet_v3_large", None),
        "reference_detector": ("torchvision:fasterrcnn_mobilenet_v3_large_320_fpn", None),
    }
    for task, (source, task_labels) in sources.items():
        artifact, fmt = build_artifact(source, task_labels)
        register(registry_database, storage, task, "gp2-2026-09", artifact,
                 {"format": fmt, "temperature": 1.0, "calibrated": False}, MANIFEST,
                 "food101" if task == "food_classifier" else None, promote=True)  # fmt: skip
    registry = Registry(registry_database, storage, cache_dir=tmp_path_factory.mktemp("cache"))
    registry.reload()
    return registry, labels


def _photos() -> list[tuple[str, str]]:
    with (PHOTOS / "manifest.csv").open() as handle:
        return [(row["image"], row["food_class"]) for row in csv.DictReader(handle)]


@pytest.mark.parametrize(("name", "food_class"), _photos())
def test_fr_n1_served_answers_equal_the_offline_model(served, name, food_class):
    registry, labels = served
    image = Image.open(PHOTOS / "images" / name).convert("RGB")
    result = analyze(registry.current, image)
    assert result["is_food"] is True
    # fries_fork_169.jpg has a foot at its bottom edge: the person check rightly flags it, so
    # that photo would never be sent to the fallback (prd/03 §5.6).
    assert result["person_detected"] is (name == "fries_fork_169.jpg")
    offline = torch.jit.load(str(MODELS / "food101_efficientnet_b4.pth"), map_location="cpu").eval()
    transform = build_eval_transform()
    from inference import regions as split

    mask = registry.current.segmenter.segment(image)
    found = split.split(mask)
    assert len(found.regions) == len(result["regions"])
    for served_region, region in zip(result["regions"], found.regions, strict=True):
        with torch.inference_mode():
            probs = torch.softmax(offline(transform(image.crop(region.crop)).unsqueeze(0)), dim=1)[
                0
            ]
        values, indices = probs.topk(5)
        expected = [
            (labels[str(int(i))], round(float(v), 4)) for v, i in zip(values, indices, strict=True)
        ]
        got = [(k["label"], k["p"]) for k in served_region["top_k"]]
        if found.whole_image and len(found.regions) == 1:
            continue  # the served answer may be the whole photo's (one-piece check)
        assert [g[0] for g in got] == [e[0] for e in expected]
        assert all(abs(g[1] - e[1]) <= 1e-3 for g, e in zip(got, expected, strict=True))
