"""M7 S5: aligning two check-in photos (prd/07 §4.7, FR-B5: heights within 3 %)."""

from __future__ import annotations

import pytest

from app.body.checkins import align
from app.body.checkins.analyzer import standing_pose


def photo(scale: float = 1.0, dx: float = 0.0, dy: float = 0.0, size=(1536, 2048)) -> dict:  # type: ignore[no-untyped-def]
    """The standing pose, `scale`d about the image centre and shifted, at `size` pixels."""
    marks = [[0.5 + (p.x - 0.5) * scale + dx, 0.5 + (p.y - 0.5) * scale + dy, p.visibility]
             for p in standing_pose("front")]  # fmt: skip
    return {"landmarks": marks, "width": size[0], "height": size[1]}


def _after_crop(p: dict, box: list[float], out_h: float = 1000.0) -> tuple[float, float, float]:  # type: ignore[type-arg]
    """Person height and mid-hip position once the crop is scaled to `out_h` pixels tall."""
    w, h = p["width"], p["height"]
    x0, y0, y1 = box[0] * w, box[1] * h, box[3] * h
    k = out_h / (y1 - y0)
    m = p["landmarks"]
    nose_y = m[0][1] * h
    ankle_y = (m[27][1] + m[28][1]) / 2 * h
    hip_x = (m[23][0] + m[24][0]) / 2 * w
    hip_y = (m[23][1] + m[24][1]) / 2 * h
    return (ankle_y - nose_y) * k, (hip_x - x0) * k, (hip_y - y0) * k


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (photo(), photo()),
        (photo(1.0), photo(0.7)),  # a step further away
        (photo(1.0, dx=0.1), photo(0.85, dx=-0.08, dy=0.03)),  # elsewhere in the frame
        (photo(1.0), photo(0.9, size=(1200, 1600))),  # another phone
        (photo(1.0), photo(0.8, size=(2048, 1536))),  # a landscape photo
    ],
)
def test_aligned_crops_make_the_heights_and_the_hips_match(a: dict, b: dict) -> None:  # type: ignore[type-arg]
    out = align.pair(a, b)
    assert out is not None
    fa, ta = out["from"]["box"], out["to"]["box"]
    for p, box in ((a, fa), (b, ta)):  # the same aspect ratio, in pixels
        w = (box[2] - box[0]) * p["width"]
        h = (box[3] - box[1]) * p["height"]
        assert w / h == pytest.approx(align.ASPECT, rel=0.01)
    ha, xa, ya = _after_crop(a, fa)
    hb, xb, yb = _after_crop(b, ta)
    assert abs(ha - hb) / max(ha, hb) <= 0.03  # FR-B5
    assert xa == pytest.approx(xb, abs=2) and ya == pytest.approx(yb, abs=2)


def test_a_person_near_the_edge_is_padded_not_cropped_differently() -> None:
    near = photo(1.15, dx=0.2)  # close to the camera and off to one side
    out = align.pair(photo(), near)
    assert out is not None and out["to"]["padded"] is True and out["from"]["padded"] is False
    assert out["to"]["box"][2] > 1  # the box runs past the right edge; the app fills it


def test_no_alignment_without_landmarks() -> None:
    assert align.pair(photo(), {"landmarks": None, "width": 100, "height": 100}) is None
    assert align.pair(photo(), None) is None
    assert align.crop([[0.5, 0.5, 1.0]] * 10, 100, 100) is None
