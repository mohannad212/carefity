"""The check-in upload's verdict, `pose.judge` (prd/07 §4.2, B5 amended 2026-11-13).

Only no person or more than one person rejects; every other failed check is advice on a photo
that is kept. No rule asks which way the person faces: the two that did refused correct side and
back photos on a real iPhone 12, and the frames that tripped them are pinned here as passing.
"""

from __future__ import annotations

import pytest
from PIL import Image

from app.body.checkins import pose
from app.body.checkins.analyzer import Landmark, standing_pose
from tests.vectors.make_pose_frames import CASES, moved, seen, tall

T = 1.2  # POSE_SERVER_TOLERANCE
SIZE = (1536, 2048)


def grey(level: int = 128) -> Image.Image:
    return Image.new("RGB", SIZE, (level, level, level))


def frame(check: str) -> tuple[str, list[list[Landmark]]]:
    """The vectors' frame that the old blocking rules refused with `check`."""
    name, view, poses, *_ = next(c for c in CASES if c[5] and c[5][1] == check)
    return view, poses


@pytest.mark.parametrize("view", ["front", "side", "back"])
def test_the_guided_poses_pass_cleanly(view: str) -> None:
    assert pose.judge(grey(), [standing_pose(view)], view, {}, T) == pose.Judgement(None, ())


def test_no_person_and_two_people_are_the_only_pose_rejections() -> None:
    none = pose.judge(grey(), [], "front", {}, T)
    two = pose.judge(grey(), [standing_pose("front")] * 2, "front", {}, T)
    assert none.rejected == pose.Verdict("no_person", "one_person")
    assert two.rejected == pose.Verdict("multiple_people", "one_person")


@pytest.mark.parametrize("check", ["turn_to_side", "arms_forward"])
def test_a_side_photo_is_never_refused_for_its_direction(check: str) -> None:
    view, poses = frame(check)
    assert view == "side"
    assert pose.judge(grey(), poses, "side", {}, T) == pose.Judgement(None, ())


def test_a_back_photo_with_a_visible_nose_passes() -> None:
    # MediaPipe often still reports the nose from behind: "Turn around" fired on a real back photo
    view, poses = frame("turn_around")
    assert view == "back"
    assert pose.judge(grey(), poses, "back", {}, T) == pose.Judgement(None, ())


def test_every_failed_check_is_listed_in_the_specs_order() -> None:
    f = standing_pose("front")
    off = moved(tall(f, 0.30, 0.50), l_wrist=(f[11].x, f[15].y), r_wrist=(f[12].x, f[16].y))
    got = pose.judge(grey(20), [off], "front", {"roll_deg": -9.0}, T)
    assert got.rejected is None
    assert got.warnings == ("step_closer", "arms_away", "light", "phone_upright")


def test_tilt_is_advice_only_when_the_photo_carries_it() -> None:
    f = [standing_pose("front")]
    assert pose.judge(grey(), f, "front", {}, T).warnings == ()  # camera app or library
    assert pose.judge(grey(), f, "front", {"pitch_deg": 3.5}, T).warnings == ()  # within ±3.6°
    assert pose.judge(grey(), f, "front", {"pitch_deg": 9.0}, T).warnings == ("phone_upright",)


def test_a_cut_off_body_is_advice() -> None:
    f = standing_pose("front")
    got = pose.judge(grey(), [seen(f, 0.1, 27, 28)], "front", {}, T)
    assert got.rejected is None and got.warnings[0] == "whole_body"
