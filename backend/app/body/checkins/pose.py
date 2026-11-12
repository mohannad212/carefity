"""
app/body/checkins/pose.py
=========================

WHY THIS FILE EXISTS
--------------------
The server is the only place a check-in photo is checked (prd/07 B5, amended 2026-11-13): the
user takes it with the system camera or picks it from the library, so there is no phone-side
check to lean on. Pure functions over landmarks and pixels.

HOW IT WORKS
------------
`judge()` is what a check-in upload runs (prd/07 §4.2). Any failed check rejects the photo, and
every failed check is returned (in the table's order) so the app can list all the fixes for one
retake. No rule asks which way the person faces: the upload's slot names the view.
That rule was dropped because MediaPipe can't judge it reliably (in a true profile it guesses
the far shoulder; from behind it often still reports the nose), so correct side and back
photos were refused.

`check()` is the older, blocking set, kept for the dev Capture lab on the phone and pinned by
the shared vectors (`tests/vectors/pose_frames_v1.json`, `mobile/.../checks.ts`). Check-ins
don't use it. It runs the rules in the order a person would fix them and returns the first
failure as a `Verdict(reason, check)`: `reason` is `PHOTO_REJECTED`'s (prd/02 §3.2), `check`
names the rule so the app shows that hint. With tolerance `t`:

| Check | The server's limit (the phone's is in §4.2) |
|---|---|
| One person | 0 poses → `no_person`, 2 → `multiple_people` |
| Whole body | visibility ≥ 0.6 / t, margin 3% / t (side: the nearer of each pair) |
| Distance | nose-to-ankle 60% / t to min(85% × t, 97%) of the height |
| Upright | pitch and roll ±3° × t, from `capture_meta` (pixels can't show tilt) |
| Front | shoulders ±5° × t, arms 15° / t to 35° × t, ankles 0.6 / t-1.8 × t hips |
| Side | shoulders apart ≤ 15% × t of torso height; wrists not behind the hips |
| Back | the front rules; nose visibility < 0.5 |
| Light | person 80 / t to min(200 × t, 255); background ≤ 40 × t brighter |

Steadiness (1.5 s of stillness) is a live-video rule; one frame can't show it. Light failures
read `too_dark` (the closest of the spec's reasons, and almost always the cause: a window
behind the person), with `check` telling the app which hint to show.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageStat

from app.body.checkins.analyzer import Landmark, Pose, View

NOSE, L_SH, R_SH, L_WR, R_WR, L_HIP, R_HIP = 0, 11, 12, 15, 16, 23, 24
L_KNEE, R_KNEE, L_ANK, R_ANK = 25, 26, 27, 28
BODY = (L_SH, R_SH, L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANK, R_ANK)
PAIRS = ((L_SH, R_SH), (L_HIP, R_HIP), (L_KNEE, R_KNEE), (L_ANK, R_ANK))

VISIBLE = 0.6
MARGIN = 0.03
HEIGHT = (0.60, 0.85)
HEIGHT_CAP = 0.97
TILT_DEG = 3.0
SHOULDER_LEVEL_DEG = 5.0
ARM_DEG = (15.0, 35.0)
FEET_HIP_RATIO = (0.6, 1.8)
SIDE_OVERLAP = 0.15
NOSE_HIDDEN = 0.5
LIGHT = (80.0, 200.0)
BACKLIGHT = 40.0


@dataclass(frozen=True)
class Verdict:
    reason: str  # PHOTO_REJECTED's details.reason
    check: str  # which rule, for the hint


@dataclass(frozen=True)
class Frame:
    width: int
    height: int

    def px(self, p: Landmark) -> tuple[float, float]:
        return p.x * self.width, p.y * self.height


def _angle_deg(dx: float, dy: float) -> float:
    return math.degrees(math.atan2(dy, dx))


def _arm_angle(frame: Frame, pose: Pose, shoulder: int, wrist: int, hip: int) -> float:
    """Degrees between the arm (shoulder→wrist) and the torso's side (shoulder→hip)."""
    sx, sy = frame.px(pose[shoulder])
    wx, wy = frame.px(pose[wrist])
    hx, hy = frame.px(pose[hip])
    a = math.atan2(wx - sx, wy - sy)
    b = math.atan2(hx - sx, hy - sy)
    return abs(math.degrees(a - b))


