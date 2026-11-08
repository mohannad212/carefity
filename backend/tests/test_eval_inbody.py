"""AI-8's harness (prd/07 §2.5): the scorer and gates on synthetic ground truth, and the CLI.

The sheet below is made up, but consistent with InBody's own identities (lean + fat = weight,
BMR = 370 + 21.6 × lean, water ≈ 0.73 × lean), so a correct reading raises no flag and every
"caught" in these tests comes from the real validator, not from the fixture.
"""

from __future__ import annotations

import copy
import json
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from app.body.inbody.extract import ExtractCall
from app.body.inbody.schema import InBodyExtraction
from app.coach.llm import Usage
from scripts import eval_inbody as ev

TODAY = date(2026, 11, 8)
MODEL = "claude-sonnet-5-5"


def sheet() -> dict[str, Any]:
    def f(value: str, unit: str | None) -> dict[str, Any]:
        return {"value": value, "unit": unit}

    return {
        "is_inbody_report": True,
        "test_datetime": "2026.09.26. 14:06",
        "fields": {
            "weight": f("83.7", "kg"),
            "skeletal_muscle_mass": f("37.6", "kg"),
            "body_fat_mass": f("17.3", "kg"),
            "lean_body_mass": f("66.4", "kg"),
            "percent_body_fat": f("20.7", "%"),
            "total_body_water": f("48.6", "l"),
            "ecw_tbw_ratio": f("0.381", None),
            "visceral_fat_level": f("7", None),
            "bmr": f("1804", "kcal"),
            "inbody_score": f("81", None),
        },
        "segmental_lean": {
            "right_arm": f("3.91", "kg"), "left_arm": f("3.88", "kg"), "trunk": f("30.20", "kg"),
            "right_leg": f("10.12", "kg"), "left_leg": f("10.05", "kg"),
        },  # fmt: skip
        "segmental_fat": {
            "right_arm": f("1.1", "kg"), "left_arm": f("1.2", "kg"), "trunk": f("8.9", "kg"),
            "right_leg": f("2.6", "kg"), "left_leg": f("2.6", "kg"),
        },  # fmt: skip
    }


NEGATIVE = {"is_inbody_report": False}
FIELDS_ON_SHEET = 10 + 10 + 1


def read_of(entry: dict[str, Any], **changes: Any) -> InBodyExtraction:
    """What a perfect reader returns for `entry`, with `changes` applied (a field name maps to
    a `{value, unit, confidence}` patch, or None for "not returned")."""

    def field(item: dict[str, Any] | None) -> dict[str, Any]:
        if item is None:
            return {"value": None, "unit": None, "confidence": "high"}
        return {"value": float(item["value"]), "unit": item["unit"], "confidence": "high"}

    out: dict[str, Any] = {
        "is_inbody_report": entry["is_inbody_report"],
        "device_model": "InBody 570" if entry["is_inbody_report"] else None,
        "test_datetime": entry.get("test_datetime"),
    }
    fields = entry.get("fields", {})
    for name in ev.SCALARS:
        out[name] = field(fields.get(name))
    for part in ev.SEGMENTAL:
        segs = entry.get(part)
        out[part] = {seg: field(item) for seg, item in segs.items()} if segs else None
    for key, patch in changes.items():
        if key == "test_datetime":
            out[key] = patch
            continue
        if "." in key:
            part, seg = key.split(".")
            target = out[part]
            target[seg] = field(None) if patch is None else {**target[seg], **patch}
        else:
            out[key] = field(None) if patch is None else {**out[key], **patch}
    return InBodyExtraction.model_validate(out)


def ok(extraction: InBodyExtraction | None, outcome: str = "ok") -> ExtractCall:
    return ExtractCall(outcome, extraction, MODEL, Usage(1000, 300), 1200)  # type: ignore[arg-type]


class Stub:
    """Answers by the sheet's bytes; a list is consumed one call at a time (retries)."""

    model = MODEL

    def __init__(self, answers: dict[str, ExtractCall | list[ExtractCall]]) -> None:
        self.answers = {k: (v if isinstance(v, list) else [v]) for k, v in answers.items()}
        self.calls: list[str] = []

    def extract(self, kind: str, data: bytes) -> ExtractCall:
        name = data.decode().removeprefix("sheet:")
        self.calls.append(name)
        queue = self.answers[name]
        return queue.pop(0) if len(queue) > 1 else queue[0]


