"""M7 S4, the pure parts of the check-in pipeline (prd/07 §4.2-§4.5, B5-B8, PR-2).

The poses start from `analyzer.standing_pose`, which passes every rule, and change one thing.
"""

from __future__ import annotations

import io
from dataclasses import replace

import pytest
from PIL import Image, ImageFilter, ImageStat

from app.body.checkins import analyzer, moderation, pose, redact, service
from app.body.checkins.analyzer import (
    AnalyzerUnavailable,
    BodyAnalysis,
    Landmark,
    StubAnalyzerInProduction,
    View,
    standing_pose,
)
from app.config import settings
from app.core.problems import ApiError
from app.media import make_token, read_token

W, H = 1536, 2048
T = 1.2


def grey(level: int = 130, size: tuple[int, int] = (W, H)) -> Image.Image:
    return Image.new("RGB", size, (level, level, level))


def moved(p: list[Landmark], **points: tuple[float, float]) -> list[Landmark]:
    """`p` with named landmarks moved, e.g. moved(p, l_wrist=(0.6, 0.5))."""
    index = {"nose": 0, "l_shoulder": 11, "r_shoulder": 12, "l_wrist": 15, "r_wrist": 16,
             "l_hip": 23, "r_hip": 24, "l_ankle": 27, "r_ankle": 28}  # fmt: skip
    out = list(p)
    for name, (x, y) in points.items():
        out[index[name]] = replace(out[index[name]], x=x, y=y)
    return out


def verdict(p: list[Landmark], view: str = "front", image: Image.Image | None = None,
            capture: dict | None = None, t: float = T) -> pose.Verdict | None:  # fmt: skip
    return pose.check(image or grey(), [p], view, capture or {}, t)  # type: ignore[arg-type]


# ---- G1: the server pose check ------------------------------------------------------------


@pytest.mark.parametrize("view", ["front", "side", "back"])
def test_the_guided_pose_passes_for_its_view(view: str) -> None:
    assert verdict(standing_pose(view), view) is None  # type: ignore[arg-type]


def test_the_wrong_view_is_caught() -> None:
    assert verdict(standing_pose("front"), "side") == pose.Verdict("pose_invalid", "turn_to_side")
    assert verdict(standing_pose("front"), "back") == pose.Verdict("pose_invalid", "turn_around")
    assert verdict(standing_pose("back"), "front") == pose.Verdict("pose_invalid", "whole_body")


def test_nobody_and_two_people() -> None:
    assert pose.check(grey(), [], "front", {}, T) == pose.Verdict("no_person", "one_person")
    two = [standing_pose("front"), standing_pose("front")]
    assert pose.check(grey(), two, "front", {}, T) == pose.Verdict("multiple_people", "one_person")


def test_whole_body_needs_the_ankles_visible_and_inside_the_frame() -> None:
    p = standing_pose("front")
    hidden = list(p)
    hidden[27] = replace(hidden[27], visibility=0.4)
    assert verdict(hidden) == pose.Verdict("pose_invalid", "whole_body")
    assert verdict(moved(p, l_ankle=(0.56, 0.99))) == pose.Verdict("pose_invalid", "whole_body")
    # 0.55 visibility fails the phone's 0.6 but passes the server's 0.6 / 1.2 = 0.5
    soft = list(p)
    soft[27] = replace(soft[27], visibility=0.55)
    assert verdict(soft) is None and verdict(soft, t=1.0) is not None


