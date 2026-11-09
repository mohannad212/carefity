"""M7 S4b: the check-in models in the inference service (prd/07 §4.3-§4.5, B5-B7, B6 amended).

In CI the three models are stand-ins (the real files aren't in git); the registry, the formats,
the endpoint and the contract with the API are real. `test_the_real_models_*` runs the real
MediaPipe and Marqo files when they're in `backend/.data/model-src/` (S4b's download).
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.body.checkins import analyzer as api_side
from app.body.checkins.analyzer import standing_pose
from app.config import settings
from inference import body
from inference.main import create_app
from inference.registry import BODY_TASKS, Registry
from tests.inference.conftest import serve

SRC = Path(__file__).resolve().parents[2] / ".data" / "model-src"
MARQO = {"architecture": "vit_tiny_patch16_384", "labels": ["NSFW", "SFW"], "input_size": 384,
         "mean": [0.5, 0.5, 0.5], "std": [0.5, 0.5, 0.5]}  # fmt: skip
AUTH = {"X-Internal-Auth": settings.inference_secret}


class FakePose:
    def poses(self, image: Image.Image) -> list[list[list[float]]]:
        return [[[p.x, p.y, p.visibility] for p in standing_pose("front")]]


class FakeFace:
    def faces(self, image: Image.Image) -> list[list[float]]:
        return [[0.45, 0.10, 0.55, 0.20]]


class FakeModeration:
    def score(self, image: Image.Image) -> float:
        return 0.05


@pytest.fixture
def fake_builders(monkeypatch):  # type: ignore[no-untyped-def]
    built: list[tuple[str, int]] = []

    def pose_model(path: Path) -> FakePose:
        built.append(("pose", len(path.read_bytes())))
        return FakePose()

    def face_model(path: Path) -> FakeFace:
        built.append(("face", len(path.read_bytes())))
        return FakeFace()

    def moderation_model(path: Path, metrics: dict[str, Any]) -> FakeModeration:
        assert metrics["architecture"] == "vit_tiny_patch16_384"
        built.append(("moderation", len(path.read_bytes())))
        return FakeModeration()

    monkeypatch.setattr(body, "pose_model", pose_model)
    monkeypatch.setattr(body, "face_model", face_model)
    monkeypatch.setattr(body, "moderation_model", moderation_model)
    return built


def serve_body(db, storage) -> None:  # type: ignore[no-untyped-def]
    serve(db, storage, "body_pose", "pose-1", b"pose bytes", format="mediapipe_task",
          source="mediapipe/pose_landmarker_full")  # fmt: skip
    serve(db, storage, "face_detector", "face-1", b"face bytes", format="mediapipe_task",
          source="mediapipe/blaze_face_full_range")  # fmt: skip
    serve(db, storage, "body_moderation", "marqo-1", b"marqo bytes", format="timm",
          source="Marqo/nsfw-image-detection-384", **MARQO)  # fmt: skip


def jpeg(size: tuple[int, int] = (768, 1024)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (130, 130, 130)).save(out, "JPEG")
    return out.getvalue()


# ---- the registry ---------------------------------------------------------------------------


def test_the_body_models_load_from_the_registry_beside_food(models_db, tmp_path, fake_builders):  # type: ignore[no-untyped-def]
    db, storage = models_db
    registry = Registry(db, storage, cache_dir=tmp_path / "cache")
    registry.reload()
    assert registry.ready and not registry.body_ready  # food serves without the body models
    serve_body(db, storage)
    assert registry.reload() and registry.ready and registry.body_ready
    assert {name for name, _ in fake_builders} == {"pose", "face", "moderation"}
    assert all(task in registry.current.versions for task in BODY_TASKS)


def test_a_body_model_in_the_wrong_format_is_refused(models_db, tmp_path, fake_builders):  # type: ignore[no-untyped-def]
    db, storage = models_db
    serve(db, storage, "body_moderation", "bad-1", b"x", format="torchscript")
    with pytest.raises(ValueError, match="can't be served in format"):
        Registry(db, storage, cache_dir=tmp_path / "cache").load()


# ---- the endpoint, and the contract with the API -------------------------------------------


def _client(db, storage, tmp_path) -> TestClient:  # type: ignore[no-untyped-def]
    return TestClient(create_app(Registry(db, storage, cache_dir=tmp_path / "cache"), poll=False))


def test_body_analyze_needs_its_secret_its_models_and_a_view(models_db, tmp_path, fake_builders):  # type: ignore[no-untyped-def]
    db, storage = models_db
    files = {"image": ("p.jpg", jpeg(), "image/jpeg")}
    with _client(db, storage, tmp_path) as client:
        assert client.post("/internal/v1/body/analyze", files=files,
                           data={"view": "front"}).status_code == 401  # fmt: skip
        down = client.post("/internal/v1/body/analyze", files=files, data={"view": "front"},
                           headers=AUTH)  # fmt: skip
        assert down.status_code == 503 and client.get("/ready").status_code == 200
    serve_body(db, storage)
    with _client(db, storage, tmp_path) as client:
        bad = client.post("/internal/v1/body/analyze", files=files, data={"view": "top"},
                          headers=AUTH)  # fmt: skip
        assert bad.status_code == 422
        junk = {"image": ("p.jpg", b"not an image", "image/jpeg")}
        assert client.post("/internal/v1/body/analyze", files=junk, data={"view": "front"},
                           headers=AUTH).status_code == 422  # fmt: skip
        ok = client.post("/internal/v1/body/analyze", files=files, data={"view": "side"},
                         headers=AUTH)  # fmt: skip
    assert ok.status_code == 200, ok.text
    analysis = api_side.parse(ok.json())  # exactly what the API reads
    assert len(analysis.poses) == 1 and len(analysis.poses[0]) == 33
    assert analysis.faces == [(0.45, 0.10, 0.55, 0.20)] and analysis.nsfw == 0.05
    assert analysis.models["body_moderation"] == "Marqo/nsfw-image-detection-384@marqo-1"


def test_the_api_client_talks_to_the_real_endpoint(models_db, tmp_path, fake_builders):  # type: ignore[no-untyped-def]
    """InferenceBodyAnalyzer against the service itself, through an httpx transport."""
    import httpx

    from app.body.checkins import moderation

    db, storage = models_db
    serve_body(db, storage)
    with _client(db, storage, tmp_path) as client:
        transport = httpx.MockTransport(lambda request: _forward(client, request))
        analyzer = api_side.InferenceBodyAnalyzer(httpx.Client(transport=transport),
                                                  "http://inference")  # fmt: skip
        analysis = analyzer.analyze(jpeg(), "front")
    assert not moderation.decide(analysis).rejected  # the pinned model, a low score


def _forward(client: TestClient, request: Any) -> Any:
    import httpx

    response = client.request(request.method, request.url.path, content=request.content,
                              headers=dict(request.headers))  # fmt: skip
    return httpx.Response(response.status_code, content=response.content,
                          headers=dict(response.headers))  # fmt: skip


# ---- the real models (opt-in: needs S4b's downloaded files) --------------------------------

REAL = pytest.mark.skipif(
    not (SRC / "pose" / "pose_landmarker_full.task").exists()
    or not (SRC / "marqo" / "model.safetensors").exists(),
    reason="the check-in model files aren't on this machine (backend/.data/model-src)",
)


@REAL
def test_the_real_models_load_and_answer_in_the_apis_shape() -> None:
    config = json.loads((SRC / "marqo" / "config.json").read_text())
    assert config["architecture"] == MARQO["architecture"]
    assert config["label_names"] == MARQO["labels"]
    pose = body.pose_model(SRC / "pose" / "pose_landmarker_full.task")
    face = body.face_model(SRC / "face" / "blaze_face_full_range.tflite")
    moderation = body.moderation_model(SRC / "marqo" / "model.safetensors", MARQO)
    image = Image.new("RGB", (1536, 2048), (130, 120, 110))
    assert pose.poses(image) == [] and face.faces(image) == []  # nobody in a blank photo
    assert moderation.nsfw_index == 0  # the score read is the NSFW label's, not SFW's
    score = moderation.score(image)
    assert 0.0 <= score <= 1.0
    raw = {"poses": [], "faces": [], "nsfw": score, "models": {}}
    assert api_side.parse(raw).nsfw == score
    pose.landmarker.close()  # closed here, not at interpreter exit (MediaPipe's __del__ is noisy)
    face.detector.close()
