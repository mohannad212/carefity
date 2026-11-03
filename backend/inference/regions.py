"""
inference/regions.py
====================

WHY THIS FILE EXISTS
--------------------
GP2 recognised one dish per photo (F11). A plate of rice, chicken and salad is three foods,
each needing its own label and portion. v1 splits the segmenter's food mask into separate food
regions with plain image morphology (prd/03 §3.3, R8), on models we already have and measured;
promptable instance segmentation is P2.

HOW IT WORKS
------------
On the food mask, resampled to 512×512 (the segmenter's own resolution):

1. opening with a 5×5 ellipse, then closing with 9×9: specks go, small gaps close;
2. connected components, 8-connected;
3. a component under 6% of the total food area merges into its nearest neighbour;
4. at most 6 regions: beyond that, the smallest merge into their nearest neighbour (very busy
   plates are what the fallback is for);
5. each region's crop is its bounding box padded by 10% and made square, inside the photo;
6. **one-piece check:** a single region whose box covers more than 70% of the raw mask's box also
   gets the whole-photo crop, since a salad or fried rice often forms one connected blob.

"Nearest" is the distance between centroids. Masks go back to the photo's resolution for the
portion step and are kept in memory only.

**Known limit of v1:** two foods touching (rice under curry) form one region; the decision rules
send uncertain regions to the fallback, which can name several foods inside one (prd/03 §5.3).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

WORK_SIZE = 512
MIN_SHARE = 0.06
MAX_REGIONS = 6
PAD = 0.10
ONE_PIECE_COVER = 0.70


@dataclass
class Region:
    segment_no: int
    mask: np.ndarray  # bool, the photo's H×W
    bbox: tuple[float, float, float, float]  # x, y, w, h as fractions of the photo
    crop: tuple[int, int, int, int]  # left, top, right, bottom in pixels, square
    area_px: int
    area_share: float


@dataclass
class Regions:
    regions: list[Region]
    food_mask: np.ndarray
    whole_image: bool  # the one-piece check: classify the whole photo too


def _merge(labels: np.ndarray, small: int, keep: list[int], centroids: np.ndarray) -> None:
    """Relabel component `small` as the kept component with the nearest centroid."""
    others = [k for k in keep if k != small]
    if not others:
        return
    distances = [float(np.linalg.norm(centroids[small] - centroids[k])) for k in others]
    labels[labels == small] = others[int(np.argmin(distances))]


def split(
    food_mask: np.ndarray, min_share: float = MIN_SHARE, max_regions: int = MAX_REGIONS
) -> Regions:
    """Split a food mask (bool, any resolution) into at most `max_regions` food regions."""
    height, width = food_mask.shape
    work = cv2.resize(
        food_mask.astype(np.uint8), (WORK_SIZE, WORK_SIZE), interpolation=cv2.INTER_NEAREST
    )
    work = cv2.morphologyEx(
        work, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    )
    work = cv2.morphologyEx(
        work, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    )
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(work, connectivity=8)
    total = int(stats[1:, cv2.CC_STAT_AREA].sum())
    if total == 0:
        return Regions([], food_mask.astype(bool), whole_image=False)

    def areas() -> dict[int, int]:
        ids, sizes = np.unique(labels[labels > 0], return_counts=True)
        return dict(zip(ids.tolist(), sizes.tolist(), strict=True))

    current = areas()
    big = [k for k, a in current.items() if a >= min_share * total]
    if not big:
        big = [max(current, key=lambda k: current[k])]
    for k in sorted(current, key=lambda k: current[k]):
        if k not in big:
            _merge(labels, k, big, centroids)
    while len(current := areas()) > max_regions:
        smallest = min(current, key=lambda k: current[k])
        _merge(labels, smallest, list(current), centroids)

    full = cv2.resize(labels.astype(np.int32), (width, height), interpolation=cv2.INTER_NEAREST)
    food = full > 0
    food_area = int(food.sum())
    regions = []
    for number, k in enumerate(sorted(areas(), key=lambda k: -areas()[k])):
        mask = full == k
        ys, xs = np.nonzero(mask)
        x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
        regions.append(
            Region(
                segment_no=number,
                mask=mask,
                bbox=(x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height),
                crop=square_crop((x0, y0, x1, y1), width, height),
                area_px=int(mask.sum()),
                area_share=round(float(mask.sum()) / food_area, 4) if food_area else 0.0,
            )
        )
    whole = False
    if len(regions) == 1:
        # Against the raw mask's box, specks included: one blob spanning most of where food
        # was seen is one mixed dish, worth classifying as a whole too.
        ys, xs = np.nonzero(food_mask)
        food_box = (int(xs.max()) - int(xs.min()) + 1) * (int(ys.max()) - int(ys.min()) + 1)
        _, _, w, h = regions[0].bbox
        whole = food_box > 0 and (w * width * h * height) / food_box > ONE_PIECE_COVER
    return Regions(regions, food, whole_image=whole)


def square_crop(
    box: tuple[int, int, int, int], width: int, height: int
) -> tuple[int, int, int, int]:
    """The box padded by 10% on each side and squared, kept inside the photo."""
    x0, y0, x1, y1 = box
    side = max(x1 - x0, y1 - y0) * (1 + 2 * PAD)
    side = min(side, width, height)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    left = int(round(min(max(cx - side / 2, 0), width - side)))
    top = int(round(min(max(cy - side / 2, 0), height - side)))
    return left, top, left + int(round(side)), top + int(round(side))