def case(name: str, kind: str, entry: dict[str, Any], tmp: Path) -> ev.Case:
    path = tmp / name
    path.write_bytes(f"sheet:{name}".encode())
    return ev.Case(name, path, kind, ev.parse_entry(entry, name))  # type: ignore[arg-type]


def evaluate(tmp: Path, items: list[tuple[str, str, dict[str, Any], Any]]) -> dict[str, Any]:
    cases = [case(n, k, e, tmp) for n, k, e, _ in items]
    stub = Stub({n: a for n, _, _, a in items})
    return ev.summarise(ev.run(cases, stub, TODAY))


def one(tmp: Path, extraction: InBodyExtraction, kind: str = "clear") -> dict[str, Any]:
    return evaluate(tmp, [("s1.jpg", kind, sheet(), ok(extraction))])


# ---- G1: the scorer and the gate maths ----------------------------------------------------


def test_a_perfect_reader_passes_every_gate(tmp_path: Path) -> None:
    s = evaluate(tmp_path, [
        ("c1.jpg", "clear", sheet(), ok(read_of(sheet()))),
        ("h1.jpg", "hard", sheet(), ok(read_of(sheet()))),
        ("n1.jpg", "negative", NEGATIVE, ok(read_of(NEGATIVE | {"fields": {}}))),
    ])  # fmt: skip
    assert s["counts"]["clear"] == (FIELDS_ON_SHEET, FIELDS_ON_SHEET)
    assert s["counts"]["hard"] == (FIELDS_ON_SHEET, FIELDS_ON_SHEET)
    assert s["counts"]["negatives"] == (1, 1)
    assert s["counts"]["caught"] == (0, 0) and s["rates"]["caught"] == 1
    assert s["passes"] and s["real_rejected"] == [] and not s["by_field"]


def test_the_printed_precision_a_trailing_zero_matches_a_made_up_digit_does_not(
    tmp_path: Path,
) -> None:
    # segmental trunk is printed "30.20": 30.2 is the same number
    s = one(tmp_path, read_of(sheet(), **{"segmental_lean.right_arm": {"value": 3.912}}))
    assert s["counts"]["clear"] == (FIELDS_ON_SHEET - 1, FIELDS_ON_SHEET)
    assert s["by_field"] == {"segmental_lean.right_arm": 1}
    assert s["by_error"] == {"value": 1}


def test_the_unit_must_match_except_for_the_unitless_kinds(tmp_path: Path) -> None:
    s = one(tmp_path, read_of(sheet(), percent_body_fat={"unit": None},
                              visceral_fat_level={"unit": "level"},
                              ecw_tbw_ratio={"unit": "ratio"}, weight={"unit": "lb"}))  # fmt: skip
    assert s["by_field"] == {"weight": 1}
    assert s["by_error"] == {"unit": 1}
    # 83.7 lb is 37.97 kg: lean + fat no longer adds up, so I1 sends it to review
    assert s["counts"]["caught"] == (1, 1)


def test_a_missed_and_an_invented_value_are_both_wrong(tmp_path: Path) -> None:
    entry = sheet()
    del entry["fields"]["inbody_score"]  # not printed on this sheet
    extraction = read_of(sheet(), bmr=None)  # still returns the score
    s = evaluate(tmp_path, [("s1.jpg", "clear", entry, ok(extraction))])
    assert s["by_error"] == {"missed": 1, "invented": 1}
    assert s["counts"]["clear"] == (FIELDS_ON_SHEET - 2, FIELDS_ON_SHEET)  # 20 printed + 1 invented


def test_the_date_matches_as_text_or_as_the_same_time(tmp_path: Path) -> None:
    for same in ("2026-09-26T14:06", "2026.09.26.  14:06"):
        s = one(tmp_path, read_of(sheet(), test_datetime=same))
        assert s["counts"]["clear"] == (FIELDS_ON_SHEET, FIELDS_ON_SHEET)
    wrong_day = one(tmp_path, read_of(sheet(), test_datetime="2026.09.27. 14:06"))
    assert wrong_day["by_field"] == {"test_datetime": 1}
    assert wrong_day["counts"]["caught"] == (0, 1)  # a clear, wrong date: nothing flags it


def test_an_ambiguous_wrong_date_is_caught_by_the_date_flag(tmp_path: Path) -> None:
    s = one(tmp_path, read_of(sheet(), test_datetime="09.05.2026. 14:06"))
    assert s["by_field"] == {"test_datetime": 1} and s["counts"]["caught"] == (1, 1)


