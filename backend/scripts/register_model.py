"""Register a model version in ml.model_version, and optionally promote it (prd/03 §10.2–10.3).

    python -m scripts.register_model --task food_classifier --version 2026-09-food101 \
        --source models/food101_efficientnet_b4.pth --labels models/labels_food101.json \
        --taxonomy food101 --manifest training/manifests/food101-2026-09.json \
        --temperature 1.0 --promote

Sources: a TorchScript file (GP2's .pth files are TorchScript), `torchvision:mobilenet_v3_large`
for the food gate, or `torchvision:fasterrcnn_mobilenet_v3_large_320_fpn` for the COCO
detector (both built from torchvision's local weight cache). The artifact is written to
`ml/models/<task>/<version>/model.pt` in object storage with its labels inside, its sha256 is
recorded, and `--promote` serves it in the same transaction (`--shadow` instead starts a shadow
test). The manifest must exist: no model without a recorded dataset and licence (R10).
"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.config import settings
from app.core.uuid7 import new_id
from app.db.queries import ml as ml_queries
from app.db.session import WORKER_ROLE, Database
from app.storage import Storage, from_settings
from inference.registry import sha256

INSERT = text("""
    INSERT INTO ml.model_version (id, task, version, artifact_uri, artifact_sha256, taxonomy,
                                  metrics, training_data_manifest, status)
    VALUES (:id, :task, :version, :uri, :sha, :taxonomy, CAST(:metrics AS jsonb), :manifest,
            'candidate')
    """)
REPO = Path(__file__).resolve().parents[2]


def register(
    db: Database,
    storage: Storage,
    task: str,
    version: str,
    artifact: bytes,
    metrics: dict[str, Any],
    manifest: str,
    taxonomy: str | None = None,
    promote: bool = False,
) -> dict[str, Any]:
    if not (REPO / manifest).exists() and not Path(manifest).exists():
        raise SystemExit(f"no dataset manifest at {manifest} (R10)")
    uri = f"ml/models/{task}/{version}/model.pt"
    storage.put(uri, artifact)
    digest = sha256(artifact)
    row = {
        "id": new_id(),
        "task": task,
        "version": version,
        "uri": uri,
        "sha": digest,
        "taxonomy": taxonomy,
        "metrics": json.dumps(metrics),
        "manifest": manifest,
    }
    with db.transaction(role=WORKER_ROLE) as conn:
        conn.execute(INSERT, row)
        if promote:
            ml_queries.promote(conn, task, version)
    return {"id": str(row["id"]), "uri": uri, "sha256": digest.hex(), "promoted": promote}


def build_artifact(source: str, labels: dict[str, str] | None) -> tuple[bytes, str]:
    """The artifact bytes and their format, from a file or a torchvision model."""
    import torch
    import torchvision

    if source == "torchvision:fasterrcnn_mobilenet_v3_large_320_fpn":
        weights = torchvision.models.detection.FasterRCNN_MobileNet_V3_Large_320_FPN_Weights.DEFAULT
        model = torchvision.models.detection.fasterrcnn_mobilenet_v3_large_320_fpn(weights=weights)
        buffer = io.BytesIO()
        torch.save(model.state_dict(), buffer)
        return buffer.getvalue(), "torchvision_detector"
    if source == "torchvision:mobilenet_v3_large":
        weights = torchvision.models.MobileNet_V3_Large_Weights.IMAGENET1K_V1
        module = torch.jit.script(torchvision.models.mobilenet_v3_large(weights=weights).eval())
        labels = {str(i): c for i, c in enumerate(weights.meta["categories"])}
    else:
        module = torch.jit.load(source, map_location="cpu").eval()
    buffer = io.BytesIO()
    torch.jit.save(module, buffer, _extra_files={"labels.json": json.dumps(labels or {})})
    return buffer.getvalue(), "torchscript"


def main() -> None:  # pragma: no cover - thin CLI wrapper
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--taxonomy")
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--metrics", type=Path, help="evaluation results (JSON)")
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--calibrated", action="store_true", help="T was fitted (R9)")
    parser.add_argument("--promote", action="store_true")
    parser.add_argument("--shadow", action="store_true")
    parser.add_argument("--database-url", default=settings.database_url)
    parser.add_argument(
        "--format", choices=["mediapipe_task", "timm"],
        help="register --source's bytes as they are (the check-in models, prd/07 §4.3)",
    )  # fmt: skip
    args = parser.parse_args()
    labels = json.loads(args.labels.read_text()) if args.labels else None
    if args.format:  # a published file, used exactly as its maker ships it
        artifact, fmt = Path(args.source).read_bytes(), args.format
    else:
        artifact, fmt = build_artifact(args.source, labels)
    metrics = json.loads(args.metrics.read_text()) if args.metrics else {}
    metrics.update(format=fmt, temperature=args.temperature, calibrated=args.calibrated)
    if args.shadow:
        from datetime import UTC, datetime

        metrics["shadow_since"] = datetime.now(UTC).isoformat()
    db = Database.from_url(args.database_url, WORKER_ROLE)
    result = register(db, from_settings(), args.task, args.version, artifact, metrics,
                      args.manifest, args.taxonomy, args.promote)  # fmt: skip
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
