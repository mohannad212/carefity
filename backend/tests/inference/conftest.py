"""
tests/inference/conftest.py
===========================

Tiny TorchScript stand-ins for the real models, so the registry, the pipeline and the service
are tested in CI in milliseconds (the real weights aren't in git). A real-model check runs
when the GP2 weights are available locally (`test_real_models.py`).

- **Classifier:** mean colour → a fixed linear layer → 101 logits (`labels_food101.json`).
- **Gate:** 1000 ImageNet logits, all on "pizza" (food) or all on "laptop" (not food).
- **Segmenter:** two food squares, left and right, whatever the photo.
"""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from alembic import command
from app.config import settings
from app.db.session import Database
from app.storage import LocalStorage
from scripts.register_model import register
from tests.db.conftest import alembic_config, scratch_database

torch = pytest.importorskip("torch")

LABELS = json.loads(
    (Path(__file__).resolve().parents[2] / "models" / "labels_food101.json").read_text()
)
PIZZA, LAPTOP = 963, 620


class TinyClassifier(torch.nn.Module):
    def __init__(self, seed: int = 0) -> None:
        super().__init__()
        generator = torch.Generator().manual_seed(seed)
        self.weight = torch.nn.Parameter(torch.randn(101, 3, generator=generator) * 5)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return x.mean(dim=(2, 3)) @ self.weight.t()


class TinyGate(torch.nn.Module):
    def __init__(self, index: int) -> None:
        super().__init__()
        self.index = index

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        logits = torch.zeros(x.shape[0], 1000)
        logits[:, self.index] = 20.0
        return logits


class TinySegmenter(torch.nn.Module):
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        n, _, h, w = x.shape
        out = torch.zeros(n, 2, h, w)
        out[:, 0] = 1.0
        out[:, 1, h // 4 : 3 * h // 4, w // 10 : 4 * w // 10] = 2.0
        out[:, 1, h // 3 : 2 * h // 3, 6 * w // 10 : 9 * w // 10] = 2.0
        return out


def torchscript(module: torch.nn.Module, labels: dict[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    torch.jit.save(torch.jit.script(module.eval()), buffer,
                   _extra_files={"labels.json": json.dumps(labels or {})})  # fmt: skip
    return buffer.getvalue()


IMAGENET = {str(i): f"class{i}" for i in range(1000)}
IMAGENET[str(PIZZA)], IMAGENET[str(LAPTOP)] = "pizza", "laptop"


@pytest.fixture(scope="session")
def registry_database() -> Iterator[Database]:
    if not settings.test_database_url:
        pytest.skip("TEST_DATABASE_URL is not set (needs Postgres 17)")
    with scratch_database() as url:
        command.upgrade(alembic_config(url), "head")
        db = Database(create_engine(url, pool_size=5))
        yield db
        db.engine.dispose()


@pytest.fixture
def models_db(registry_database: Database, tmp_path: Path) -> tuple[Database, LocalStorage]:
    """An empty registry and a fresh artifact store, with the tiny models serving."""
    with registry_database.engine.begin() as conn:
        conn.execute(text("DELETE FROM ml.model_version"))
    storage = LocalStorage(tmp_path / "store")
    serve(registry_database, storage, "food_gate", "gate-1", torchscript(TinyGate(PIZZA), IMAGENET))
    serve(
        registry_database,
        storage,
        "food_classifier",
        "cls-1",
        torchscript(TinyClassifier(0), LABELS),
    )
    serve(registry_database, storage, "segmenter", "seg-1", torchscript(TinySegmenter()))
    return registry_database, storage


def serve(db, storage, task, version, artifact, promote=True, **metrics):
    metrics = {"format": "torchscript", "temperature": 1.0, **metrics}
    return register(db, storage, task, version, artifact, metrics,
                    "training/manifests/food101-2026-09.json", promote=promote)  # fmt: skip