@pytest.mark.parametrize(
    ("changes", "caught"),
    [
        ({"weight": {"value": 85.7}}, True),  # I1: lean + fat ≠ weight
        ({"bmr": {"value": 1904}}, True),  # I4: BMR off InBody's formula
        ({"total_body_water": {"value": 40.6}}, True),  # I5
        ({"visceral_fat_level": {"value": 31}}, True),  # I7 (range)
        ({"visceral_fat_level": {"value": 8, "confidence": "low"}}, True),  # I10
        ({"visceral_fat_level": {"value": 8}}, False),  # plausible, legible, wrong
        ({"inbody_score": {"value": 18}}, False),  # 81 read as 18, in range
        ({"segmental_fat.trunk": {"value": 9.8}}, False),  # no rule covers segmental values
        ({"segmental_fat.trunk": {"value": 9.8, "confidence": "low"}}, False),  # nor I10
    ],
)
def test_caught_is_what_the_real_validator_sends_to_review(
    tmp_path: Path, changes: dict[str, Any], caught: bool
) -> None:
    s = one(tmp_path, read_of(sheet(), **changes))
    assert s["counts"]["caught"] == (int(caught), 1)
    assert [w.key for w in s["uncaught"]] == ([] if caught else [w for w in s["by_field"]])


def test_a_failed_sheet_counts_every_printed_field_wrong_but_caught(tmp_path: Path) -> None:
    error = ok(None, "error")
    s = evaluate(tmp_path, [
        ("s1.jpg", "clear", sheet(), [error, error, error]),
        ("s2.jpg", "hard", sheet(), ok(read_of(sheet() | {"is_inbody_report": False}))),
        ("s3.jpg", "hard", sheet(), ok(read_of(sheet(), weight=None))),  # no weight: unreadable
        ("s4.jpg", "hard", sheet(), ok(None, "refusal")),
    ])  # fmt: skip
    assert s["counts"]["clear"] == (0, FIELDS_ON_SHEET)
    assert s["counts"]["hard"] == (0, 3 * FIELDS_ON_SHEET)
    assert s["counts"]["caught"] == (4 * FIELDS_ON_SHEET, 4 * FIELDS_ON_SHEET)
    assert s["real_rejected"] == ["s1.jpg", "s2.jpg", "s3.jpg", "s4.jpg"]
    assert s["by_error"] == {"failed": 4 * FIELDS_ON_SHEET}


def test_errors_are_retried_like_the_job_then_scored(tmp_path: Path) -> None:
    cases = [case("s1.jpg", "clear", sheet(), tmp_path)]
    stub = Stub({"s1.jpg": [ok(None, "timeout"), ok(None, "error"), ok(read_of(sheet()))]})
    results = ev.run(cases, stub, TODAY)
    assert stub.calls == ["s1.jpg"] * 3 and results[0].attempts == 3
    assert results[0].usage.input_tokens == 3000 and results[0].latency_ms == 3600
    s = ev.summarise(results)
    assert s["counts"]["clear"] == (FIELDS_ON_SHEET, FIELDS_ON_SHEET) and s["retried"] == 1
    assert s["real_rejected"] == []


def test_the_negatives_need_every_one_recognised(tmp_path: Path) -> None:
    blank = NEGATIVE | {"fields": {}}
    s = evaluate(tmp_path, [
        ("c1.jpg", "clear", sheet(), ok(read_of(sheet()))),
        ("n1.pdf", "negative", NEGATIVE, ok(read_of(blank))),
        ("n2.jpg", "negative", NEGATIVE, ok(None, "refusal")),
        ("n3.jpg", "negative", NEGATIVE, ok(read_of(sheet()))),  # a DEXA scan read as InBody
        ("n4.jpg", "negative", NEGATIVE, ok(None, "error")),  # not answered is not recognised
    ])  # fmt: skip
    assert s["counts"]["negatives"] == (2, 4)
    assert s["negatives_missed"] == ["n3.jpg", "n4.jpg"]
    assert not s["gates"]["negatives"] and not s["passes"]
    assert s["counts"]["clear"] == (FIELDS_ON_SHEET, FIELDS_ON_SHEET)  # negatives aren't fields


