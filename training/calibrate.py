"""Fit a model's temperature on its validation split (prd/03 R9, §10.1).

    python training/calibrate.py val_logits.pt  ->  {"temperature": ..., "ece_before": ..., "ece_after": ...}

`val_logits.pt` holds `{"logits": FloatTensor[N, C], "labels": LongTensor[N]}` from one pass of
the trained model over the validation split (never the test split). Pass the temperature to
`scripts/register_model.py --temperature T --calibrated`; §10.2 gates `ece_after` at 0.05.
"""

import json
import sys
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from inference.calibration import calibrate  # noqa: E402

if __name__ == "__main__":
    run = torch.load(sys.argv[1], map_location="cpu")
    print(json.dumps(calibrate(run["logits"], run["labels"]), indent=2))
