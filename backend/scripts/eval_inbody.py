"""The InBody extraction's evaluation gate (prd/07 §2.5, prd/14 AI-8).

    python -m scripts.eval_inbody template                 # a blank entry for the typists
    python -m scripts.eval_inbody reconcile [SET]          # two typed entries -> truth/
    python -m scripts.eval_inbody run [SET] [--today D]    # score the model, write the report

Exit codes: 0 the gates pass (or a skip), 2 they don't, 1 the set is malformed. Re-run on every
prompt or model change. With no `ANTHROPIC_API_KEY` or no set, `run` prints
`SKIPPED: ...` and exits 0 without a report, like the coach evals.

THE SET (default `training/data/inbody/`, gitignored: it's other people's health data)
----------------------------------------------------------------------------------------
    manifest.csv          sheet, kind, note      kind: clear | hard | negative
    sheets/<sheet>        the photo or PDF, identifiers already redacted
    entry_a/<stem>.json   the first typist's reading
    entry_b/<stem>.json   the second typist's, typed without seeing the first
    truth/<stem>.json     written by `reconcile`

An entry is what's **printed**, never computed: `{"is_inbody_report": true, "test_datetime":
"2026.09.26. 14:06", "fields": {"weight": {"value": "72.4", "unit": "kg"}, ...},
"segmental_lean": {"right_arm": {...}, ...}, "segmental_fat": {...}}`. A field that isn't
printed is `null` or left out. A negative is just `{"is_inbody_report": false}`.

`reconcile` keeps what both typists agree on. Where they differ it writes `{"conflict": [a, b]}`
and exits 1. A third person checks the sheet and replaces the conflict with the printed value;
`run` refuses a set that still has one. An existing truth file is never overwritten (so that
fix survives a re-run) unless `--force`.

SCORING (each choice is in the ledger, `ops/milestones/M7-S3-GATES.md`)
-----------------------------------------------------------------------
- **A field** is one of the 10 numbers, the 10 segmental numbers, or the test date. It's scored
  where the sheet prints it or the model returned it; both empty isn't scored.
- **Exact match to the printed precision:** the model's number equals the printed one
  (`72.40` = `72.4`; `72.43` for a printed `72.4` is wrong: a digit made up) and the unit
  matches. `%`, level, score and ratio are unitless: `null` equals the kind's own unit. The date
  matches as printed text, or when both read as the same time (`dates.read_printed`).
- **Caught:** a wrong field is caught when the real pipeline (`service.assess`: normalise, the
  date reading, I1-I10) puts it in `fields_needing_review`, so the user confirms it. Segmental
  numbers have no rule and no column, so a wrong one is never caught: counted, not excused.
- **A failed sheet** (error or timeout after the job's 3 attempts, a refusal, `is_inbody_report:
  false`, or no weight) shows the user `INBODY_UNREADABLE` and the manual form: every printed
  field counts as wrong but caught. Real sheets rejected are reported on their own.
- **A negative** is recognised when the model refuses or answers `is_inbody_report: false`.

THE REPORT (`training/reports/inbody/<date>.md`, committed)
-----------------------------------------------------------
Aggregates only: rates, counts per field, sheet ids. No number from any sheet goes in it. The
value-level detail of every wrong field is written next to the set (`details-<date>.md`),
which stays out of the repository.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal, get_args

from app.body.inbody.dates import read_printed
from app.body.inbody.extract import ExtractCall, InBodyModel, Kind
from app.body.inbody.schema import COLUMNS, LEVEL, PERCENT, RATIO, SCORE, Segment, Unit
from app.body.inbody.schema import Field as ExtractedField
from app.body.inbody.service import MAX_ATTEMPTS, assess, unreadable
from app.coach.llm import Usage, cost_micro_usd

REPO = Path(__file__).resolve().parents[2]
DEFAULT_SET = REPO / "training" / "data" / "inbody"
REPORTS = REPO / "training" / "reports" / "inbody"

GATES: dict[str, Fraction] = {
    "clear": Fraction(97, 100),  # field-level exact match, clear photos
    "hard": Fraction(90, 100),  # field-level exact match, hard cases
    "caught": Fraction(95, 100),  # wrong fields caught by the validator or low confidence
    "negatives": Fraction(1),  # non-InBody documents recognised
}
SetKind = Literal["clear", "hard", "negative"]
KINDS: tuple[str, ...] = get_args(SetKind)
UNITS: set[str] = set(get_args(Unit))
SEGMENTS: tuple[str, ...] = get_args(Segment)
SCALARS: tuple[str, ...] = tuple(COLUMNS)
SEGMENTAL = ("segmental_lean", "segmental_fat")
DATE = "test_datetime"
KEYS: tuple[str, ...] = (
    *SCALARS,
    *(f"{part}.{seg}" for part in SEGMENTAL for seg in SEGMENTS),
    DATE,
)
UNITLESS = {PERCENT: "%", LEVEL: "level", SCORE: "score", RATIO: "ratio"}
EVAL_TZ = "UTC"  # the sheet's own time zone doesn't change which day the printed date is


class SetError(Exception):
    """The set is malformed; the message names the file."""


# ---- the ground truth ---------------------------------------------------------------------


@dataclass(frozen=True)
class Printed:
    value: Decimal
    unit: str | None


TruthValue = Printed | str  # a number with its unit, or the date as printed


@dataclass
class Truth:
    is_inbody_report: bool
    values: dict[str, TruthValue]  # only what's printed


@dataclass
class Case:
    sheet: str
    path: Path
    kind: SetKind
    truth: Truth


def _printed(raw: Any, where: str) -> Printed | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or set(raw) - {"value", "unit"}:
        raise SetError(f"{where}: expected {{'value': ..., 'unit': ...}}, got {raw!r}")
    if raw.get("value") is None:
        return None
    unit = raw.get("unit")
    if unit is not None and unit not in UNITS:
        raise SetError(f"{where}: unknown unit {unit!r} (one of {sorted(UNITS)} or null)")
    value = raw["value"]
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise SetError(f"{where}: value must be a number as printed, got {value!r}")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise SetError(f"{where}: value must be a number as printed, got {value!r}") from None
    if not number.is_finite():
        raise SetError(f"{where}: value must be a number as printed, got {value!r}")
    return Printed(number, unit)


def parse_entry(raw: Any, source: str) -> Truth:
    """One typed entry (or a reconciled truth file) -> `Truth`. Raises `SetError`."""
    if not isinstance(raw, Mapping):
        raise SetError(f"{source}: an entry is a JSON object")
    unknown = set(raw) - {"is_inbody_report", DATE, "fields", *SEGMENTAL}
    if unknown:
        raise SetError(f"{source}: unknown keys {sorted(unknown)}")
    if not isinstance(raw.get("is_inbody_report"), bool):
        raise SetError(f"{source}: is_inbody_report must be true or false")
    values: dict[str, TruthValue] = {}
    if _has_conflict(raw):
        raise SetError(f"{source}: unresolved conflict; replace it with the printed value")
    fields = raw.get("fields") or {}
    if not isinstance(fields, Mapping):
        raise SetError(f"{source}: fields must be an object")
    if bad := set(fields) - set(SCALARS):
        raise SetError(f"{source}: unknown fields {sorted(bad)}")
    for name, item in fields.items():
        if (p := _printed(item, f"{source} {name}")) is not None:
            values[name] = p
    for part in SEGMENTAL:
        segs = raw.get(part) or {}
        if not isinstance(segs, Mapping):
            raise SetError(f"{source}: {part} must be an object or null")
        if bad := set(segs) - set(SEGMENTS):
            raise SetError(f"{source}: unknown {part} segments {sorted(bad)}")
        for seg, item in segs.items():
            if (p := _printed(item, f"{source} {part}.{seg}")) is not None:
                values[f"{part}.{seg}"] = p
    when = raw.get(DATE)
    if when is not None:
        if not isinstance(when, str):
            raise SetError(f"{source}: {DATE} is the date as printed, a string")
        if when.strip():
            values[DATE] = when.strip()
    if not raw["is_inbody_report"] and values:
        raise SetError(f"{source}: a negative (is_inbody_report false) has no values")
    return Truth(raw["is_inbody_report"], values)


def _has_conflict(raw: Any) -> bool:
    if isinstance(raw, Mapping):
        return "conflict" in raw or any(_has_conflict(v) for v in raw.values())
    return False


def template() -> dict[str, Any]:
    """A blank entry: every field present and null, for the typists to fill in."""
    blank = {"value": None, "unit": None}
    return {
        "is_inbody_report": True,
        DATE: None,
        "fields": {name: dict(blank) for name in SCALARS},
        **{part: {seg: dict(blank) for seg in SEGMENTS} for part in SEGMENTAL},
    }


def read_manifest(folder: Path) -> list[tuple[str, SetKind]]:
    path = folder / "manifest.csv"
    rows: list[tuple[str, SetKind]] = []
    with path.open(newline="") as handle:
        for n, row in enumerate(csv.DictReader(handle), start=2):
            sheet, kind = (row.get("sheet") or "").strip(), (row.get("kind") or "").strip()
            if not sheet or kind not in KINDS:
                raise SetError(f"{path}:{n}: needs a sheet and a kind ({', '.join(KINDS)})")
            rows.append((sheet, kind))  # type: ignore[arg-type]
    if len({s for s, _ in rows}) != len(rows):
        raise SetError(f"{path}: a sheet is listed twice")
    return rows


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        raise SetError(f"{path}: missing") from None
    except json.JSONDecodeError as e:
        raise SetError(f"{path}: not valid JSON ({e})") from None


def load(folder: Path) -> list[Case]:
    cases = []
    for sheet, kind in read_manifest(folder):
        path = folder / "sheets" / sheet
        if not path.is_file():
            raise SetError(f"{path}: listed in manifest.csv but missing")
        truth_path = folder / "truth" / f"{Path(sheet).stem}.json"
        truth = parse_entry(_read_json(truth_path), str(truth_path))
        if truth.is_inbody_report != (kind != "negative"):
            raise SetError(f"{truth_path}: is_inbody_report disagrees with its kind ({kind})")
        cases.append(Case(sheet, path, kind, truth))
    return cases


# ---- reconciling the two entries ----------------------------------------------------------


def _same(a: Any, b: Any, key: str) -> bool:
    if key == DATE:
        return (a or "").strip() == (b or "").strip()
    pa, pb = _printed(a, key), _printed(b, key)
    return pa == pb


def reconcile_pair(a: Mapping[str, Any], b: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The truth both typists agree on, with `{"conflict": [a, b]}` where they don't."""
    conflicts: list[str] = []
    out: dict[str, Any] = {}
    if a.get("is_inbody_report") != b.get("is_inbody_report"):
        conflicts.append("is_inbody_report")
        out["is_inbody_report"] = {
            "conflict": [a.get("is_inbody_report"), b.get("is_inbody_report")]
        }
    else:
        out["is_inbody_report"] = a.get("is_inbody_report")
    if not _same(a.get(DATE), b.get(DATE), DATE):
        conflicts.append(DATE)
        out[DATE] = {"conflict": [a.get(DATE), b.get(DATE)]}
    else:
        out[DATE] = a.get(DATE)
    fa, fb = a.get("fields") or {}, b.get("fields") or {}
    out["fields"] = {}
    for name in SCALARS:
        va, vb = fa.get(name), fb.get(name)
        if _same(va, vb, name):
            out["fields"][name] = va if va is not None else vb
        else:
            conflicts.append(name)
            out["fields"][name] = {"conflict": [va, vb]}
    for part in SEGMENTAL:
        sa, sb = a.get(part) or {}, b.get(part) or {}
        merged = {}
        for seg in SEGMENTS:
            va, vb = sa.get(seg), sb.get(seg)
            if _same(va, vb, f"{part}.{seg}"):
                merged[seg] = va if va is not None else vb
            else:
                conflicts.append(f"{part}.{seg}")
                merged[seg] = {"conflict": [va, vb]}
        out[part] = merged
    return out, conflicts


