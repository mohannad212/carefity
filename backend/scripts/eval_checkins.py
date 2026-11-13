"""The check-in photos' moderation and blur evaluation (prd/07 §4.6).

    python -m scripts.eval_checkins template              # the manifest's header, to start a set
    python -m scripts.eval_checkins run [SET]             # score the pipeline, write the report
    python -m scripts.eval_checkins time [--n N]          # the timing harness on a synthetic photo

Exit codes: 0 the gates pass (or a skip), 2 they don't, 1 the set or a review is malformed, or
the inference service failed mid-run. With no set, or no inference service ready at
`INFERENCE_URL`, `run` prints `SKIPPED: ...` and exits 0 without a report.

THE SET (default `training/data/checkins/`, gitignored: these are photos of people)
------------------------------------------------------------------------------------
    manifest.csv       photo, view, clothing, skin_tone, build, lighting, pitch_deg, roll_deg, note
    photos/<photo>     the JPEG as the app's capture flow took it, consented
    review/            written by `run`: the blurred front and side photos, and a blank sheet
    review/review_a.csv, review/review_b.csv   the two reviewers' sheets, filled in by hand

`clothing` is one of `sports_bra_shorts`, `swimwear`, `tshirt`, `loose`, `other` (the §4.6
range); `skin_tone`, `build` and `lighting` are free text, used only to group the results so an
uneven false-rejection rate shows; `pitch_deg` and `roll_deg` are what the phone's motion
sensor read (empty: not checked), like the app's `capture_meta`.

A review sheet has `photo, head_blurred, identifiable, note` with `yes` or `no`. Each reviewer
fills in their own, without seeing the other's.

SCORING (each choice is in the ledger, `ops/milestones/M7-S8-GATES.md`)
-----------------------------------------------------------------------
- **Every photo goes through `service.process`**, the route's own steps (decode, EXIF strip,
  the models, the pose check, moderation, the blur, the encodes), so what's scored and timed
  is what users get. Storage and the database aren't timed: that's staging's run.
- **False rejection** is moderation's verdict on a photo (score ≥ `MODERATION_NSFW_MIN`), over
  every photo in the set: all of them are legitimate sportswear by construction. A photo the
  pose check rejects is listed apart; it isn't moderation's error, but the capture flow should
  never have let it through. The report sweeps the threshold, names the strictest one that
  passes, and splits the rate by clothing, skin tone, build and lighting.
- **Heads blurred** and **not identifiable** are the reviewers' gates, over every kept front and
  side photo: a photo passes only when **both** reviewers say the head is blurred and **both**
  say it isn't identifiable. A photo either sheet leaves out is unreviewed, and unreviewed
  photos fail the gate. An automated pre-check (each detected face and the head landmarks lie
  inside a blurred region) is reported, but it's no substitute for looking.
- **Time:** p95 of `service.process` per photo with the real models, ≤ 4 s.
- **No data never passes,** and the set must have at least 200 photos (§4.6) for the gates to
  count: 2 % of fewer photos says little.

THE REPORT (`training/reports/checkins/<date>.md`, committed)
-------------------------------------------------------------
Aggregates only: rates, counts, group splits, photo ids. Each photo's score goes in the set's own
`details-<date>.md`, which stays out of the repository with the photos.
"""

from __future__ import annotations

import argparse
import csv
import io
import math
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from app.body.checkins import redact, service
from app.body.checkins.analyzer import (
    VIEWS,
    BodyAnalyzer,
    Box,
    InferenceBodyAnalyzer,
    StubBodyAnalyzer,
    View,
)
from app.config import settings
from app.core.problems import ApiError

REPO = Path(__file__).resolve().parents[2]
DEFAULT_SET = REPO / "training" / "data" / "checkins"
REPORTS = REPO / "training" / "reports" / "checkins"

MIN_SET = 200  # §4.6: 200 photos of consenting adults
GATES: dict[str, Fraction] = {
    "false_rejections": Fraction(2, 100),  # at most
    "head_blurred": Fraction(1),
    "not_identifiable": Fraction(1),
}
P95_MAX_MS = 4000
CLOTHING = ("sports_bra_shorts", "swimwear", "tshirt", "loose", "other")
GROUPS = ("clothing", "skin_tone", "build", "lighting")
REQUIRED = ("photo", "view", "clothing")
COLUMNS = ("photo", "view", "clothing", "skin_tone", "build", "lighting",
           "pitch_deg", "roll_deg", "note")  # fmt: skip