def _whole_body(pose: Pose, view: View, t: float) -> bool:
    visible, margin = VISIBLE / t, MARGIN / t
    if view == "side":
        points = [max((pose[a], pose[b]), key=lambda p: p.visibility) for a, b in PAIRS]
    else:
        points = [pose[i] for i in BODY]
    if view != "back":
        points.append(pose[NOSE])
    return all(
        p.visibility >= visible and margin <= p.x <= 1 - margin and margin <= p.y <= 1 - margin
        for p in points
    )


def _distance(pose: Pose, t: float) -> str | None:
    lo, hi = HEIGHT[0] / t, min(HEIGHT[1] * t, HEIGHT_CAP)
    height = max(pose[L_ANK].y, pose[R_ANK].y) - pose[NOSE].y
    if height < lo:
        return "step_closer"
    if height > hi:
        return "step_back"
    return None


def _tilted(capture: Mapping[str, Any], t: float) -> bool:
    limit = TILT_DEG * t
    for key in ("pitch_deg", "roll_deg"):
        value = capture.get(key)
        if isinstance(value, (int, float)) and abs(float(value)) > limit:
            return True
    return False


def _front_rules(frame: Frame, pose: Pose, t: float) -> str | None:
    (lx, ly), (rx, ry) = frame.px(pose[L_SH]), frame.px(pose[R_SH])
    tilt = _angle_deg(abs(lx - rx), abs(ly - ry))  # the shoulder line against the horizontal
    if tilt > SHOULDER_LEVEL_DEG * t:
        return "shoulders_level"
    lo, hi = ARM_DEG[0] / t, ARM_DEG[1] * t
    for shoulder, wrist, hip in ((L_SH, L_WR, L_HIP), (R_SH, R_WR, R_HIP)):
        if not lo <= _arm_angle(frame, pose, shoulder, wrist, hip) <= hi:
            return "arms_away"
    hips = abs(frame.px(pose[L_HIP])[0] - frame.px(pose[R_HIP])[0])
    feet = abs(frame.px(pose[L_ANK])[0] - frame.px(pose[R_ANK])[0])
    if hips <= 0 or not FEET_HIP_RATIO[0] / t <= feet / hips <= FEET_HIP_RATIO[1] * t:
        return "feet_hip_width"
    return None


def _side_rules(frame: Frame, pose: Pose, t: float) -> str | None:
    shoulders_y = (pose[L_SH].y + pose[R_SH].y) / 2
    hips_y = (pose[L_HIP].y + pose[R_HIP].y) / 2
    torso = (hips_y - shoulders_y) * frame.height
    apart = abs(pose[L_SH].x - pose[R_SH].x) * frame.width
    if torso <= 0 or apart > SIDE_OVERLAP * t * torso:
        return "turn_to_side"
    mid_shoulder = (pose[L_SH].x + pose[R_SH].x) / 2
    facing = 1.0 if pose[NOSE].x >= mid_shoulder else -1.0
    wrists = (pose[L_WR].x + pose[R_WR].x) / 2
    hips = (pose[L_HIP].x + pose[R_HIP].x) / 2
    if (wrists - hips) * facing < 0:
        return "arms_forward"
    return None


def _person_box(pose: Pose) -> tuple[float, float, float, float]:
    xs = [p.x for p in pose]
    ys = [p.y for p in pose]
    pad_x, pad_y = (max(xs) - min(xs)) * 0.1, (max(ys) - min(ys)) * 0.05
    return (
        max(min(xs) - pad_x, 0.0),
        max(min(ys) - pad_y, 0.0),
        min(max(xs) + pad_x, 1.0),
        min(max(ys) + pad_y, 1.0),
    )


def light(image: Image.Image, pose: Pose) -> tuple[float, float]:
    """Mean luminance of the person's box and of everything around it (0-255)."""
    grey = image.convert("L")
    w, h = grey.size
    x0, y0, x1, y1 = _person_box(pose)
    box = (int(x0 * w), int(y0 * h), max(int(x1 * w), int(x0 * w) + 1),
           max(int(y1 * h), int(y0 * h) + 1))  # fmt: skip
    inner = ImageStat.Stat(grey.crop(box))
    whole = ImageStat.Stat(grey)
    inner_area = (box[2] - box[0]) * (box[3] - box[1])
    outer_area = w * h - inner_area
    person = inner.mean[0]
    if outer_area <= 0:
        return person, person
    background = (whole.sum[0] - inner.sum[0]) / outer_area
    return person, background