def test_clear_and_hard_are_scored_apart(tmp_path: Path) -> None:
    s = evaluate(tmp_path, [
        ("c1.jpg", "clear", sheet(), ok(read_of(sheet()))),
        ("h1.jpg", "hard", sheet(), ok(read_of(sheet(), inbody_score={"value": 18}))),
        ("n1.jpg", "negative", NEGATIVE, ok(None, "refusal")),
    ])  # fmt: skip
    assert s["rates"]["clear"] == 1
    assert s["rates"]["hard"] == Fraction(FIELDS_ON_SHEET - 1, FIELDS_ON_SHEET)
    assert s["gates"]["clear"] and s["gates"]["hard"]  # 20/21 = 95.2 % ≥ 90 %
    assert not s["gates"]["caught"]  # 0 of 1 caught


@pytest.mark.parametrize(
    ("gate", "at", "under"),
    [
        ("clear", Fraction(291, 300), Fraction(290, 300)),
        ("clear", Fraction(97, 100), Fraction(9699, 10000)),
        ("hard", Fraction(9, 10), Fraction(89, 99)),
        ("caught", Fraction(19, 20), Fraction(18, 19)),
        ("negatives", Fraction(20, 20), Fraction(19, 20)),
    ],
)
def test_each_gate_passes_exactly_at_its_line_and_fails_just_under(
    gate: str, at: Fraction, under: Fraction
) -> None:
    assert ev._passes(at, ev.GATES[gate])
    assert not ev._passes(under, ev.GATES[gate])
    assert not ev._passes(None, ev.GATES[gate])  # no data never passes


def test_a_set_without_negatives_or_hard_cases_cannot_pass(tmp_path: Path) -> None:
    s = evaluate(tmp_path, [("c1.jpg", "clear", sheet(), ok(read_of(sheet())))])
    assert s["rates"]["hard"] is None and s["rates"]["negatives"] is None
    assert not s["passes"]


# ---- G2: the set format and the command line ----------------------------------------------


def write_set(root: Path, items: list[tuple[str, str]], entries: dict[str, Any]) -> Path:
    """`entries` maps a folder (`truth`, `entry_a`, `entry_b`) to {stem: entry}."""
    (root / "sheets").mkdir(parents=True)
    lines = ["sheet,kind,note"] + [f"{n},{k}," for n, k in items]
    (root / "manifest.csv").write_text("\n".join(lines) + "\n")
    for name, _ in items:
        (root / "sheets" / name).write_bytes(f"sheet:{name}".encode())
    for folder, by_stem in entries.items():
        (root / folder).mkdir()
        for stem, entry in by_stem.items():
            (root / folder / f"{stem}.json").write_text(json.dumps(entry))
    return root


def test_cli_the_template_is_a_valid_blank_entry(capsys: pytest.CaptureFixture[str]) -> None:
    assert ev.main(["template"]) == 0
    printed = json.loads(capsys.readouterr().out)
    truth = ev.parse_entry(printed, "template")
    assert truth.is_inbody_report and truth.values == {}
    assert set(printed["fields"]) == set(ev.SCALARS)


