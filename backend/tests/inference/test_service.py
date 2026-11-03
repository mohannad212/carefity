"""
The inference service (M3 S5): F18, F11, R1, R8, R9, R11, FR-X3; prd/03 §3.3, §10.3; prd/11 §4.
"""

from __future__ import annotations

import asyncio
import io
import random
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.config import settings
from app.db.queries import ml as ml_queries
from inference import regions
from inference.main import Gate, create_app
from inference.pipeline import analyze
from inference.registry import ArtifactRejected, Registry
from tests.inference.conftest import (
    IMAGENET,
    LABELS,
    LAPTOP,
    TinyClassifier,
    TinyGate,
    serve,
    torchscript,
)

BACKEND = Path(__file__).resolve().parents[2]


def photo(width: int = 800, height: int = 600) -> Image.Image:
    rng = np.random.default_rng(1)
    pixels = rng.integers(40, 220, size=(height, width, 3), dtype=np.uint8)
    return Image.fromarray(pixels)


def jpeg(image: Image.Image | None = None) -> bytes:
    buffer = io.BytesIO()
    (image or photo()).save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


# ---- food regions (§3.3, F11, R8) ----


def _mask(*boxes: tuple[int, int, int, int], size: tuple[int, int] = (600, 800)) -> np.ndarray:
    mask = np.zeros(size, dtype=bool)
    for y0, y1, x0, x1 in boxes:
        mask[y0:y1, x0:x1] = True
    return mask


def test_two_separate_foods_are_two_regions():
    found = regions.split(_mask((100, 400, 50, 300), (150, 450, 450, 750)))
    assert len(found.regions) == 2 and not found.whole_image
    assert abs(sum(r.area_share for r in found.regions) - 1) < 0.01
    for r in found.regions:
        left, top, right, bottom = r.crop
        assert right - left == bottom - top and 0 <= left and right <= 800 and bottom <= 600


def test_a_speck_under_six_percent_merges_into_its_neighbour():
    found = regions.split(_mask((100, 500, 100, 700), (20, 50, 20, 50)))
    assert len(found.regions) == 1


