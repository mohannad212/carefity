"""
inference/registry.py
=====================

WHY THIS FILE EXISTS
--------------------
Which model serves each task is data, not code: `ml.model_version` has exactly one `serving`
row per task (prd/01 §6.1, FR-X3). The inference service loads those versions, checks every
artifact against its recorded sha256, and follows promotions and rollbacks within 60 seconds
without a restart (prd/11 §4, prd/03 §10.3, R11).

HOW IT WORKS
------------
- **Load:** read the serving rows (and any shadowed candidate) through a read-only role
  (`app_readonly`); fetch each artifact from object storage into a local cache; refuse it
  unless its sha256 matches the row; build the model; warm it up with 3 dummy inferences.
- **Formats** (in `metrics.format`): `torchscript` (`torch.jit.load`; labels travel inside the
  file as an extra `labels.json`), and `torchvision_detector` for the COCO detector's weights,
  which torchvision rebuilds without downloading anything.
- **Swap:** a complete new `ModelSet` is built beside the old one, then `current` is replaced
  in one assignment. A request takes `current` once at its start, so it finishes on the set
  it began with, and the old set is freed when the last such request ends.
- **Poll:** every 60 seconds, compare the serving version of each task; reload when any
  changed. A failed reload keeps serving the old set and logs the error.
- **Ready** only once every serving task is loaded (`/ready`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import Row

from app.config import settings
from app.db.queries import ml as ml_queries
from app.db.session import Database
from app.storage import Storage

logger = logging.getLogger(__name__)

READONLY_ROLE = "app_readonly"
REQUIRED = ("food_gate", "food_classifier", "segmenter")
# The check-in models (prd/07 §4.3-§4.5): optional for /ready, so recognition never waits on
# them; /internal/v1/body/analyze answers 503 until all three serve.
BODY_TASKS = ("body_pose", "face_detector", "body_moderation")
WARMUPS = 3


class ArtifactRejected(Exception):
    """An artifact whose bytes don't match the sha256 recorded for its version."""


@dataclass(frozen=True)
class Version:
    id: uuid.UUID
    task: str
    version: str
    metrics: dict[str, Any]
    taxonomy: str | None = None


@dataclass
class Classifier:
    module: Any
    labels: dict[str, str]  # "0" -> "apple_pie"
    temperature: float
    version: Version
    transform: Any

    def topk_batch(self, crops: list[Any], k: int = 5) -> list[list[tuple[str, float]]]:
        """Calibrated top-k for every crop, in one batch (prd/03 §3.4, R9)."""
        import torch

        with torch.inference_mode():
            batch = torch.stack([self.transform(c) for c in crops])
            probs = torch.softmax(self.module(batch) / self.temperature, dim=1)
            values, indices = probs.topk(min(k, probs.shape[1]), dim=1)
        return [
            [(self.labels[str(int(i))], round(float(v), 4)) for v, i in zip(vs, idx, strict=True)]
            for vs, idx in zip(values, indices, strict=True)
        ]


@dataclass
class ModelSet:
    versions: dict[str, Version]
    gate: Any = None
    classifier: Classifier | None = None
    segmenter: Any = None
    container: Any = None
    detect_fn: Callable[[Any], list[Any]] | None = None
    shadow: Classifier | None = None
    body_pose: Any = None
    face_detector: Any = None
    body_moderation: Any = None
    loaded_at: float = field(default_factory=time.monotonic)

    def signature(self) -> dict[str, str]:
        return {task: str(v.id) for task, v in sorted(self.versions.items())}


def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