def check(
    image: Image.Image, poses: Sequence[Pose], view: View, capture: Mapping[str, Any], t: float
) -> Verdict | None:
    """The first failed rule, or None when the photo can be kept."""
    if not poses:
        return Verdict("no_person", "one_person")
    if len(poses) > 1:
        return Verdict("multiple_people", "one_person")
    pose = poses[0]
    frame = Frame(*image.size)
    if not _whole_body(pose, view, t):
        return Verdict("pose_invalid", "whole_body")
    if hint := _distance(pose, t):
        return Verdict("pose_invalid", hint)
    if _tilted(capture, t):
        return Verdict("too_tilted", "phone_upright")
    if view == "side":
        hint = _side_rules(frame, pose, t)
    else:
        if view == "front" and pose[NOSE].visibility < VISIBLE / t:
            return Verdict("pose_invalid", "face_camera")
        if view == "back" and pose[NOSE].visibility >= NOSE_HIDDEN:
            return Verdict("pose_invalid", "turn_around")
        hint = _front_rules(frame, pose, t)
    if hint:
        return Verdict("pose_invalid", hint)
    person, background = light(image, pose)
    if not LIGHT[0] / t <= person <= min(LIGHT[1] * t, 255.0):
        return Verdict("too_dark", "light")
    if background - person > BACKLIGHT * t:
        return Verdict("too_dark", "backlit")
    return None


# ---- check-in uploads (prd/07 §4.2, B5 amended 2026-11-13) ------------------------------------

# PHOTO_REJECTED's reason for each check (prd/02 §3.2)
REASONS = {"one_person": "no_person", "light": "too_dark", "backlit": "too_dark",
           "phone_upright": "too_tilted"}  # fmt: skip


@dataclass(frozen=True)
class Judgement:
    rejected: Verdict | None  # the first failure (None: the photo is stored)
    checks: tuple[str, ...]  # every failed check, in prd/07 §4.2's order


def judge(
    image: Image.Image, poses: Sequence[Pose], view: View, capture: Mapping[str, Any], t: float
) -> Judgement:
    """A check-in photo's verdict: None when it passes, else the first failure and all of them."""
    if not poses:
        return Judgement(Verdict("no_person", "one_person"), ("one_person",))
    if len(poses) > 1:
        return Judgement(Verdict("multiple_people", "one_person"), ("one_person",))
    pose = poses[0]
    frame = Frame(*image.size)
    failed: list[str] = []
    if not _whole_body(pose, view, t):
        failed.append("whole_body")
    if hint := _distance(pose, t):
        failed.append(hint)
    if view in ("front", "back"):
        failed.extend(_front_failures(frame, pose, t))
    person, background = light(image, pose)
    if not LIGHT[0] / t <= person <= min(LIGHT[1] * t, 255.0):
        failed.append("light")
    if background - person > BACKLIGHT * t:
        failed.append("backlit")
    if _tilted(capture, t):
        failed.append("phone_upright")
    if not failed:
        return Judgement(None, ())
    first = failed[0]
    return Judgement(Verdict(REASONS.get(first, "pose_invalid"), first), tuple(failed))


def _front_failures(frame: Frame, pose: Pose, t: float) -> list[str]:
    """Every front-pose rule that fails (`_front_rules` stops at the first)."""
    out: list[str] = []
    (lx, ly), (rx, ry) = frame.px(pose[L_SH]), frame.px(pose[R_SH])
    if _angle_deg(abs(lx - rx), abs(ly - ry)) > SHOULDER_LEVEL_DEG * t:
        out.append("shoulders_level")
    lo, hi = ARM_DEG[0] / t, ARM_DEG[1] * t
    if any(not lo <= _arm_angle(frame, pose, s, w, h) <= hi
           for s, w, h in ((L_SH, L_WR, L_HIP), (R_SH, R_WR, R_HIP))):  # fmt: skip
        out.append("arms_away")
    hips = abs(frame.px(pose[L_HIP])[0] - frame.px(pose[R_HIP])[0])
    feet = abs(frame.px(pose[L_ANK])[0] - frame.px(pose[R_ANK])[0])
    if hips <= 0 or not FEET_HIP_RATIO[0] / t <= feet / hips <= FEET_HIP_RATIO[1] * t:
        out.append("feet_hip_width")
    return out