def test_distance_too_far_and_too_close_with_the_tolerance() -> None:
    p = standing_pose("front")  # nose 0.15, ankles 0.88: 73 % of the height

    def at(height: float) -> list[Landmark]:
        return moved(p, l_ankle=(0.56, 0.15 + height), r_ankle=(0.44, 0.15 + height))

    assert verdict(at(0.40)) == pose.Verdict("pose_invalid", "step_closer")
    assert verdict(at(0.55)) is None  # under the phone's 60 %, over 60 % / 1.2 = 50 %
    assert verdict(at(0.55), t=1.0) == pose.Verdict("pose_invalid", "step_closer")
    near = moved(p, nose=(0.5, 0.05), l_ankle=(0.56, 0.95), r_ankle=(0.44, 0.95))  # 90 %
    assert verdict(near, t=1.0) == pose.Verdict("pose_invalid", "step_back")  # > 85 %
    assert verdict(near) is None  # ≤ min(85 % × 1.2, 97 %)


def test_the_phone_must_be_upright() -> None:
    p = standing_pose("front")
    assert verdict(p, capture={"pitch_deg": 3.5, "roll_deg": -1}) is None  # 3° × 1.2 = 3.6°
    assert verdict(p, capture={"pitch_deg": 3.7}) == pose.Verdict("too_tilted", "phone_upright")
    assert verdict(p, capture={"roll_deg": -4}) == pose.Verdict("too_tilted", "phone_upright")
    assert verdict(p, capture={"pitch_deg": 3.5}, t=1.0) == pose.Verdict(
        "too_tilted", "phone_upright"
    )


def test_front_shoulders_level_arms_away_feet_apart() -> None:
    p = standing_pose("front")
    # shoulders tilted: 0.04 × 2048 px over 0.16 × 1536 px = 18°
    assert verdict(moved(p, l_shoulder=(0.58, 0.29))) == pose.Verdict(
        "pose_invalid", "shoulders_level"
    )
    # arms pinned to the sides
    pinned = moved(p, l_wrist=(0.56, 0.50), r_wrist=(0.44, 0.50))
    assert verdict(pinned) == pose.Verdict("pose_invalid", "arms_away")
    # arms out like a T
    wide = moved(p, l_wrist=(0.85, 0.28))
    assert verdict(wide) == pose.Verdict("pose_invalid", "arms_away")
    # feet together, then far apart
    together = moved(p, l_ankle=(0.505, 0.88), r_ankle=(0.495, 0.88))
    assert verdict(together) == pose.Verdict("pose_invalid", "feet_hip_width")
    apart = moved(p, l_ankle=(0.66, 0.88), r_ankle=(0.34, 0.88))
    assert verdict(apart) == pose.Verdict("pose_invalid", "feet_hip_width")


def test_side_profile_and_arms_forward() -> None:
    p = standing_pose("side")
    open_shoulders = moved(p, l_shoulder=(0.56, 0.25), r_shoulder=(0.44, 0.25))
    assert verdict(open_shoulders, "side") == pose.Verdict("pose_invalid", "turn_to_side")
    behind = moved(p, l_wrist=(0.55, 0.5), r_wrist=(0.55, 0.5))  # facing left, wrists behind
    assert verdict(behind, "side") == pose.Verdict("pose_invalid", "arms_forward")


def test_light_too_dark_too_bright_and_backlit() -> None:
    p = standing_pose("front")
    assert verdict(p, image=grey(60)) == pose.Verdict("too_dark", "light")  # < 80 / 1.2
    assert verdict(p, image=grey(70)) is None and verdict(p, image=grey(70), t=1.0) is not None
    assert verdict(p, image=grey(250)) == pose.Verdict("too_dark", "light")
    window = grey(255)
    x0, y0, x1, y1 = pose._person_box(p)
    window.paste((120, 120, 120), (int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)))
    assert verdict(p, image=window) == pose.Verdict("too_dark", "backlit")


# ---- G1: moderation ------------------------------------------------------------------------


def _scored(score: float | None, model: str | None = None) -> BodyAnalysis:
    models = {"body_moderation": model} if model else {}
    return BodyAnalysis([standing_pose("front")], [], score, models)