def test_a_busy_plate_keeps_at_most_six_regions():
    boxes = [(50 + 150 * (i // 4), 150 + 150 * (i // 4), 30 + 190 * (i % 4), 140 + 190 * (i % 4))
             for i in range(8)]  # fmt: skip
    assert len(regions.split(_mask(*boxes)).regions) == 6


def test_one_connected_dish_is_also_classified_whole():
    assert regions.split(_mask((100, 500, 100, 700))).whole_image is True


def test_no_food_pixels_means_no_regions():
    assert regions.split(np.zeros((600, 800), dtype=bool)).regions == []


# ---- the registry (R11, FR-X3) ----


def test_the_registry_loads_what_serves_and_is_then_ready(models_db, tmp_path):
    db, storage = models_db
    registry = Registry(db, storage, cache_dir=tmp_path / "cache")
    assert not registry.ready
    assert registry.reload() is True
    assert registry.ready
    assert registry.current.versions["food_classifier"].version == "cls-1"
    assert registry.reload() is False  # nothing changed: no reload


def test_an_artifact_that_doesnt_match_its_sha256_is_refused(models_db, tmp_path):
    db, storage = models_db
    storage.put("ml/models/food_classifier/cls-1/model.pt", b"tampered")
    with pytest.raises(ArtifactRejected):
        Registry(db, storage, cache_dir=tmp_path / "cache").reload()


def test_promotion_and_rollback_are_one_transaction_each(models_db):
    db, storage = models_db
    serve(db, storage, "food_classifier", "cls-2", torchscript(TinyClassifier(1), LABELS),
          promote=False)  # fmt: skip
    with db.transaction(role="app_worker") as conn:
        ml_queries.promote(conn, "food_classifier", "cls-2")
    with db.engine.connect() as conn:
        assert ml_queries.serving_models(conn)["food_classifier"].version == "cls-2"
    with db.transaction(role="app_worker") as conn:
        assert ml_queries.roll_back(conn, "food_classifier") == "cls-1"
    # A promotion of something that doesn't exist changes nothing.
    with pytest.raises(ml_queries.PromotionError):
        with db.transaction(role="app_worker") as conn:
            ml_queries.promote(conn, "food_classifier", "no-such-version")
    with db.engine.connect() as conn:
        serving = conn.execute(text("""SELECT version FROM ml.model_version
                                        WHERE status = 'serving' AND task = 'food_classifier'"""))
        assert list(serving.scalars()) == ["cls-1"]


def test_fr_x3_every_instance_serves_a_promotion_within_the_poll(models_db, tmp_path):
    """Two instances, polling every 0.2 s locally (60 s in production)."""
    db, storage = models_db
    instances = [
        Registry(db, storage, cache_dir=tmp_path / f"c{i}", poll_seconds=0.2) for i in range(2)
    ]
    for registry in instances:
        registry.reload()
        registry.start()
    before = [r.current for r in instances]  # what a request in flight holds
    serve(db, storage, "food_classifier", "cls-2", torchscript(TinyClassifier(1), LABELS),
          promote=False)  # fmt: skip
    with db.transaction(role="app_worker") as conn:
        ml_queries.promote(conn, "food_classifier", "cls-2")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and any(
        r.current.versions["food_classifier"].version != "cls-2" for r in instances
    ):
        time.sleep(0.05)
    for registry in instances:
        registry.stop()
        assert registry.current.versions["food_classifier"].version == "cls-2"
    assert all(b.versions["food_classifier"].version == "cls-1" for b in before)  # untouched


# ---- the pipeline ----


def test_a_food_photo_gets_regions_labels_and_portions(models_db, tmp_path):
    db, storage = models_db
    registry = Registry(db, storage, cache_dir=tmp_path / "cache")
    registry.reload()
    result = analyze(registry.current, photo())
    assert result["is_food"] is True and result["gate"]["food_prob"] > 0.99
    assert len(result["regions"]) == 2  # the tiny segmenter's two squares
    for region in result["regions"]:
        assert len(region["top_k"]) == 5 and region["top_k"][0]["label"] in LABELS.values()
        assert (
            region["portion"]["min_g"] <= region["portion"]["point_g"] <= region["portion"]["max_g"]
        )
        assert region["area_cm2"] > 0 and region["shadow"] is None
    assert result["person_detected"] is None  # no detector serving: unknown, never "no"


def test_a_photo_the_gate_rejects_stops_there(models_db, tmp_path):
    db, storage = models_db
    serve(db, storage, "food_gate", "gate-laptop", torchscript(TinyGate(LAPTOP), IMAGENET))
    registry = Registry(db, storage, cache_dir=tmp_path / "cache")
    registry.reload()
    result = analyze(registry.current, photo())
    assert (result["is_food"], result["regions"], result["gate"]["top_label"]) == (
        False,
        [],
        "laptop",
    )


def test_temperature_scaling_flattens_the_confidences(models_db, tmp_path):
    db, storage = models_db
    registry = Registry(db, storage, cache_dir=tmp_path / "a")
    registry.reload()
    sharp = registry.current.classifier.topk_batch([photo()])[0][0][1]
    serve(db, storage, "food_classifier", "cls-hot", torchscript(TinyClassifier(0), LABELS),
          temperature=4.0)  # fmt: skip
    registry.reload()
    flat = registry.current.classifier.topk_batch([photo()])[0][0][1]
    assert flat < sharp


def test_a_shadowed_candidate_runs_beside_the_serving_model(models_db, tmp_path, monkeypatch):
    db, storage = models_db
    serve(db, storage, "food_classifier", "cls-shadow", torchscript(TinyClassifier(7), LABELS),
          promote=False, shadow_since="2026-11-03T00:00:00+00:00")  # fmt: skip
    monkeypatch.setattr(settings, "shadow_share", 1.0)
    registry = Registry(db, storage, cache_dir=tmp_path / "cache")
    registry.reload()
    region = analyze(registry.current, photo(), random.Random(0))["regions"][0]
    assert region["shadow"]["version_id"] == str(registry.current.shadow.version.id)
    assert registry.current.versions["food_classifier"].version == "cls-1"  # users see this one


# ---- the HTTP service (prd/11 §4) ----


def _client(db, storage, tmp_path) -> TestClient:
    return TestClient(create_app(Registry(db, storage, cache_dir=tmp_path / "cache"), poll=False))


def test_the_service_needs_its_secret_and_answers_once_ready(models_db, tmp_path):
    db, storage = models_db
    with _client(db, storage, tmp_path) as client:
        assert client.get("/ready").status_code == 200
        files = {"image": ("food.jpg", jpeg(), "image/jpeg")}
        assert client.post("/internal/v1/analyze", files=files).status_code == 401
        response = client.post("/internal/v1/analyze", files=files,
                               headers={"X-Internal-Auth": settings.inference_secret})  # fmt: skip
        assert response.status_code == 200, response.text
        assert len(response.json()["regions"]) == 2


def test_the_service_is_not_ready_without_its_models(registry_database, tmp_path):
    with registry_database.engine.begin() as conn:
        conn.execute(text("DELETE FROM ml.model_version"))
    from app.storage import LocalStorage

    with _client(registry_database, LocalStorage(tmp_path), tmp_path) as client:
        assert client.get("/ready").status_code == 503
        files = {"image": ("f.jpg", jpeg(), "image/jpeg")}
        headers = {"X-Internal-Auth": settings.inference_secret}
        response = client.post("/internal/v1/analyze", files=files, headers=headers)
        assert response.status_code == 503


def test_back_pressure_refuses_beyond_three_running_and_ten_waiting():
    async def scenario() -> tuple[int, int]:
        gate, release, refused = Gate(3, 10), asyncio.Event(), 0

        async def hold() -> None:
            async with gate.slot():
                await release.wait()

        tasks = [asyncio.create_task(hold()) for _ in range(13)]
        await asyncio.sleep(0.01)
        try:
            async with gate.slot():
                pass
        except Exception:
            refused += 1
        waiting = gate.waiting
        release.set()
        await asyncio.gather(*tasks)
        return refused, waiting

    assert asyncio.run(scenario()) == (1, 10)


# ---- the split itself (F18) ----


def test_the_api_process_never_imports_torch():
    code = "import sys, app.main; print('torch' in sys.modules, 'cv2' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, capture_output=True, text=True,
                         check=True)  # fmt: skip
    assert out.stdout.split() == ["False", "False"]


def test_r10_no_model_registers_without_a_dataset_manifest(models_db):
    from scripts.register_model import register

    db, storage = models_db
    with pytest.raises(SystemExit, match="R10"):
        register(
            db, storage, "food_classifier", "no-manifest", b"x", {}, "training/manifests/none.json"
        )
    with db.engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM ml.model_version "
                                 "WHERE version = 'no-manifest'")).scalar() == 0  # fmt: skip