def reconcile(folder: Path, *, force: bool = False) -> dict[str, list[str]]:
    """Writes `truth/` from `entry_a/` and `entry_b/`; returns the conflicts per sheet."""
    (folder / "truth").mkdir(exist_ok=True)
    found: dict[str, list[str]] = {}
    for sheet, _ in read_manifest(folder):
        stem = Path(sheet).stem
        target = folder / "truth" / f"{stem}.json"
        if target.exists() and not force:
            if _has_conflict(_read_json(target)):
                found[sheet] = ["(unresolved in truth/)"]
            continue
        a_path, b_path = folder / "entry_a" / f"{stem}.json", folder / "entry_b" / f"{stem}.json"
        a, b = _read_json(a_path), _read_json(b_path)
        parse_entry(a, str(a_path))  # each entry must be well formed on its own
        parse_entry(b, str(b_path))
        merged, conflicts = reconcile_pair(a, b)
        target.write_text(json.dumps(merged, indent=2) + "\n")
        if conflicts:
            found[sheet] = conflicts
    return found


# ---- scoring ------------------------------------------------------------------------------


def predicted(extraction: Any) -> dict[str, ExtractedField | str]:
    """The model's reading on the same keys as the truth (only what it returned)."""
    out: dict[str, ExtractedField | str] = {}
    for name in SCALARS:
        f = getattr(extraction, name)
        if f.value is not None:
            out[name] = f
    for part in SEGMENTAL:
        for seg, f in (getattr(extraction, part) or {}).items():
            if f.value is not None:
                out[f"{part}.{seg}"] = f
    if extraction.test_datetime and extraction.test_datetime.strip():
        out[DATE] = extraction.test_datetime
    return out


