"""
app/body/checkins/redact.py
===========================

WHY THIS FILE EXISTS
--------------------
Faces are always blurred in v1 (prd/07 B7, §4.5): a leaked photo is far less harmful without a
face, and no unblurred version is ever stored.

HOW IT WORKS
------------
1. **Face boxes** (front and side): each detected box, enlarged by 40%.
2. **The head region, on every view:** a square around the head landmarks (nose, eyes, ears,
   mouth), enlarged by 60% and never smaller than 15% of the person's height. It's always
   blurred, so a face the detector missed (a profile, a small face) is still covered. On the
   back view it's the only region, and harmless.
3. **The blur** can't be undone by sharpening: the region is **pixelated first** (blocks of
   1/12 of its width, so the detail is gone, not hidden), then given a Gaussian blur with
   σ = 0.15 × its width.
"""

from __future__ import annotations

from collections.abc import Sequence

from PIL import Image, ImageFilter

from app.body.checkins.analyzer import Box, Pose, View

HEAD = range(0, 11)  # nose, eyes, ears, mouth
FACE_GROW = 1.4
HEAD_GROW = 1.6
HEAD_MIN_SHARE = 0.15  # of the nose-to-ankle height
SIGMA_SHARE = 0.15
BLOCKS = 12


def _grow(box: Box, factor: float, min_side: float = 0.0, square_px: tuple[int, int] | None = None
          ) -> Box:  # fmt: skip
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = (x1 - x0) * factor, (y1 - y0) * factor
    if square_px is not None:  # a square in pixels, from normalised sizes
        width, height = square_px
        side = max(w * width, h * height, min_side * height)
        w, h = side / width, side / height
    return (max(cx - w / 2, 0.0), max(cy - h / 2, 0.0), min(cx + w / 2, 1.0), min(cy + h / 2, 1.0))


def head_region(pose: Pose, size: tuple[int, int]) -> Box:
    xs = [pose[i].x for i in HEAD]
    ys = [pose[i].y for i in HEAD]
    body = max(p.y for p in pose) - min(ys)
    return _grow((min(xs), min(ys), max(xs), max(ys)), HEAD_GROW, HEAD_MIN_SHARE * body, size)


def regions(pose: Pose, faces: Sequence[Box], view: View, size: tuple[int, int]) -> list[Box]:
    boxes = [head_region(pose, size)]
    if view != "back":
        boxes += [_grow(face, FACE_GROW) for face in faces]
    return boxes


def _pixels(box: Box, size: tuple[int, int]) -> tuple[int, int, int, int]:
    w, h = size
    x0, y0 = int(box[0] * w), int(box[1] * h)
    return x0, y0, max(int(box[2] * w), x0 + 1), max(int(box[3] * h), y0 + 1)


def blur(image: Image.Image, boxes: Sequence[Box]) -> Image.Image:
    out = image.copy()
    for box in boxes:
        area = _pixels(box, out.size)
        region = out.crop(area)
        rw, rh = region.size
        block = max(rw // BLOCKS, 4)
        small = region.resize((max(rw // block, 1), max(rh // block, 1)), Image.Resampling.BOX)
        region = small.resize((rw, rh), Image.Resampling.NEAREST)
        region = region.filter(ImageFilter.GaussianBlur(radius=max(SIGMA_SHARE * rw, 1.0)))
        out.paste(region, area[:2])
    return out
