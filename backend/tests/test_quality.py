"""The photo checks in the API process (prd/03 §3.1, GP2 FR03), now without OpenCV (F18)."""

import io

import numpy as np
import pytest
from PIL import Image, ImageFilter

from app.recognition.quality import ImageRejected, laplacian_variance, load_image


def _encode(image: Image.Image, fmt: str = "JPEG") -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    return buffer.getvalue()


def _textured(width: int = 800, height: int = 600, low: int = 30, high: int = 220) -> Image.Image:
    rng = np.random.default_rng(0)
    return Image.fromarray(rng.integers(low, high, size=(height, width, 3), dtype=np.uint8))


def test_the_numpy_laplacian_equals_opencvs():
    cv2 = pytest.importorskip("cv2")
    gray = np.asarray(_textured().convert("L"))
    assert laplacian_variance(gray) == pytest.approx(float(cv2.Laplacian(gray, cv2.CV_64F).var()))


def test_a_good_photo_passes_as_rgb():
    assert load_image(_encode(_textured())).mode == "RGB"


@pytest.mark.parametrize(
    ("make", "code"),
    [
        (lambda: b"", "IMAGE_BAD_FORMAT"),
        (lambda: b"%PDF-1.4 not an image", "IMAGE_BAD_FORMAT"),
        (lambda: _encode(_textured(), "GIF"), "IMAGE_BAD_FORMAT"),
        (lambda: _encode(_textured(320, 240)), "IMAGE_TOO_SMALL"),
        (lambda: b"x" * (10 * 1024 * 1024 + 1), "IMAGE_TOO_LARGE"),
        (lambda: _encode(Image.new("RGB", (800, 600), (5, 5, 5))), "IMAGE_POOR_LIGHTING"),
        (lambda: _encode(Image.new("RGB", (800, 600), (250, 250, 250))), "IMAGE_POOR_LIGHTING"),
        (lambda: _encode(_textured().filter(ImageFilter.GaussianBlur(12))), "IMAGE_TOO_BLURRY"),
    ],
    ids=["empty", "pdf", "gif", "small", "large", "dark", "bright", "blurry"],
)
def test_unusable_photos_are_rejected_with_their_code(make, code):
    with pytest.raises(ImageRejected) as rejected:
        load_image(make())
    assert rejected.value.code == code