def _unit_ok(key: str, truth: str | None, read: str | None) -> bool:
    if truth == read:
        return True
    own = UNITLESS.get(COLUMNS[key][1]) if key in COLUMNS else None
    return own is not None and {truth, read} <= {None, own}


def matches(key: str, truth: TruthValue, read: ExtractedField | str) -> bool:
    if key == DATE:
        assert isinstance(truth, str) and isinstance(read, str)
        if " ".join(truth.split()) == " ".join(read.split()):
            return True
        t, r = read_printed(truth, EVAL_TZ), read_printed(read, EVAL_TZ)
        return t.at is not None and t.at == r.at
    assert isinstance(truth, Printed) and isinstance(read, ExtractedField)
    assert read.value is not None
    return Decimal(repr(read.value)) == truth.value and _unit_ok(key, truth.unit, read.unit)


def column_of(key: str) -> str | None:
    """The `fields_needing_review` name a key is reviewed under (None: never reviewed)."""
    if key == DATE:
        return "measured_at"
    return COLUMNS[key][0] if key in COLUMNS else None


@dataclass
class Wrong:
    sheet: str
    kind: SetKind
    key: str
    error: str  # value, unit, missed, invented, failed
    caught: bool
    truth: TruthValue | None
    read: ExtractedField | str | None