def test_cli_reconcile_keeps_agreement_and_blocks_on_conflict(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a, b = sheet(), sheet()
    b["fields"]["weight"]["value"] = "83.70"  # the same number typed differently: agrees
    b2 = sheet()
    b2["fields"]["bmr"]["value"] = "1840"  # a typo by the second typist
    b2["segmental_fat"]["trunk"] = None  # and a field they missed
    root = write_set(
        tmp_path / "set",
        [("s1.jpg", "clear"), ("s2.jpg", "clear"), ("n1.pdf", "negative")],
        {"entry_a": {"s1": a, "s2": sheet(), "n1": NEGATIVE},
         "entry_b": {"s1": b, "s2": b2, "n1": NEGATIVE}},
    )  # fmt: skip
    assert ev.main(["reconcile", str(root)]) == 1
    out = capsys.readouterr().out
    assert "CONFLICT s2.jpg: bmr, segmental_fat.trunk" in out and "s1.jpg" not in out
    truth = json.loads((root / "truth" / "s2.json").read_text())
    assert truth["fields"]["bmr"] == {"conflict": [{"value": "1804", "unit": "kcal"},
                                                   {"value": "1840", "unit": "kcal"}]}  # fmt: skip
    ev.parse_entry(json.loads((root / "truth" / "s1.json").read_text()), "s1")

    # run refuses while a conflict is left, naming the file
    assert ev.main(["run", str(root), "--out", str(tmp_path / "r")], model=Stub({})) == 1
    assert "s2.json: unresolved conflict" in capsys.readouterr().err

    # the third person resolves it; a re-run of reconcile keeps their fix
    truth["fields"]["bmr"] = {"value": "1804", "unit": "kcal"}
    truth["segmental_fat"]["trunk"] = {"value": "8.9", "unit": "kg"}
    (root / "truth" / "s2.json").write_text(json.dumps(truth))
    assert ev.main(["reconcile", str(root)]) == 0
    assert json.loads((root / "truth" / "s2.json").read_text()) == truth
    assert ev.load(root)[1].truth == ev.parse_entry(sheet(), "x")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda e: e["fields"].update(weigth=e["fields"].pop("weight")), "unknown fields"),
        (lambda e: e["fields"]["bmr"].update(unit="cal"), "unknown unit 'cal'"),
        (lambda e: e["fields"]["weight"].update(value="8o.1"), "number as printed"),
        (lambda e: e["fields"]["weight"].update(value=True), "number as printed"),
        (lambda e: e["fields"]["weight"].update(value="NaN"), "number as printed"),
        (lambda e: e["segmental_lean"].update(neck={"value": "1", "unit": "kg"}), "segments"),
        (lambda e: e.pop("is_inbody_report"), "is_inbody_report must be"),
        (lambda e: e.update(is_inbody_report=False), "a negative"),
        (lambda e: e.update(name="A. Person"), "unknown keys ['name']"),
    ],
)
def test_cli_a_malformed_entry_is_refused_with_its_file_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], change: Any, message: str
) -> None:
    entry = copy.deepcopy(sheet())
    change(entry)
    root = write_set(tmp_path / "set", [("s1.jpg", "clear")],
                     {"entry_a": {"s1": entry}, "entry_b": {"s1": sheet()}})  # fmt: skip
    assert ev.main(["reconcile", str(root)]) == 1
    err = capsys.readouterr().err
    assert "entry_a/s1.json" in err and message in err


def test_cli_a_truth_that_contradicts_its_kind_is_refused(tmp_path: Path) -> None:
    root = write_set(tmp_path / "set", [("s1.jpg", "negative")], {"truth": {"s1": sheet()}})
    with pytest.raises(ev.SetError, match="disagrees with its kind"):
        ev.load(root)


def test_cli_skips_loudly_with_no_key_or_no_set(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_set(tmp_path / "set", [("s1.jpg", "clear")], {"truth": {"s1": sheet()}})
    out = tmp_path / "reports"
    assert ev.main(["run", str(root), "--out", str(out)], environ={}) == 0
    assert capsys.readouterr().err.startswith("SKIPPED: no ANTHROPIC_API_KEY")
    missing = tmp_path / "nowhere"
    assert ev.main(["run", str(missing), "--out", str(out)], model=Stub({})) == 0
    assert f"SKIPPED: no InBody test set at {missing}" in capsys.readouterr().err
    assert not out.exists()


def test_cli_run_writes_the_report_with_no_sheet_values_in_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_set(
        tmp_path / "set",
        [("s1.jpg", "clear"), ("h1.pdf", "hard"), ("n1.pdf", "negative")],
        {"truth": {"s1": sheet(), "h1": sheet(), "n1": NEGATIVE}},
    )
    stub = Stub({
        "s1.jpg": ok(read_of(sheet(), inbody_score={"value": 18})),
        "h1.pdf": ok(read_of(sheet())),
        "n1.pdf": ok(None, "refusal"),
    })  # fmt: skip
    out = tmp_path / "reports"
    code = ev.main(["run", str(root), "--out", str(out), "--today", "2026-11-08"], model=stub)
    assert code == 2  # 20/21 clear < 97 %, and the wrong score wasn't caught
    text = (out / "2026-11-08.md").read_text()
    assert "**AI-8 does not pass.**" in text and "s1.jpg `inbody_score` value" in text
    assert "| 20/21 |" in text and "| 1/1 |" in text and "inbody_extract_v1" in text
    for value in ("83.7", "1804", "3.91", "30.2", "48.6", "0.381", "2026.09.26", " 81", " 18"):
        assert value not in text  # aggregates only: no number from a sheet, printed or read
    detail = (root / "details-2026-11-08.md").read_text()
    assert "| s1.jpg | clear | `inbody_score` | value | 81 | 18.0 (high) | no |" in detail
    assert text in capsys.readouterr().out