class Registry:
    def __init__(
        self,
        db: Database,
        storage: Storage,
        cache_dir: str | Path | None = None,
        device: str = "cpu",
        poll_seconds: float | None = None,
    ) -> None:
        self.db = db
        self.storage = storage
        self.cache_dir = Path(cache_dir or settings.inference_cache_dir)
        self.device = device
        self.poll_seconds = settings.inference_poll_s if poll_seconds is None else poll_seconds
        self.current: ModelSet | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # ---- what serves ----

    def _rows(self) -> tuple[dict[str, Row[Any]], dict[str, Row[Any]]]:
        with self.db.transaction(role=READONLY_ROLE) as conn:
            return ml_queries.serving_models(conn), ml_queries.shadow_candidates(conn)

    @staticmethod
    def _signature(serving: dict[str, Row[Any]], shadow: dict[str, Row[Any]]) -> dict[str, str]:
        sig = {task: str(row.id) for task, row in sorted(serving.items())}
        if (row := shadow.get("food_classifier")) is not None:
            sig["shadow:food_classifier"] = str(row.id)
        return sig

    @property
    def ready(self) -> bool:
        current = self.current
        return current is not None and all(t in current.versions for t in REQUIRED)

    @property
    def body_ready(self) -> bool:
        current = self.current
        return current is not None and all(t in current.versions for t in BODY_TASKS)

    # ---- loading ----

    def _artifact(self, row: Row[Any]) -> Path:
        """The artifact on local disk, fetched once and always checked against its sha256."""
        path: Path = self.cache_dir / str(row.task) / str(row.version) / Path(row.artifact_uri).name
        expected = bytes(row.artifact_sha256)
        if path.exists() and sha256(path.read_bytes()) == expected:
            return path
        data = self.storage.get(row.artifact_uri)
        if sha256(data) != expected:
            raise ArtifactRejected(f"{row.task} {row.version}: sha256 mismatch")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(path)
        return path

    def _torchscript(self, path: Path) -> tuple[Any, dict[str, str]]:
        import torch

        extra = {"labels.json": ""}
        module = torch.jit.load(str(path), map_location=self.device, _extra_files=extra).eval()
        raw = extra["labels.json"]
        labels = json.loads(raw) if raw else {}
        return module, labels

    def _build(self, task: str, row: Row[Any], models: ModelSet) -> None:
        from inference import builders

        path = self._artifact(row)
        metrics = dict(row.metrics or {})
        version = Version(row.id, task, row.version, metrics, row.taxonomy)
        fmt = metrics.get("format", "torchscript")
        if task in BODY_TASKS:
            from inference import body

            if task == "body_pose" and fmt == "mediapipe_task":
                models.body_pose = body.pose_model(path)
            elif task == "face_detector" and fmt == "mediapipe_task":
                models.face_detector = body.face_model(path)
            elif task == "body_moderation" and fmt == "timm":
                models.body_moderation = body.moderation_model(path, metrics)
            else:
                raise ValueError(f"{task!r} can't be served in format {fmt!r}")
        elif fmt == "torchvision_detector":
            models.detect_fn = builders.coco_detect_fn(path, self.device)
        else:
            module, labels = self._torchscript(path)
            if task == "food_gate":
                models.gate = builders.food_gate(module, labels, self.device)
            elif task == "food_classifier":
                models.classifier = Classifier(
                    module, labels, float(metrics.get("temperature", 1.0)), version,
                    builders.classifier_transform(),
                )  # fmt: skip
            elif task == "segmenter":
                models.segmenter = builders.segmenter(module, self.device)
            elif task == "container":
                models.container = builders.container(module, labels, self.device)
            else:
                raise ValueError(f"the inference service doesn't serve {task!r}")
        models.versions[task] = version

    def load(self) -> ModelSet:
        """Build a complete set from what serves now; doesn't touch `current`."""
        serving, shadow = self._rows()
        models = ModelSet(versions={})
        for task, row in serving.items():
            if task in ("depth_volume", "body_measure"):
                continue  # not served by this service
            self._build(task, row, models)
        if (candidate := shadow.get("food_classifier")) is not None:
            probe = ModelSet(versions={})
            self._build("food_classifier", candidate, probe)
            models.shadow = probe.classifier
        from inference import builders

        builders.warm_up(models, WARMUPS)
        return models

    def reload(self) -> bool:
        """Load and swap in a new set if what serves has changed; True when it swapped."""
        with self._lock:
            serving, shadow = self._rows()
            wanted = self._signature(serving, shadow)
            current = self.current
            have = None
            if current is not None:
                have = current.signature()
                if current.shadow is not None:
                    have["shadow:food_classifier"] = str(current.shadow.version.id)
            if have == wanted:
                return False
            fresh = self.load()
            self.current = fresh  # one assignment: requests in flight keep the old set
            logger.info("serving %s", json.dumps(fresh.signature()))
            return True

    # ---- the poll loop ----

    def start(self) -> None:
        if self._thread is not None:
            return

        def loop() -> None:
            while not self._stop.wait(self.poll_seconds):
                try:
                    self.reload()
                except Exception:
                    logger.exception("model reload failed; still serving the previous set")

        self._thread = threading.Thread(target=loop, name="model-registry", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