@dataclass
class SheetResult:
    case: Case
    outcome: str  # the last call's outcome
    attempts: int
    failed: bool  # the user would see INBODY_UNREADABLE (or SERVICE_UNAVAILABLE)
    scored: int = 0
    matched: int = 0
    wrong: list[Wrong] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    latency_ms: int = 0
    model: str = ""
    extraction: Any = None


def call_with_retries(model: InBodyModel, kind: Kind, data: bytes) -> tuple[ExtractCall, int]:
    """The job's policy: an error or timeout is retried, 3 attempts in all."""
    usage, latency = Usage(), 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        call = model.extract(kind, data)
        usage, latency = usage + call.usage, latency + call.latency_ms
        if call.outcome not in ("error", "timeout") or attempt == MAX_ATTEMPTS:
            break
    return ExtractCall(call.outcome, call.extraction, call.model, usage, latency), attempt


def _error(key: str, truth: TruthValue | None, read: ExtractedField | str | None) -> str:
    if truth is None:
        return "invented"
    if read is None:
        return "missed"
    if isinstance(truth, Printed) and isinstance(read, ExtractedField):
        if read.value is not None and Decimal(repr(read.value)) == truth.value:
            return "unit"
    return "value"


def score_sheet(case: Case, call: ExtractCall, attempts: int, today: date) -> SheetResult:
    extraction = call.extraction if call.outcome == "ok" else None
    failed = call.outcome != "ok" or unreadable(extraction)
    result = SheetResult(case, call.outcome, attempts, failed, usage=call.usage,
                         latency_ms=call.latency_ms, model=call.model,
                         extraction=call.extraction)  # fmt: skip
    if case.kind == "negative":
        return result
    truth = case.truth.values
    if failed:  # the manual form: every printed field is the user's to type
        result.scored = len(truth)
        result.wrong = [Wrong(case.sheet, case.kind, k, "failed", True, v, None)
                        for k, v in truth.items()]  # fmt: skip
        return result
    assert extraction is not None
    read = predicted(extraction)
    review = set(
        assess(
            extraction, tz=EVAL_TZ, fallback_at=datetime.now(UTC), today=today,
            recent_weight_kg=None,
        ).report.fields_needing_review
    )  # fmt: skip
    for key in KEYS:
        t, r = truth.get(key), read.get(key)
        if t is None and r is None:
            continue
        result.scored += 1
        if t is not None and r is not None and matches(key, t, r):
            result.matched += 1
            continue
        column = column_of(key)
        result.wrong.append(
            Wrong(case.sheet, case.kind, key, _error(key, t, r), column in review, t, r)
        )
    return result


def recognised(result: SheetResult) -> bool:
    """A negative: the model refused, or said it isn't an InBody report."""
    if result.outcome == "refusal":
        return True
    ex = result.extraction
    return result.outcome == "ok" and ex is not None and not ex.is_inbody_report