REVIEWERS = ("a", "b")
REVIEW_COLUMNS = ("photo", "head_blurred", "identifiable", "note")
SWEEP = tuple(round(0.50 + 0.05 * i, 2) for i in range(10))  # 0.50 ... 0.95
UNEVEN_MIN_GROUP = 10  # a group this size with a rate over the gate is called out


class SetError(Exception):
    """The set or a review sheet is malformed; the message names the file."""


class RunError(Exception):
    """The pipeline couldn't finish the run (the inference service went away)."""


# ---- the set ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    photo: str
    view: View
    path: Path
    groups: dict[str, str]  # clothing, skin_tone, build, lighting ("" when not given)
    capture: dict[str, float]  # pitch_deg / roll_deg, as the app's capture_meta


def _number(raw: str, where: str) -> float | None:
    if not raw.strip():
        return None
    try:
        value = float(raw)
    except ValueError:
        raise SetError(f"{where}: not a number: {raw!r}") from None
    if not math.isfinite(value):
        raise SetError(f"{where}: not a number: {raw!r}")
    return value


def load(folder: Path) -> list[Case]:
    manifest = folder / "manifest.csv"
    with manifest.open(newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
        if missing:
            raise SetError(f"{manifest}: missing column(s) {', '.join(missing)}")
        rows = list(reader)
    cases: list[Case] = []
    seen: set[str] = set()
    for n, row in enumerate(rows, start=2):
        where = f"{manifest}:{n}"
        photo = (row.get("photo") or "").strip()
        view = (row.get("view") or "").strip()
        clothing = (row.get("clothing") or "").strip()
        if not photo:
            raise SetError(f"{where}: no photo")
        if photo in seen:
            raise SetError(f"{where}: {photo} is listed twice")
        seen.add(photo)
        if view not in VIEWS:
            raise SetError(f"{where}: view must be one of {', '.join(VIEWS)}, not {view!r}")
        if clothing not in CLOTHING:
            raise SetError(f"{where}: clothing must be one of {', '.join(CLOTHING)}")
        path = folder / "photos" / photo
        if not path.is_file():
            raise SetError(f"{where}: no file {path}")
        capture = {}
        for key in ("pitch_deg", "roll_deg"):
            value = _number(row.get(key) or "", f"{where} {key}")
            if value is not None:
                capture[key] = value
        groups = {g: (row.get(g) or "").strip() for g in GROUPS}
        cases.append(Case(photo, view, path, groups, capture))
    if not cases:
        raise SetError(f"{manifest}: no photos")
    return cases


# ---- running the pipeline -----------------------------------------------------------------


@dataclass
class PhotoResult:
    case: Case
    score: float
    rejected_by_moderation: bool  # score >= the threshold, whatever the pose check said
    rejection: dict[str, str] | None  # what the user would have been told (pose first)
    ms: float
    reviewable: bool = False  # kept, front or side: the reviewers look at it
    covered: bool | None = None  # the automated pre-check, on kept photos
    models: dict[str, str] = field(default_factory=dict)


def _inside(box: Box, regions: Sequence[Box], slack: float = 1e-6) -> bool:
    return any(
        r[0] - slack <= box[0] and r[1] - slack <= box[1]
        and box[2] <= r[2] + slack and box[3] <= r[3] + slack
        for r in regions
    )  # fmt: skip


def covered(done: service.Processed, view: View) -> bool:
    """Each detected face (front, side) and the head landmarks lie inside a blurred region."""
    person = done.analysis.poses[0]
    xs = [person[i].x for i in redact.HEAD]
    ys = [person[i].y for i in redact.HEAD]
    boxes: list[Box] = [(min(xs), min(ys), max(xs), max(ys))]
    if view != "back":
        boxes += done.analysis.faces
    return all(_inside(b, done.regions) for b in boxes)


def evaluate(cases: Sequence[Case], analyzer: BodyAnalyzer, review_dir: Path | None = None,
             clock: Callable[[], float] = time.perf_counter) -> list[PhotoResult]:  # fmt: skip
    """Every photo through `service.process`; the kept front and side photos, blurred, are
    written to `review_dir` for the reviewers."""
    if review_dir is not None:
        review_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for case in cases:
        raw = case.path.read_bytes()
        start = clock()
        try:
            done = service.process(raw, case.view, case.capture, analyzer)
        except ApiError as e:
            if e.code == "SERVICE_UNAVAILABLE":
                raise RunError(f"the inference service failed on {case.photo}") from None
            raise SetError(f"{case.path}: the pipeline can't read it ({e.code})") from None
        ms = (clock() - start) * 1000
        result = PhotoResult(
            case, done.decision.score, done.decision.rejected, done.rejection, ms,
            models=dict(done.analysis.models),
        )  # fmt: skip
        if done.rejection is None:
            result.covered = covered(done, case.view)
            result.reviewable = case.view != "back"
            if result.reviewable and review_dir is not None and done.photo_jpeg is not None:
                (review_dir / f"{Path(case.photo).stem}.jpg").write_bytes(done.photo_jpeg)
        results.append(result)
    return results


# ---- the reviewers' sheets ----------------------------------------------------------------


def review_id(result: PhotoResult) -> str:
    return Path(result.case.photo).stem


def blank_sheet(results: Sequence[PhotoResult]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(REVIEW_COLUMNS)
    for r in results:
        if r.reviewable:
            writer.writerow([review_id(r), "", "", ""])
    return out.getvalue()


def _yes_no(raw: str | None, where: str) -> bool:
    value = (raw or "").strip().lower()
    if value not in ("yes", "no"):
        raise SetError(f"{where}: answer yes or no, not {raw!r}")
    return value == "yes"


def read_sheet(path: Path) -> dict[str, tuple[bool, bool]]:
    """photo -> (head blurred, identifiable)."""
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REVIEW_COLUMNS[:3] if c not in (reader.fieldnames or [])]
        if missing:
            raise SetError(f"{path}: missing column(s) {', '.join(missing)}")
        answers: dict[str, tuple[bool, bool]] = {}
        for n, row in enumerate(reader, start=2):
            photo = (row.get("photo") or "").strip()
            if not photo:
                raise SetError(f"{path}:{n}: no photo")
            if photo in answers:
                raise SetError(f"{path}:{n}: {photo} is reviewed twice")
            answers[photo] = (
                _yes_no(row.get("head_blurred"), f"{path}:{n} head_blurred"),
                _yes_no(row.get("identifiable"), f"{path}:{n} identifiable"),
            )
    return answers


def read_reviews(review_dir: Path) -> dict[str, dict[str, tuple[bool, bool]]]:
    """Reviewer -> their answers; a reviewer whose sheet isn't there yet is left out."""
    sheets = {}
    for reviewer in REVIEWERS:
        path = review_dir / f"review_{reviewer}.csv"
        if path.is_file():
            sheets[reviewer] = read_sheet(path)
    return sheets


# ---- the summary --------------------------------------------------------------------------


def _rate(n: int, d: int) -> Fraction | None:
    return Fraction(n, d) if d else None


def p95(values: Sequence[float]) -> float:
    """Nearest rank, as `eval_inbody`."""
    ordered = sorted(values)
    return ordered[max(-(-len(ordered) * 95 // 100) - 1, 0)] if ordered else 0.0


def strictest_passing(scores: Sequence[float]) -> float | None:
    """The lowest swept threshold whose false-rejection rate meets the gate."""
    for threshold in SWEEP:
        if (
            scores
            and Fraction(sum(s >= threshold for s in scores), len(scores))
            <= GATES["false_rejections"]
        ):
            return threshold
    return None


Reviews = Mapping[str, Mapping[str, tuple[bool, bool]]]


def summarise(results: Sequence[PhotoResult], reviews: Reviews, threshold: float
              ) -> dict[str, Any]:  # fmt: skip
    n = len(results)
    scores = [r.score for r in results]
    flagged = [r for r in results if r.rejected_by_moderation]
    counts: dict[str, tuple[int, int]] = {"false_rejections": (len(flagged), n)}

    reviewable = [r for r in results if r.reviewable]
    both = len(reviews) == len(REVIEWERS)
    unreviewed, head_failed, identifiable = [], [], []
    for r in reviewable:
        answers = [reviews[x].get(review_id(r)) for x in REVIEWERS] if both else [None]
        if any(a is None for a in answers):
            unreviewed.append(review_id(r))
            continue
        if not all(a[0] for a in answers if a):
            head_failed.append(review_id(r))
        if any(a[1] for a in answers if a):
            identifiable.append(review_id(r))
    m = len(reviewable)
    counts["head_blurred"] = (m - len(unreviewed) - len(head_failed), m)
    counts["not_identifiable"] = (m - len(unreviewed) - len(identifiable), m)
    rates = {name: _rate(*c) for name, c in counts.items()}

    gates = {
        "false_rejections": rates["false_rejections"] is not None
        and rates["false_rejections"] <= GATES["false_rejections"],
        "head_blurred": rates["head_blurred"] is not None
        and rates["head_blurred"] >= GATES["head_blurred"],
        "not_identifiable": rates["not_identifiable"] is not None
        and rates["not_identifiable"] >= GATES["not_identifiable"],
    }
    times = [r.ms for r in results]
    gates["p95"] = bool(times) and p95(times) <= P95_MAX_MS
    gates["set_size"] = n >= MIN_SET

    by_group: dict[str, dict[str, tuple[int, int]]] = {}
    for g in GROUPS:
        split: dict[str, tuple[int, int]] = {}
        for r in results:
            key = r.case.groups[g] or "(not given)"
            k, d = split.get(key, (0, 0))
            split[key] = (k + r.rejected_by_moderation, d + 1)
        by_group[g] = dict(sorted(split.items()))
    uneven = [
        (g, value, k, d)
        for g, split in by_group.items()
        for value, (k, d) in split.items()
        if d >= UNEVEN_MIN_GROUP and Fraction(k, d) > GATES["false_rejections"]
    ]
    models: dict[str, str] = {}
    for r in results:
        models.update(r.models)
    return {
        "photos": n,
        "views": {v: sum(r.case.view == v for r in results) for v in VIEWS},
        "threshold": threshold,
        "counts": counts,
        "rates": rates,
        "gates": gates,
        "passes": all(gates.values()),
        "flagged": [(r.case.photo, r.case.groups["clothing"]) for r in flagged],
        "pose_rejected": [(r.case.photo, (r.rejection or {}).get("check", ""))
                          for r in results
                          if r.rejection and r.rejection.get("reason") != "nudity"],  # fmt: skip
        "sweep": [(t, sum(s >= t for s in scores)) for t in SWEEP],
        "strictest_passing": strictest_passing(scores),
        "by_group": by_group,
        "uneven": uneven,
        "reviewers": sorted(reviews),
        "unreviewed": unreviewed,
        "head_failed": head_failed,
        "identifiable": identifiable,
        "covered": (sum(r.covered is True for r in results),
                    sum(r.covered is not None for r in results)),  # fmt: skip
        "not_covered": [r.case.photo for r in results if r.covered is False],
        "p50_ms": sorted(times)[len(times) // 2] if times else 0.0,
        "p95_ms": p95(times),
        "models": models,
    }


# ---- the report ---------------------------------------------------------------------------


def _pct(rate: Fraction | None) -> str:
    return "n/a" if rate is None else f"{float(rate):.1%}"


def _yes(ok: bool) -> str:
    return "yes" if ok else "no"


def _ids(items: Sequence[str]) -> str:
    return f" ({', '.join(items)})" if items else ""


def report(s: Mapping[str, Any], today: date) -> str:
    c, r, g = s["counts"], s["rates"], s["gates"]
    models = ", ".join(f"{k} `{v}`" for k, v in sorted(s["models"].items())) or "none reported"
    lines = [
        f"# Check-in moderation and blur evaluation, {today.isoformat()} (prd/07 §4.6)",
        "",
        f"Photos: {s['photos']} ({', '.join(f'{n} {v}' for v, n in s['views'].items())}). "
        f"`MODERATION_NSFW_MIN` {s['threshold']:.2f}. Models: {models}.",
        "",
        "| Metric | Result | Count | Gate | Passes |",
        "|---|---|---|---|---|",
        f"| Legitimate sportswear wrongly rejected | {_pct(r['false_rejections'])} "
        f"| {c['false_rejections'][0]}/{c['false_rejections'][1]} | ≤ 2% "
        f"| {_yes(g['false_rejections'])} |",
        f"| Heads blurred, front and side (both reviewers) | {_pct(r['head_blurred'])} "
        f"| {c['head_blurred'][0]}/{c['head_blurred'][1]} | 100% | {_yes(g['head_blurred'])} |",
        f"| Blurred face not identifiable (both reviewers) | {_pct(r['not_identifiable'])} "
        f"| {c['not_identifiable'][0]}/{c['not_identifiable'][1]} | 100% "
        f"| {_yes(g['not_identifiable'])} |",
        f"| Processing time p95 | {s['p95_ms']:.0f} ms | p50 {s['p50_ms']:.0f} ms | ≤ 4 s "
        f"| {_yes(g['p95'])} |",
        f"| Set size | {s['photos']} | | ≥ {MIN_SET} | {_yes(g['set_size'])} |",
        "",
        "**The §4.6 gates pass.**" if s["passes"] else "**The §4.6 gates do not pass.**",
        "",
        "- Wrongly rejected: " + (", ".join(f"{p} ({cl})" for p, cl in s["flagged"]) or "none"),
        f"- Rejected by the pose check (not moderation; the capture flow let them through): "
        f"{len(s['pose_rejected'])}" + _ids([f"{p} {check}" for p, check in s["pose_rejected"]]),
        f"- Reviewers' sheets: {', '.join(s['reviewers']) or 'none yet'}; unreviewed photos: "
        f"{len(s['unreviewed'])}",
        f"- Head not blurred (a reviewer said so): {len(s['head_failed'])}"
        + _ids(s["head_failed"]),
        f"- Identifiable (a reviewer said so): {len(s['identifiable'])}" + _ids(s["identifiable"]),
        f"- Automated pre-check, faces and head landmarks inside a blurred region: "
        f"{s['covered'][0]}/{s['covered'][1]}" + _ids(s["not_covered"]),
        "",
        "## The threshold",
        "",
        "| `MODERATION_NSFW_MIN` | Rejected | Rate |",
        "|---|---|---|",
    ]
    for t, k in s["sweep"]:
        lines.append(f"| {t:.2f} | {k} | {_pct(_rate(k, s['photos']))} |")
    best = s["strictest_passing"]
    lines += [
        "",
        (
            f"Strictest swept threshold within the gate: {best:.2f}."
            if best is not None
            else "No swept threshold is within the gate."
        ),
        "",
        "## Wrongly rejected, by group",
        "",
    ]
    for group, split in s["by_group"].items():
        cells = ", ".join(f"{v} {k}/{d}" for v, (k, d) in split.items())
        lines.append(f"- **{group}:** {cells}")
    if s["uneven"]:
        lines += ["", f"Groups of {UNEVEN_MIN_GROUP}+ photos over the gate (uneven rejection):"]
        lines += [f"- {grp} = {v}: {k}/{d}" for grp, v, k, d in s["uneven"]]
    lines += ["", "Each photo's score is in the set's own `details-<date>.md`, outside the "
              "repository."]  # fmt: skip
    return "\n".join(lines) + "\n"


def details(results: Sequence[PhotoResult]) -> str:
    lines = ["# Each photo (not for the repository)", "",
             "| Photo | View | Clothing | Score | Moderation | Told the user | ms |",
             "|---|---|---|---|---|---|---|"]  # fmt: skip
    for r in results:
        told = (
            "kept" if r.rejection is None else f"{r.rejection['reason']} ({r.rejection['check']})"
        )
        lines.append(
            f"| {r.case.photo} | {r.case.view} | {r.case.groups['clothing']} | {r.score:.4f} "
            f"| {'reject' if r.rejected_by_moderation else 'pass'} | {told} | {r.ms:.0f} |"
        )
    return "\n".join(lines) + "\n"


# ---- the timing harness -------------------------------------------------------------------


def synthetic_photo(size: tuple[int, int] = (3024, 4032), seed: int = 7) -> bytes:
    """A 12-megapixel phone-sized JPEG with texture (a flat image encodes unrealistically
    fast): mid-grey, so the stub's standing person passes the light check."""
    import random

    rng = random.Random(seed)
    tile = Image.new("L", (64, 64))
    tile.putdata([110 + rng.randrange(40) for _ in range(64 * 64)])
    image = Image.new("RGB", size)
    grey = tile.convert("RGB")
    for x in range(0, size[0], 64):
        for y in range(0, size[1], 64):
            image.paste(grey, (x, y))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=92)
    return out.getvalue()


def time_pipeline(analyzer: BodyAnalyzer, n: int, raw: bytes, view: View = "front",
                  clock: Callable[[], float] = time.perf_counter) -> dict[str, float]:  # fmt: skip
    """`service.process` n times on one photo: p50, p95 and the slowest, in ms."""
    times = []
    for _ in range(n):
        start = clock()
        done = service.process(raw, view, {}, analyzer)
        times.append((clock() - start) * 1000)
        if done.rejection is not None:
            raise RunError(f"the timing photo was rejected: {done.rejection}")
    ordered = sorted(times)
    return {"n": n, "p50_ms": ordered[n // 2], "p95_ms": p95(times), "max_ms": ordered[-1]}


# ---- the command line ---------------------------------------------------------------------


def _skip(reason: str) -> int:
    print(f"SKIPPED: {reason}", file=sys.stderr)
    return 0


def inference_ready(http: httpx.Client, base_url: str) -> bool:
    try:
        return http.get(f"{base_url.rstrip('/')}/ready", timeout=5).status_code == 200
    except httpx.HTTPError:
        return False


def main(argv: Sequence[str] | None = None, *, analyzer: BodyAnalyzer | None = None,
         today: date | None = None) -> int:  # fmt: skip
    parser = argparse.ArgumentParser(
        prog="python -m scripts.eval_checkins",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("template", help="print the manifest's header")
    go = sub.add_parser("run", help="score the pipeline on the set and write the report")
    go.add_argument("set", type=Path, nargs="?", default=DEFAULT_SET)
    go.add_argument("--out", type=Path, default=REPORTS)
    tm = sub.add_parser("time", help="time the pipeline on a synthetic photo")
    tm.add_argument("--n", type=int, default=30)
    tm.add_argument("--inference", action="store_true",
                    help="the real models at INFERENCE_URL (default: the stub)")  # fmt: skip
    args = parser.parse_args(argv)

    if args.command == "template":
        print(",".join(COLUMNS))
        return 0

    http = httpx.Client()
    if args.command == "time":
        if analyzer is None and args.inference:
            if not inference_ready(http, settings.inference_url):
                return _skip(f"the inference service isn't ready at {settings.inference_url}")
            analyzer = InferenceBodyAnalyzer(http)
        timed = analyzer or StubBodyAnalyzer()
        try:
            stats = time_pipeline(timed, max(args.n, 1), synthetic_photo())
        except (RunError, ApiError) as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        kind = type(timed).__name__
        print(f"{kind}, {stats['n']:.0f} runs: p50 {stats['p50_ms']:.0f} ms, "
              f"p95 {stats['p95_ms']:.0f} ms, max {stats['max_ms']:.0f} ms")  # fmt: skip
        return 0

    reasons = []
    if not (args.set / "manifest.csv").is_file():
        reasons.append(f"no check-in test set at {args.set} (prd/07 §4.6; the owner's photos)")
    if analyzer is None and not inference_ready(http, settings.inference_url):
        reasons.append(f"the inference service isn't ready at {settings.inference_url}")
    if reasons:
        return _skip("; ".join(reasons))
    if analyzer is None:  # pragma: no cover - needs the inference service and its models
        analyzer = InferenceBodyAnalyzer(http)
    review_dir = args.set / "review"
    try:
        results = evaluate(load(args.set), analyzer, review_dir)
        template = review_dir / "review_template.csv"
        template.write_text(blank_sheet(results))
        reviews = read_reviews(review_dir)
    except (SetError, RunError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    summary = summarise(results, reviews, settings.moderation_nsfw_min)
    day = today or date.today()
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"{day.isoformat()}.md"
    path.write_text(report(summary, day))
    (args.set / f"details-{day.isoformat()}.md").write_text(details(results))
    print(path.read_text())
    return 0 if summary["passes"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
