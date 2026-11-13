"""The check-in upload's verdict, `pose.judge` (prd/07 §4.2, B5 amended 2026-11-13).

Any failed check rejects, and every failed check is listed so one retake can fix them all. No
rule asks which way the person faces: the two that did refused correct side and back photos on a
real iPhone 12, and the frames that tripped them are pinned here as passing.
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


def test_no_person_and_two_people_are_rejected() -> None:
    none = pose.judge(grey(), [], "front", {}, T)
    two = pose.judge(grey(), [standing_pose("front")] * 2, "front", {}, T)
    assert none == pose.Judgement(pose.Verdict("no_person", "one_person"), ("one_person",))
    assert two == pose.Judgement(pose.Verdict("multiple_people", "one_person"), ("one_person",))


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
    assert got.rejected == pose.Verdict("pose_invalid", "step_closer")  # the first one
    assert got.checks == ("step_closer", "arms_away", "light", "phone_upright")


@pytest.mark.parametrize(
    ("capture", "level", "reason", "check"),
    [
        ({"pitch_deg": 9.0}, 128, "too_tilted", "phone_upright"),
        ({}, 20, "too_dark", "light"),
    ],
)
def test_each_failure_has_its_rejection_reason(capture, level, reason, check) -> None:  # type: ignore[no-untyped-def]
    got = pose.judge(grey(level), [standing_pose("front")], "front", capture, T)
    assert got.rejected == pose.Verdict(reason, check) and got.checks == (check,)


def test_tilt_is_judged_only_when_the_photo_carries_it() -> None:
    f = [standing_pose("front")]
    assert pose.judge(grey(), f, "front", {}, T).rejected is None  # camera app or library
    assert pose.judge(grey(), f, "front", {"pitch_deg": 3.5}, T).rejected is None  # within ±3.6°
    assert pose.judge(grey(), f, "front", {"pitch_deg": 9.0}, T).checks == ("phone_upright",)


def test_a_cut_off_body_is_rejected() -> None:
    f = standing_pose("front")
    got = pose.judge(grey(), [seen(f, 0.1, 27, 28)], "front", {}, T)
    assert got.rejected == pose.Verdict("pose_invalid", "whole_body")