def run(cases: Sequence[Case], model: InBodyModel, today: date) -> list[SheetResult]:
    results = []
    for case in cases:
        kind: Kind = "pdf" if case.path.suffix.lower() == ".pdf" else "image"
        call, attempts = call_with_retries(model, kind, case.path.read_bytes())
        results.append(score_sheet(case, call, attempts, today))
    return results


def _rate(n: int, d: int) -> Fraction | None:
    return Fraction(n, d) if d else None


def _passes(rate: Fraction | None, gate: Fraction) -> bool:
    return rate is not None and rate >= gate  # no data never passes


def summarise(results: Sequence[SheetResult]) -> dict[str, Any]:
    real = [r for r in results if r.case.kind != "negative"]
    negatives = [r for r in results if r.case.kind == "negative"]
    wrong = [w for r in real for w in r.wrong]
    rates: dict[str, Fraction | None] = {}
    counts: dict[str, tuple[int, int]] = {}
    for kind in ("clear", "hard"):
        rs = [r for r in real if r.case.kind == kind]
        counts[kind] = (sum(r.matched for r in rs), sum(r.scored for r in rs))
    counts["caught"] = (sum(w.caught for w in wrong), len(wrong))
    counts["negatives"] = (sum(recognised(r) for r in negatives), len(negatives))
    for name, (n, d) in counts.items():
        rates[name] = _rate(n, d)
    if not wrong and real:
        rates["caught"] = Fraction(1)  # nothing wrong: nothing to miss
    gates = {name: _passes(rates[name], gate) for name, gate in GATES.items()}
    latencies = sorted(r.latency_ms for r in results)
    p95 = latencies[max(-(-len(latencies) * 95 // 100) - 1, 0)] if latencies else 0
    cost = sum(cost_micro_usd(r.model, r.usage) for r in results if r.model)
    return {
        "sheets": {k: sum(r.case.kind == k for r in results) for k in KINDS},
        "counts": counts,
        "rates": rates,
        "gates": gates,
        "passes": all(gates.values()),
        "real_rejected": [r.case.sheet for r in real if r.failed],
        "retried": sum(r.attempts > 1 for r in results),
        "negatives_missed": [r.case.sheet for r in negatives if not recognised(r)],
        "by_field": Counter(w.key for w in wrong),
        "uncaught_by_field": Counter(w.key for w in wrong if not w.caught),
        "by_error": Counter(w.error for w in wrong),
        "uncaught": [w for w in wrong if not w.caught],
        "p95_ms": p95,
        "cost_per_sheet_usd": cost / max(len(results), 1) / 1e6,
    }


# ---- the report ---------------------------------------------------------------------------


def _pct(rate: Fraction | None) -> str:
    return "n/a" if rate is None else f"{float(rate):.1%}"


LABELS = {
    "clear": "Field-level exact match, clear photos",
    "hard": "Field-level exact match, hard cases",
    "caught": "Wrong fields caught (validator or low confidence)",
    "negatives": "Non-InBody documents recognised",
}


def report(summary: Mapping[str, Any], *, model: str, prompt: str, today: date) -> str:
    s = summary
    lines = [
        f"# InBody extraction evaluation, {today.isoformat()} (prd/07 §2.5, AI-8)",
        "",
        f"Model `{model}`, prompt `{prompt}`. Sheets: {s['sheets']['clear']} clear, "
        f"{s['sheets']['hard']} hard, {s['sheets']['negative']} negatives.",
        "",
        "| Metric | Result | Count | Gate | Passes |",
        "|---|---|---|---|---|",
    ]
    for name, gate in GATES.items():
        n, d = s["counts"][name]
        lines.append(
            f"| {LABELS[name]} | {_pct(s['rates'][name])} | {n}/{d} | ≥ {float(gate):.0%} "
            f"| {'yes' if s['gates'][name] else 'no'} |"
        )
    lines += [
        "",
        "**AI-8 passes.**" if s["passes"] else "**AI-8 does not pass.**",
        "",
        f"- Real sheets the user would have to type in by hand: {len(s['real_rejected'])}"
        + (f" ({', '.join(s['real_rejected'])})" if s["real_rejected"] else ""),
        f"- Negatives taken for a report: {len(s['negatives_missed'])}"
        + (f" ({', '.join(s['negatives_missed'])})" if s["negatives_missed"] else ""),
        f"- Sheets that needed a retry: {s['retried']}",
        f"- Latency p95 (all attempts): {s['p95_ms']} ms; cost per sheet "
        f"${s['cost_per_sheet_usd']:.4f}",
        "",
    ]
    if s["by_field"]:
        lines += ["## Wrong fields", "", "| Field | Wrong | Not caught |", "|---|---|---|"]
        for key, n in sorted(s["by_field"].items(), key=lambda kv: (-kv[1], kv[0])):
            lines.append(f"| `{key}` | {n} | {s['uncaught_by_field'].get(key, 0)} |")
        lines += ["", "By kind of error: " + ", ".join(
            f"{k} {n}" for k, n in sorted(s["by_error"].items()))]  # fmt: skip
    if s["uncaught"]:
        lines += ["", "## Not caught (sheet, field, kind of error)", ""]
        lines += [f"- {w.sheet} `{w.key}` {w.error}" for w in s["uncaught"]]
    lines += ["", "Values are in the set's own `details-<date>.md`, outside the repository."]
    return "\n".join(lines) + "\n"


def _show(v: TruthValue | ExtractedField | str | None) -> str:
    if v is None:
        return "-"
    if isinstance(v, Printed):
        return " ".join(str(x) for x in (v.value, v.unit) if x is not None)
    if isinstance(v, ExtractedField):
        shown = " ".join(str(x) for x in (v.value, v.unit) if x is not None)
        return f"{shown} ({v.confidence})"
    return v


def details(summary: Mapping[str, Any], results: Sequence[SheetResult]) -> str:
    lines = ["# Wrong fields with their values (not for the repository)", "",
             "| Sheet | Kind | Field | Error | Printed | Read | Caught |",
             "|---|---|---|---|---|---|---|"]  # fmt: skip
    for r in results:
        for w in r.wrong:
            lines.append(
                f"| {w.sheet} | {w.kind} | `{w.key}` | {w.error} | {_show(w.truth)} "
                f"| {_show(w.read)} | {'yes' if w.caught else 'no'} |"
            )
    return "\n".join(lines) + "\n"


# ---- the command line ---------------------------------------------------------------------


def _skip(reason: str) -> int:
    print(f"SKIPPED: {reason}", file=sys.stderr)
    return 0


def main(argv: Sequence[str] | None = None, *, model: InBodyModel | None = None,
         environ: Mapping[str, str] = os.environ) -> int:  # fmt: skip
    parser = argparse.ArgumentParser(
        prog="python -m scripts.eval_inbody",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("template", help="print a blank entry")
    rec = sub.add_parser("reconcile", help="merge entry_a/ and entry_b/ into truth/")
    rec.add_argument("set", type=Path, nargs="?", default=DEFAULT_SET)
    rec.add_argument("--force", action="store_true", help="overwrite existing truth files")
    go = sub.add_parser("run", help="score the model on the set and write the report")
    go.add_argument("set", type=Path, nargs="?", default=DEFAULT_SET)
    go.add_argument("--today", type=date.fromisoformat, default=None)
    go.add_argument("--out", type=Path, default=REPORTS)
    args = parser.parse_args(argv)

    if args.command == "template":
        print(json.dumps(template(), indent=2))
        return 0
    try:
        if args.command == "reconcile":
            conflicts = reconcile(args.set, force=args.force)
            for sheet, keys in conflicts.items():
                print(f"CONFLICT {sheet}: {', '.join(keys)}")
            if conflicts:
                print(f"{len(conflicts)} sheet(s) to resolve in {args.set / 'truth'}")
                return 1
            print("reconciled: no conflicts")
            return 0

        from app.body.inbody.extract import PROMPT_VERSION

        reasons = []
        if model is None and not environ.get("ANTHROPIC_API_KEY"):
            reasons.append("no ANTHROPIC_API_KEY")
        if not (args.set / "manifest.csv").is_file():
            reasons.append(f"no InBody test set at {args.set} (prd/07 §2.5; the owner's sheets)")
        if reasons:
            return _skip("; ".join(reasons))
        cases = load(args.set)
        if model is None:  # pragma: no cover - needs the key
            from app.body.inbody.extract import ClaudeInBodyModel

            model = ClaudeInBodyModel()
        today = args.today or date.today()
        results = run(cases, model, today)
    except SetError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    summary = summarise(results)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"{today.isoformat()}.md"
    path.write_text(report(summary, model=model.model, prompt=PROMPT_VERSION, today=today))
    (args.set / f"details-{today.isoformat()}.md").write_text(details(summary, results))
    print(path.read_text())
    return 0 if summary["passes"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
