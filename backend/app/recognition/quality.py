"""
app/recognition/quality.py
==========================

WHY THIS FILE EXISTS
--------------------
A photo that can't be recognised is rejected before it costs an inference call (prd/03 §3.1,
GP2's FR03): the wrong type, too big, too small, too dark, too bright or too blurry. These
checks run in the API process, which has no OpenCV or PyTorch since M3 (F18), so the blur
measure is computed with NumPy.

HOW IT WORKS
------------
- **Type** from the decoded image, never the declared `Content-Type`: JPEG or PNG only.
- **Size:** at most 10 MB; at least 640×480. Pillow refuses images over 40 megapixels
  (prd/02 §11), which is answered as too large.
- **Lighting:** mean luminance (ITU-R 601 luma) outside GP2's band (30–235).
- **Blur:** variance of the Laplacian below GP2's 60. The 3×3 kernel and reflected border are
  exactly OpenCV's `cv2.Laplacian` defaults, so GP2's measured threshold still means the
  same thing (a test compares the two).
The thresholds are GP2's, unchanged, and live in settings.
"""

from __future__ import annotations

import io
from typing import Any

import numpy as np
from PIL import Image, UnidentifiedImageError

from app.config import settings

Image.MAX_IMAGE_PIXELS = 40_000_000
ALLOWED_FORMATS = {"JPEG", "PNG"}


class ImageRejected(ValueError):
    """An upload the checks refuse; `code` is the API error code."""

    def __init__(self, code: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = details or {}


def laplacian_variance(gray: np.ndarray) -> float:
    """`cv2.Laplacian(gray, cv2.CV_64F).var()`: 3×3 kernel, BORDER_REFLECT_101."""
    g = np.pad(gray.astype(np.float64), 1, mode="reflect")
    lap = g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:] - 4 * g[1:-1, 1:-1]
    return float(lap.var())


def check_quality(image: Image.Image) -> dict[str, float]:
    """Raise for a too dark, too bright or too blurry photo; returns the measurements."""
    gray = np.asarray(image.convert("L"))
    luma = float(gray.mean())
    sharpness = laplacian_variance(gray)
    if not settings.quality_gate_enabled:
        return {"mean_luminance": luma, "sharpness": sharpness}
    if luma < settings.brightness_min or luma > settings.brightness_max:
        raise ImageRejected(
            "IMAGE_POOR_LIGHTING",
            {"mean_luminance": round(luma, 1), "min": settings.brightness_min,
             "max": settings.brightness_max},
        )  # fmt: skip
    if sharpness < settings.blur_laplacian_min:
        limit = settings.blur_laplacian_min
        raise ImageRejected("IMAGE_TOO_BLURRY", {"sharpness": round(sharpness, 1), "min": limit})
    return {"mean_luminance": luma, "sharpness": sharpness}


def load_image(raw: bytes) -> Image.Image:
    """Validate an uploaded food photo and return it decoded as RGB, in memory only."""
    if len(raw) > settings.max_upload_mb * 1024 * 1024:
        raise ImageRejected("IMAGE_TOO_LARGE", {"max_mb": settings.max_upload_mb})
    if not raw:
        raise ImageRejected("IMAGE_BAD_FORMAT")
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
    except Image.DecompressionBombError:
        raise ImageRejected("IMAGE_TOO_LARGE", {"max_mb": settings.max_upload_mb}) from None
    except (UnidentifiedImageError, OSError, ValueError):
        raise ImageRejected("IMAGE_BAD_FORMAT") from None
    if image.format not in ALLOWED_FORMATS:
        raise ImageRejected("IMAGE_BAD_FORMAT", {"allowed": sorted(ALLOWED_FORMATS)})
    width, height = image.size
    if width < settings.min_image_width or height < settings.min_image_height:
        raise ImageRejected(
            "IMAGE_TOO_SMALL",
            {"min_width": settings.min_image_width, "min_height": settings.min_image_height},
        )
    rgb = image.convert("RGB")
    check_quality(rgb)
    return rgb
