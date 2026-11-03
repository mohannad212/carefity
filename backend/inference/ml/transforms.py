"""
inference/ml/transforms.py
==========================

WHY THIS FILE EXISTS
--------------------
The EfficientNet-B4 classifier only predicts correctly when a photo is prepared exactly the
way its evaluation images were (`training/`, GP2 `04 §2`): resize the short side to 400,
centre-crop 380×380, ImageNet normalisation. Pinning that transform in one place keeps
training and serving from drifting apart. The upload checks that used to live here moved to
the API (`app/recognition/quality.py`) when the models moved out of it (F18).
"""

from __future__ import annotations

import torchvision.transforms as T

# Must match `04-ml-model.md §2` (eval_tf) and the model's native resolution.
IMAGE_SIZE = 380
RESIZE_SHORT_SIDE = 400
IMAGENET_MEAN = [0.485, 0.456, 0.406]
IMAGENET_STD = [0.229, 0.224, 0.225]


def build_eval_transform() -> T.Compose:
    """The deterministic serving transform — identical to `eval_tf` in `04 §2`.

    Resize the short side to 400, centre-crop to 380x380, convert to a float
    tensor in [0, 1], then normalise with ImageNet statistics. Built once and
    reused for every request (it holds no per-image state).
    """
    return T.Compose(
        [
            T.Resize(RESIZE_SHORT_SIDE),
            T.CenterCrop(IMAGE_SIZE),
            T.ToTensor(),
            T.Normalize(mean=IMAGENET_MEAN, std=IMAGENET_STD),
        ]
    )
