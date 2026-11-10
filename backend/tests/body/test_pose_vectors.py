"""M7 S6: the server's side of the shared pose vectors (prd/07 §4.2, B5; prd/14 §6).

`tests/vectors/pose_frames_v1.json` is read here and by the phone's Jest suite
(`mobile/tests/progress/capture/vectors.test.ts`): both must judge every frame the same way.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from app.body.checkins import pose
from app.body.checkins.analyzer import Landmark
from tests.vectors import make_pose_frames

VECTORS = json.loads((Path(__file__).parents[1] / "vectors" / "pose_frames_v1.json").read_text())
CASES = VECTORS["cases"]


def test_the_vectors_cover_every_rule_and_view() -> None:
    checks = {c[k]["check"] for c in CASES for k in ("phone", "server") if c[k]}
    assert checks >= {"one_person", "whole_body", "step_closer", "step_back", "phone_upright",
                      "shoulders_level", "arms_away", "feet_hip_width", "turn_around",
                      "turn_to_side", "arms_forward"}  # fmt: skip
    assert {c["view"] for c in CASES if c["phone"] is None} == {"front", "side", "back"}
    # the tolerance matters: some frames fail on the phone but pass on the server
    assert sum(1 for c in CASES if c["phone"] and c["server"] is None) >= 5


def test_the_file_is_current() -> None:
    # stale? regenerate: python -m tests.vectors.make_pose_frames
    assert make_pose_frames.build() == VECTORS


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_server_judges_each_frame_as_the_vectors_say(case: dict) -> None:  # type: ignore[type-arg]
    size = (VECTORS["frame"]["width"], VECTORS["frame"]["height"])
    level = VECTORS["light"]["person"]
    image = Image.new("RGB", size, (level, level, level))
    poses = [[Landmark(x, y, v) for x, y, v in p] for p in case["poses"]]
    for tolerance, key in ((1.0, "phone"), (1.2, "server")):
        verdict = pose.check(image, poses, case["view"], case["capture"], tolerance)
        got = None if verdict is None else {"reason": verdict.reason, "check": verdict.check}
        assert got == case[key], f"tolerance {tolerance}"
