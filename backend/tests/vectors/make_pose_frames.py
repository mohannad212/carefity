"""Writes `pose_frames_v1.json`: recorded landmark frames for the §4.2 checks (prd/07 §4.2, B5).

    python -m tests.vectors.make_pose_frames      # from backend/

The phone (Jest, `mobile/src/features/progress/capture/checks.ts`, tolerance 1.0) and the
server (`app/body/checkins/pose.py`, tolerance 1.2) read the same frames. Every frame below
states its expected verdict **by hand**, for both tolerances, and this script refuses to write
a frame the server judges differently, so the file is a spec, not a copy of the server's
answers. Light isn't here: the phone measures it from the camera's own statistics and the
server from the stored image, so each side tests it on its own.

Frames start from a person standing in the guided pose (`analyzer.standing_pose`) and change
one thing. Every frame is 1536 × 2048 (a 3:4 portrait photo).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image

from app.body.checkins import pose
from app.body.checkins.analyzer import Landmark, View, standing_pose

OUT = Path(__file__).with_name("pose_frames_v1.json")
SIZE = (1536, 2048)
NAMES = {"nose": 0, "l_shoulder": 11, "r_shoulder": 12, "l_wrist": 15, "r_wrist": 16,
         "l_hip": 23, "r_hip": 24, "l_ankle": 27, "r_ankle": 28}  # fmt: skip
Verdict = tuple[str, str] | None  # (reason, check), None = passes


def moved(p: list[Landmark], **points: tuple[float, float]) -> list[Landmark]:
    out = list(p)
    for name, (x, y) in points.items():
        out[NAMES[name]] = replace(out[NAMES[name]], x=x, y=y)
    return out


def seen(p: list[Landmark], visibility: float, *indices: int) -> list[Landmark]:
    out = list(p)
    for i in indices:
        out[i] = replace(out[i], visibility=visibility)
    return out


def tall(p: list[Landmark], nose_y: float, ankle_y: float) -> list[Landmark]:
    return moved(p, nose=(p[0].x, nose_y), l_ankle=(p[27].x, ankle_y), r_ankle=(p[28].x, ankle_y))


F, S, B = standing_pose("front"), standing_pose("side"), standing_pose("back")
INVALID = "pose_invalid"

# name, view, poses, capture, expected on the phone (t 1.0), expected on the server (t 1.2)
CASES: list[tuple[str, View, list[list[Landmark]], dict[str, float], Verdict, Verdict]] = [
    ("front, the guided pose", "front", [F], {}, None, None),
    ("side, the guided pose", "side", [S], {}, None, None),
    ("back, the guided pose", "back", [B], {}, None, None),
    ("nobody", "front", [], {}, ("no_person", "one_person"), ("no_person", "one_person")),
    ("two people", "front", [F, F], {}, ("multiple_people", "one_person"),
     ("multiple_people", "one_person")),
    ("an ankle hidden", "front", [seen(F, 0.4, 27)], {}, (INVALID, "whole_body"),
     (INVALID, "whole_body")),
    ("an ankle half seen (0.55)", "front", [seen(F, 0.55, 27)], {}, (INVALID, "whole_body"), None),
    ("the feet cut off", "front", [moved(F, l_ankle=(0.56, 0.99))], {}, (INVALID, "whole_body"),
     (INVALID, "whole_body")),
    ("far away (40 % of the height)", "front", [tall(F, 0.15, 0.55)], {}, (INVALID, "step_closer"),
     (INVALID, "step_closer")),
    ("a little far (55 %)", "front", [tall(F, 0.15, 0.70)], {}, (INVALID, "step_closer"), None),
    ("a little close (90 %)", "front", [tall(F, 0.05, 0.95)], {}, (INVALID, "step_back"), None),
    ("the phone tilted 3.5°", "front", [F], {"pitch_deg": 3.5}, ("too_tilted", "phone_upright"),
     None),
    ("the phone tilted 4°", "front", [F], {"roll_deg": -4.0}, ("too_tilted", "phone_upright"),
     ("too_tilted", "phone_upright")),
    ("shoulders 5.5° off level", "front", [moved(F, l_shoulder=(0.58, 0.26156))], {},
     (INVALID, "shoulders_level"), None),
    ("shoulders 18° off level", "front", [moved(F, l_shoulder=(0.58, 0.29))], {},
     (INVALID, "shoulders_level"), (INVALID, "shoulders_level")),
    ("arms pinned to the sides", "front", [moved(F, l_wrist=(0.56, 0.50), r_wrist=(0.44, 0.50))],
     {}, (INVALID, "arms_away"), (INVALID, "arms_away")),
    ("arms out like a T", "front", [moved(F, l_wrist=(0.85, 0.28))], {}, (INVALID, "arms_away"),
     (INVALID, "arms_away")),
    ("feet together", "front", [moved(F, l_ankle=(0.505, 0.88), r_ankle=(0.495, 0.88))], {},
     (INVALID, "feet_hip_width"), (INVALID, "feet_hip_width")),
    ("feet far apart", "front", [moved(F, l_ankle=(0.66, 0.88), r_ankle=(0.34, 0.88))], {},
     (INVALID, "feet_hip_width"), (INVALID, "feet_hip_width")),
    ("facing away on the front view", "front", [B], {}, (INVALID, "whole_body"),
     (INVALID, "whole_body")),
    ("facing the camera on the back view", "back", [F], {}, (INVALID, "turn_around"),
     (INVALID, "turn_around")),
    ("facing the camera on the side view", "side", [F], {}, (INVALID, "turn_to_side"),
     (INVALID, "turn_to_side")),
    ("side, the shoulders open", "side", [moved(S, l_shoulder=(0.56, 0.25),
                                                r_shoulder=(0.44, 0.25))], {},
     (INVALID, "turn_to_side"), (INVALID, "turn_to_side")),
    ("side, the arms behind", "side", [moved(S, l_wrist=(0.55, 0.5), r_wrist=(0.55, 0.5))], {},
     (INVALID, "arms_forward"), (INVALID, "arms_forward")),
]  # fmt: skip


def _verdict(v: pose.Verdict | None) -> Verdict:
    return None if v is None else (v.reason, v.check)


def _json(v: Verdict) -> dict[str, str] | None:
    return None if v is None else {"reason": v[0], "check": v[1]}


def build() -> dict[str, Any]:
    grey = Image.new("RGB", SIZE, (130, 130, 130))  # light passes; it isn't what's tested here
    cases = []
    for name, view, poses, capture, phone, server in CASES:
        for t, expected in ((1.0, phone), (1.2, server)):
            got = _verdict(pose.check(grey, poses, view, capture, t))
            if got != expected:
                raise SystemExit(f"{name!r} at tolerance {t}: the server says {got}, "
                                 f"the frame says {expected}")  # fmt: skip
        cases.append({
            "name": name, "view": view, "capture": capture,
            "poses": [[[round(p.x, 5), round(p.y, 5), round(p.visibility, 3)] for p in lm]
                      for lm in poses],
            "phone": _json(phone), "server": _json(server),
        })  # fmt: skip
    return {
        "version": 1,
        "source": "prd/07 §4.2; the phone at tolerance 1.0, the server at POSE_SERVER_TOLERANCE"
        " 1.2",
        "frame": {"width": SIZE[0], "height": SIZE[1]},
        "light": {"person": 130, "background": 130},
        "cases": cases,
    }


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {OUT} ({len(CASES)} frames)")
