"""The §4.6 harness (prd/07): the scorer and gates on a synthetic set, and the command line.

The photos are made up (a mid-grey frame the pose check's light rule accepts), and a scripted
analyzer stands in for the inference service: it hands back the standing person for the view,
a face box on front and side, and the moderation score each test chooses. Everything after the
analyzer (the pose check, moderation's decision, the blur, the encodes) is the real
`service.process`.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator, Sequence
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from app.body.checkins import redact
from app.body.checkins.analyzer import (
    AnalyzerUnavailable,
    BodyAnalysis,
    View,
    standing_pose,
)
from app.config import settings
from scripts import eval_checkins as ev

TODAY = date(2026, 11, 13)
MODEL = {"body_moderation": "Marqo/nsfw-image-detection-384@sha256:test"}
FACE = (0.47, 0.12, 0.53, 0.18)


class Scripted:
    """The inference service, answering with the next score in line."""

    def __init__(self, scores: Sequence[float], *, people: int = 1, fail_at: int | None = None):
        self.scores = list(scores)
        self.people = people
        self.fail_at = fail_at
        self.calls = 0

    def analyze(self, jpeg: bytes, view: View) -> BodyAnalysis:
        self.calls += 1
        if self.fail_at is not None and self.calls == self.fail_at:
            raise AnalyzerUnavailable("down")
        faces = [] if view == "back" else [FACE]
        return BodyAnalysis([standing_pose(view)] * self.people, faces, self.scores.pop(0), MODEL)


def jpeg(size: tuple[int, int] = (1200, 1600), exif: bool = False) -> bytes:
    image = Image.new("RGB", size, (130, 130, 130))
    image.paste((40, 40, 40), (560, 180, 640, 290))  # something at the head to blur
    out = io.BytesIO()
    if exif:
        meta = Image.Exif()
        meta[0x010F] = "PhoneMaker"  # Make
        image.save(out, "JPEG", exif=meta)
    else:
        image.save(out, "JPEG")
    return out.getvalue()


def make_set(folder: Path, rows: Sequence[dict[str, str]]) -> Path:
    (folder / "photos").mkdir(parents=True)
    with (folder / "manifest.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=ev.COLUMNS)
        writer.writeheader()
        for row in rows:
            full = {c: "" for c in ev.COLUMNS} | row
            writer.writerow(full)
            if not (folder / "photos" / full["photo"]).exists():
                (folder / "photos" / full["photo"]).write_bytes(jpeg(exif=True))
    return folder


def rows(*views: str, clothing: str = "swimwear") -> list[dict[str, str]]:
    return [{"photo": f"p{i:03}.jpg", "view": v, "clothing": clothing, "skin_tone": "monk_5"}
            for i, v in enumerate(views)]  # fmt: skip


def write_review(folder: Path, reviewer: str, answers: dict[str, tuple[str, str]]) -> None:
    (folder / "review").mkdir(exist_ok=True)
    with (folder / "review" / f"review_{reviewer}.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(ev.REVIEW_COLUMNS)
        for photo, (head, ident) in answers.items():
            writer.writerow([photo, head, ident, ""])


def ticks(*ms: float) -> Iterator[float]:
    """A clock for `evaluate`: each photo takes the next duration."""
    t = 0.0
    for d in ms:
        yield t
        t += d / 1000
        yield t


def fake(n: int, *, flagged: int = 0, ms: float = 500.0, view: View = "front",
         clothing: str = "swimwear") -> list[ev.PhotoResult]:  # fmt: skip
    """Results without running anything, for the gate maths."""
    out = []
    for i in range(n):
        case = ev.Case(f"p{i:03}.jpg", view, Path("."), {"clothing": clothing, "skin_tone": "",
                       "build": "", "lighting": ""}, {})  # fmt: skip
        bad = i < flagged
        out.append(ev.PhotoResult(case, 0.9 if bad else 0.1, bad,
                                  {"reason": "nudity", "check": "clothing", "view": view}
                                  if bad else None, ms, reviewable=not bad and view != "back",
                                  covered=None if bad else True))  # fmt: skip
    return out


def all_yes(results: Sequence[ev.PhotoResult]) -> dict[str, dict[str, tuple[bool, bool]]]:
    good = {ev.review_id(r): (True, False) for r in results if r.reviewable}
    return {"a": dict(good), "b": dict(good)}


# ---- G1: the scorer and the gates ---------------------------------------------------------


def test_false_rejection_gate_is_two_percent_at_the_line() -> None:
    at = ev.summarise(fake(200, flagged=4), {}, 0.8)
    assert at["rates"]["false_rejections"] == Fraction(2, 100)
    assert at["gates"]["false_rejections"]
    over = ev.summarise(fake(200, flagged=5), {}, 0.8)
    assert not over["gates"]["false_rejections"]
    assert len(over["flagged"]) == 5


def test_the_gates_pass_together_and_need_200_photos() -> None:
    results = fake(200, flagged=4)
    s = ev.summarise(results, all_yes(results), 0.8)
    assert s["passes"], s["gates"]
    small = fake(199)
    s = ev.summarise(small, all_yes(small), 0.8)
    assert not s["gates"]["set_size"] and not s["passes"]
    assert all(v for k, v in s["gates"].items() if k != "set_size")


def test_no_data_never_passes() -> None:
    s = ev.summarise([], {}, 0.8)
    assert not any(s["gates"].values())
    back_only = fake(200, view="back")  # nothing for the reviewers: the blur gates can't pass
    s = ev.summarise(back_only, all_yes(back_only), 0.8)
    assert not s["gates"]["head_blurred"] and not s["gates"]["not_identifiable"]


def test_p95_gate_is_four_seconds_at_the_line() -> None:
    results = fake(200)
    for r in results[-10:]:  # the slowest 5 % are past the nearest rank
        r.ms = 9000
    results[189].ms = 4000
    s = ev.summarise(results, {}, 0.8)
    assert s["p95_ms"] == 4000 and s["gates"]["p95"]
    results[189].ms = 4001
    assert not ev.summarise(results, {}, 0.8)["gates"]["p95"]


def test_moderation_counts_even_when_the_pose_check_rejected_first(tmp_path: Path) -> None:
    folder = make_set(tmp_path / "set", rows("front", "front"))
    results = ev.evaluate(ev.load(folder), Scripted([0.95, 0.95], people=2))
    s = ev.summarise(results, {}, settings.moderation_nsfw_min)
    assert [r.rejection["reason"] for r in results if r.rejection] == ["multiple_people"] * 2
    assert s["counts"]["false_rejections"] == (2, 2)  # moderation's verdict on its own
    assert [check for _, check in s["pose_rejected"]] == ["one_person", "one_person"]


def test_the_threshold_sweep_names_the_strictest_passing() -> None:
    results = fake(100)
    for r, score in zip(results, [0.97, 0.92, 0.88, 0.71, 0.66], strict=False):
        r.score = score
    s = ev.summarise(results, {}, 0.8)
    swept = dict(s["sweep"])
    assert swept[0.5] == 5 and swept[0.7] == 4 and swept[0.9] == 2 and swept[0.95] == 1
    assert s["strictest_passing"] == 0.9  # 2/100; 0.85 rejects 3
    assert ev.strictest_passing([0.99] * 10) is None


def test_groups_split_the_rate_and_call_out_uneven_ones() -> None:
    results = fake(20, flagged=3, clothing="swimwear") + fake(20, clothing="tshirt")
    for i, r in enumerate(results):
        r.case.groups["skin_tone"] = "monk_8" if i < 10 else "monk_3"
    s = ev.summarise(results, {}, 0.8)
    assert s["by_group"]["clothing"] == {"swimwear": (3, 20), "tshirt": (0, 20)}
    assert s["by_group"]["skin_tone"]["monk_8"] == (3, 10)
    assert ("skin_tone", "monk_8", 3, 10) in s["uneven"]
    assert ("clothing", "swimwear", 3, 20) in s["uneven"]
    assert not any(v == "tshirt" for _, v, _, _ in s["uneven"])
    assert s["by_group"]["build"] == {"(not given)": (3, 40)}


def test_reviewers_must_both_agree_and_cover_every_kept_front_and_side() -> None:
    results = fake(4) + fake(2, view="back")
    ids = [ev.review_id(r) for r in results if r.reviewable]
    assert len(ids) == 4  # the back views aren't reviewed
    good = {i: (True, False) for i in ids}

    s = ev.summarise(results, {"a": good, "b": good}, 0.8)
    assert s["gates"]["head_blurred"] and s["gates"]["not_identifiable"]

    b = good | {ids[0]: (True, True)}  # one reviewer recognised someone
    s = ev.summarise(results, {"a": good, "b": b}, 0.8)
    assert s["gates"]["head_blurred"] and not s["gates"]["not_identifiable"]
    assert s["identifiable"] == [ids[0]]

    b = good | {ids[1]: (False, False)}  # they disagree on the blur
    s = ev.summarise(results, {"a": good, "b": b}, 0.8)
    assert not s["gates"]["head_blurred"] and s["head_failed"] == [ids[1]]

    partial = {k: v for k, v in good.items() if k != ids[2]}  # a photo left out
    s = ev.summarise(results, {"a": good, "b": partial}, 0.8)
    assert s["unreviewed"] == [ids[2]] and not s["gates"]["head_blurred"]

    s = ev.summarise(results, {"a": good}, 0.8)  # the second sheet isn't in yet
    assert len(s["unreviewed"]) == 4 and not s["gates"]["not_identifiable"]


def test_the_real_pipeline_blurs_strips_and_writes_the_review_photos(tmp_path: Path) -> None:
    folder = make_set(tmp_path / "set", rows("front", "side", "back"))
    review = folder / "review"
    results = ev.evaluate(ev.load(folder), Scripted([0.1, 0.1, 0.1]), review)
    assert all(r.rejection is None and r.covered for r in results)
    assert sorted(p.name for p in review.iterdir()) == ["p000.jpg", "p001.jpg"]  # not the back
    stored = Image.open(review / "p000.jpg")
    assert not stored.getexif()  # PR-2: what reviewers see is what's stored
    original = Image.open(folder / "photos" / "p000.jpg").convert("RGB")
    head = (580, 200, 620, 270)  # the dark patch at the head is blurred into the grey
    assert stored.crop(head).getextrema() != original.crop(head).getextrema()


def test_the_pre_check_notices_a_face_left_unblurred(tmp_path: Path, monkeypatch: Any) -> None:
    folder = make_set(tmp_path / "set", rows("front"))
    original = redact.regions
    monkeypatch.setattr(redact, "regions",
                        lambda pose, faces, view, size: original(pose, [], view, size))  # fmt: skip
    face = (0.30, 0.30, 0.40, 0.40)  # a face away from the head landmarks

    class Elsewhere(Scripted):
        def analyze(self, jpeg: bytes, view: View) -> BodyAnalysis:
            a = super().analyze(jpeg, view)
            return BodyAnalysis(a.poses, [face], a.nsfw, a.models)

    [result] = ev.evaluate(ev.load(folder), Elsewhere([0.1]))
    assert result.covered is False
    assert ev.summarise([result], {}, 0.8)["not_covered"] == ["p000.jpg"]


def test_timing_is_per_photo(tmp_path: Path) -> None:
    folder = make_set(tmp_path / "set", rows("front", "side"))
    clock = ticks(1200, 3400)
    results = ev.evaluate(ev.load(folder), Scripted([0.1, 0.1]), clock=lambda: next(clock))
    assert [round(r.ms) for r in results] == [1200, 3400]


def test_the_timing_harness() -> None:
    clock = ticks(*([100] * 19 + [5000]))
    stats = ev.time_pipeline(Scripted([0.1] * 20), 20, jpeg(), clock=lambda: next(clock))
    assert stats["p50_ms"] == pytest.approx(100) and stats["max_ms"] == pytest.approx(5000)
    assert stats["p95_ms"] == pytest.approx(100)  # nearest rank: the 19th of 20
    with pytest.raises(ev.RunError):
        ev.time_pipeline(Scripted([0.99]), 1, jpeg())


# ---- G2: the set format and the command line ----------------------------------------------


@pytest.mark.parametrize(
    ("row", "complaint"),
    [
        ({"photo": "p.jpg", "view": "top", "clothing": "swimwear"}, "view must be"),
        ({"photo": "p.jpg", "view": "front", "clothing": "suit"}, "clothing must be"),
        ({"photo": "p.jpg", "view": "front", "clothing": "loose", "pitch_deg": "flat"},
         "not a number"),
        ({"photo": "", "view": "front", "clothing": "loose"}, "no photo"),
    ],
)  # fmt: skip
def test_cli_refuses_a_malformed_manifest(tmp_path: Path, capsys: Any, row: dict[str, str],
                                          complaint: str) -> None:  # fmt: skip
    folder = tmp_path / "set"
    (folder / "photos").mkdir(parents=True)
    (folder / "photos" / "p.jpg").write_bytes(jpeg())
    with (folder / "manifest.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=ev.COLUMNS)
        writer.writeheader()
        writer.writerow({c: "" for c in ev.COLUMNS} | row)
    code = ev.main(["run", str(folder), "--out", str(tmp_path / "out")], analyzer=Scripted([0.1]))
    err = capsys.readouterr().err
    assert code == 1 and complaint in err and "manifest.csv:2" in err


def test_cli_refuses_duplicates_and_missing_files(tmp_path: Path, capsys: Any) -> None:
    folder = make_set(tmp_path / "set", rows("front") + rows("side"))  # p000 twice
    assert ev.main(["run", str(folder)], analyzer=Scripted([0.1, 0.1])) == 1
    assert "listed twice" in capsys.readouterr().err
    other = make_set(tmp_path / "other", rows("front"))
    (other / "photos" / "p000.jpg").unlink()
    assert ev.main(["run", str(other)], analyzer=Scripted([0.1])) == 1
    assert "no file" in capsys.readouterr().err


def test_cli_refuses_a_malformed_review(tmp_path: Path, capsys: Any) -> None:
    folder = make_set(tmp_path / "set", rows("front"))
    write_review(folder, "a", {"p000": ("maybe", "no")})
    code = ev.main(["run", str(folder), "--out", str(tmp_path / "out")], analyzer=Scripted([0.1]))
    err = capsys.readouterr().err
    assert code == 1 and "review_a.csv:2 head_blurred" in err


def test_cli_stops_when_the_inference_service_fails(tmp_path: Path, capsys: Any) -> None:
    folder = make_set(tmp_path / "set", rows("front", "side"))
    out = tmp_path / "out"
    code = ev.main(["run", str(folder), "--out", str(out)], analyzer=Scripted([0.1, 0.1],
                   fail_at=2))  # fmt: skip
    assert code == 1 and "failed on p001.jpg" in capsys.readouterr().err
    assert not out.exists()  # no report from half a run


def test_cli_skips_loudly_with_no_set(tmp_path: Path, capsys: Any) -> None:
    out = tmp_path / "out"
    code = ev.main(["run", str(tmp_path / "nothing"), "--out", str(out)], analyzer=Scripted([]))
    assert code == 0
    assert capsys.readouterr().err.startswith("SKIPPED: no check-in test set")
    assert not out.exists()


def test_cli_skips_with_no_inference_service(tmp_path: Path, capsys: Any,
                                             monkeypatch: Any) -> None:  # fmt: skip
    folder = make_set(tmp_path / "set", rows("front"))
    monkeypatch.setattr(ev, "inference_ready", lambda http, url: False)
    assert ev.main(["run", str(folder), "--out", str(tmp_path / "out")]) == 0
    assert "inference service isn't ready" in capsys.readouterr().err


def test_cli_template_is_the_manifest_header(capsys: Any) -> None:
    assert ev.main(["template"]) == 0
    assert capsys.readouterr().out.strip().split(",") == list(ev.COLUMNS)


def test_cli_time_with_the_stub(capsys: Any) -> None:
    assert ev.main(["time", "--n", "2"]) == 0
    assert "StubBodyAnalyzer, 2 runs: p50" in capsys.readouterr().out


def test_cli_run_writes_the_report_review_sheet_and_details(tmp_path: Path, capsys: Any,
                                                            monkeypatch: Any) -> None:  # fmt: skip
    folder = make_set(tmp_path / "set", rows("front", "side", "back"))
    out = tmp_path / "out"
    scores = [0.1234, 0.2345, 0.9123]  # the back view is wrongly rejected
    code = ev.main(["run", str(folder), "--out", str(out)], analyzer=Scripted(scores),
                   today=TODAY)  # fmt: skip
    assert code == 2  # three photos, no reviews: the gates can't pass
    text = (out / "2026-11-13.md").read_text()
    assert "do not pass" in text and "| Set size | 3 |" in text
    assert "Wrongly rejected: p002.jpg (swimwear)" in text
    assert "Reviewers' sheets: none yet; unreviewed photos: 2" in text
    for score in scores:  # no photo's score in the committed report
        assert f"{score:.4f}" not in text and str(score) not in text
    details = (folder / "details-2026-11-13.md").read_text()
    assert all(f"{s:.4f}" in details for s in scores)
    template = (folder / "review" / "review_template.csv").read_text().splitlines()
    assert template == [",".join(ev.REVIEW_COLUMNS), "p000,,,", "p001,,,"]

    # the reviewers fill their sheets in; with the set-size bar lowered, it passes
    for reviewer in ev.REVIEWERS:
        write_review(folder, reviewer, {"p000": ("yes", "no"), "p001": ("yes", "no")})
    monkeypatch.setattr(ev, "MIN_SET", 3)
    code = ev.main(["run", str(folder), "--out", str(out)], analyzer=Scripted([0.1] * 3),
                   today=TODAY)  # fmt: skip
    assert code == 0, capsys.readouterr().out
    assert "**The §4.6 gates pass.**" in (out / "2026-11-13.md").read_text()