def test_moderation_rejects_at_the_threshold_and_passes_just_under() -> None:
    assert moderation.decide(_scored(0.80), 0.80).rejected
    assert not moderation.decide(_scored(0.7999), 0.80).rejected
    assert settings.moderation_nsfw_min == 0.80
    assert (
        moderation.decide(_scored(0.95)).rejected and not moderation.decide(_scored(0.1)).rejected
    )


def test_no_score_or_an_unpinned_model_is_never_a_pass() -> None:
    with pytest.raises(AnalyzerUnavailable):
        moderation.decide(_scored(None))
    with pytest.raises(AnalyzerUnavailable):
        moderation.decide(_scored(0.01, "SomeoneElse/nsfw@v2"))
    assert not moderation.decide(_scored(0.01, "Marqo/nsfw-image-detection-384@abc")).rejected
    assert moderation.rules()["licence"] == "Apache-2.0"


# ---- G1: the blur --------------------------------------------------------------------------


def checkerboard(size: tuple[int, int] = (W, H), cell: int = 6) -> Image.Image:
    image = Image.new("L", size)
    image.putdata([255 * (((x // cell) + (y // cell)) % 2) for y in range(size[1])
                   for x in range(size[0])])  # fmt: skip
    return image.convert("RGB")


def _px(box: analyzer.Box) -> tuple[int, int, int, int]:
    return int(box[0] * W), int(box[1] * H), int(box[2] * W), int(box[3] * H)


@pytest.mark.parametrize("view", ["front", "side", "back"])
def test_the_head_is_blurred_on_every_view_beyond_recovery(view: str) -> None:
    p = standing_pose(view)  # type: ignore[arg-type]
    head = redact.head_region(p, (W, H))
    x0, y0, x1, y1 = _px(head)
    # it covers every head landmark, and at least 15 % of the person's height
    for lm in p[:11]:
        assert x0 <= lm.x * W <= x1 and y0 <= lm.y * H <= y1
    assert (y1 - y0) >= 0.15 * (0.90 - 0.14) * H - 2

    original = checkerboard()
    out = redact.blur(original, redact.regions(p, [], view, (W, H)))  # type: ignore[arg-type]
    before = original.crop((x0, y0, x1, y1)).convert("L")
    after = out.crop((x0, y0, x1, y1)).convert("L")
    assert ImageStat.Stat(before).stddev[0] > 100
    assert ImageStat.Stat(after).stddev[0] < 15  # the pattern is gone...
    sharpened = after.filter(ImageFilter.UnsharpMask(radius=4, percent=500, threshold=0))
    assert ImageStat.Stat(sharpened).stddev[0] < 40  # ...and sharpening doesn't bring it back
    # outside the head, nothing changed
    assert out.getpixel((10, H - 10)) == original.getpixel((10, H - 10))


def test_face_boxes_are_blurred_on_front_and_side_but_not_back() -> None:
    p = standing_pose("front")
    face = (0.10, 0.10, 0.20, 0.20)  # a face the landmarks didn't place (a second detection)
    assert len(redact.regions(p, [face], "front", (W, H))) == 2
    assert len(redact.regions(p, [face], "side", (W, H))) == 2
    assert len(redact.regions(p, [face], "back", (W, H))) == 1
    grown = redact.regions(p, [face], "front", (W, H))[1]
    assert grown == pytest.approx((0.08, 0.08, 0.22, 0.22))  # enlarged by 40 %


# ---- G1: the image (PR-2) ------------------------------------------------------------------


def _jpeg(image: Image.Image, exif: Image.Exif | None = None, fmt: str = "JPEG") -> bytes:
    out = io.BytesIO()
    image.save(out, fmt, **({"exif": exif} if exif is not None else {}))
    return out.getvalue()


def test_prepare_strips_every_tag_rotates_upright_and_resizes() -> None:
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"
    exif[0x0110] = "Model X"
    exif[0x0112] = 6  # rotate 90° clockwise to display
    exif[0x8825] = {1: "N", 2: (31.0, 57.0, 0.0), 3: "E", 4: (35.0, 55.0, 0.0)}
    raw = _jpeg(Image.new("RGB", (4000, 3000), (120, 130, 140)), exif)
    assert b"PhoneMaker" in raw
    image = service.prepare(raw)
    stored = service.encode(image)
    assert b"PhoneMaker" not in stored and b"Model X" not in stored and b"Exif" not in stored
    again = Image.open(io.BytesIO(stored))
    assert len(again.getexif()) == 0 and "icc_profile" not in again.info
    assert again.size == (1536, 2048)  # upright (portrait) and 2,048 px on the long edge


def test_prepare_refuses_png_garbage_oversize_tiny_and_bombs(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def code(raw: bytes) -> str:
        with pytest.raises(ApiError) as e:
            service.prepare(raw)
        return e.value.code

    assert code(_jpeg(grey(size=(800, 1000)), fmt="PNG")) == "IMAGE_BAD_FORMAT"
    assert code(b"not an image at all") == "IMAGE_BAD_FORMAT"
    assert code(b"\xff\xd8" + b"0" * (8 * 1024 * 1024)) == "IMAGE_TOO_LARGE"
    assert code(_jpeg(grey(size=(300, 400)))) == "IMAGE_TOO_SMALL"
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)  # the guard, on a small file
    assert code(_jpeg(grey(size=(800, 1000)))) == "IMAGE_TOO_LARGE"


# ---- G1: signed media and the stub's guard ------------------------------------------------


def test_media_tokens_verify_expire_after_five_minutes_and_resist_tampering() -> None:
    token = make_token("u/1/checkins/2/front.jpg", now=1_000_000)
    assert read_token(token, now=1_000_000) == "u/1/checkins/2/front.jpg"
    assert read_token(token, now=1_000_000 + 300) == "u/1/checkins/2/front.jpg"
    assert read_token(token, now=1_000_000 + 301) is None
    body, sig = token.split(".")
    other = make_token("u/9/checkins/9/front.jpg", now=1_000_000).split(".")[0]
    assert read_token(f"{other}.{sig}", now=1_000_000) is None  # someone else's key
    assert read_token(f"{body}.{sig[:-2]}AA", now=1_000_000) is None
    assert read_token("garbage", now=1_000_000) is None


def test_production_refuses_the_stub_analyzer(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(settings, "body_analyzer", "stub")
    monkeypatch.setattr(settings, "app_env", "production")
    with pytest.raises(StubAnalyzerInProduction):
        analyzer.from_settings()
    monkeypatch.setattr(settings, "app_env", "development")
    assert isinstance(analyzer.from_settings(), analyzer.StubBodyAnalyzer)


def test_a_malformed_analysis_is_unavailable_not_a_pass() -> None:
    good = {"poses": [{"landmarks": [[0.5, 0.5, 0.9]] * 33}], "faces": [], "nsfw": 0.1}
    assert analyzer.parse(good).nsfw == 0.1
    for bad in ({"poses": [{"landmarks": [[0.5, 0.5, 0.9]] * 32}], "faces": [], "nsfw": 0.1},
                {"poses": [], "faces": []}, {"poses": "x", "faces": [], "nsfw": 0}):  # fmt: skip
        with pytest.raises(AnalyzerUnavailable):
            analyzer.parse(bad)


@pytest.mark.parametrize("view", ["front", "side", "back"])
@pytest.mark.parametrize("size", [(947, 2048), (1152, 2048), (2048, 2048), (2048, 1152)])
def test_the_stub_accepts_every_photo_shape(view: View, size: tuple[int, int]) -> None:
    # The pose rules measure angles in pixels: the stub's pose, drawn for 3:4, failed
    # "arms away" on a 947 x 2048 phone photo until it was fitted to the photo's shape.
    raw = _jpeg(Image.new("RGB", size, (128, 128, 128)))
    done = service.process(raw, view, {}, analyzer.StubBodyAnalyzer())
    assert done.rejection is None
