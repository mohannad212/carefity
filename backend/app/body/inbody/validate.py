"""
app/body/inbody/validate.py
===========================

WHY THIS FILE EXISTS
--------------------
The model reads a sheet; these deterministic rules check what it read (prd/07 §2.3, B1). A
number that breaks one of InBody's own identities (weight = lean + fat, BMR from lean mass,
water from lean mass) or that the model itself marked hard to read goes to the user to
confirm or correct before anything uses it. Pure functions, no database.

HOW IT WORKS
------------
- **`normalise`** turns the extraction into column values: masses in `lb` ÷ 2.2046, rounded to
  the column's precision. A value in the wrong kind of unit, or outside the column's database
  range, is left out of the column (it stays in `raw_extraction`) and flagged.
- **`check`** applies I1-I10. Each flag is `"<rule>:<column>"`, stored in `validation_flags`.
  `fields_needing_review` is every flagged column except I9's, which is only the non-blocking
  "Is this your report?" prompt.
- **The database constraints** (lean + fat within 0.5 kg of weight, fat below weight) would
  refuse the whole row, so when I1 fails that badly the two offending values are kept out of
  the columns as well. The user fills them in from the sheet.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date

from app.body.inbody.schema import (
    COLUMNS,
    DB_RANGES,
    DECIMALS,
    INTEGER_COLUMNS,
    KCAL,
    LEVEL,
    MASS,
    PERCENT,
    RATIO,
    SCORE,
    VOLUME,
    InBodyExtraction,
)

LB_PER_KG = 2.2046
UNITS_OK: dict[str, set[str | None]] = {
    MASS: {"kg", "lb"},
    PERCENT: {"%", None},
    VOLUME: {"l", "kg", "lb"},  # body water is printed in L, or in kg / lb (1 kg of water ≈ 1 L)
    KCAL: {"kcal"},
    LEVEL: {"level", None},
    SCORE: {"score", None},
    RATIO: {"ratio", None},
}
RANGE_RULE = {"ecw_tbw_ratio": "I6", "visceral_fat_level": "I7", "inbody_score": "I7"}
NOT_FOR_REVIEW = {"I9"}

I1_TOLERANCE_KG = 0.3
DB_SUM_TOLERANCE_KG = 0.5  # ck_inbody_result__lean_plus_fat_is_weight
I2_TOLERANCE_POINTS = 0.5
I3_SMM_SHARE = (0.25, 0.60)
I4_TOLERANCE = 0.02
I5_TOLERANCE = 0.06
I6_TYPICAL = (0.36, 0.40)
I8_MAX_AGE_DAYS = 2 * 365 + 1
I9_TOLERANCE = 0.10


@dataclass
class Normalised:
    values: dict[str, float | None]
    low_confidence: set[str]
    flags: list[str] = field(default_factory=list)
    segmental: dict[str, dict[str, float]] | None = None


@dataclass
class Report:
    values: dict[str, float | None]
    flags: list[str]
    notes: list[str]

    @property
    def fields_needing_review(self) -> list[str]:
        return review_fields(self.flags)

    @property
    def weight_mismatch(self) -> bool:
        return any(f.startswith("I9:") for f in self.flags)


def review_fields(flags: list[str]) -> list[str]:
    return sorted({f.split(":", 1)[1] for f in flags if f.split(":", 1)[0] not in NOT_FOR_REVIEW})


def _round(column: str, value: float) -> float:
    if column in INTEGER_COLUMNS:
        return float(round(value))
    return round(value, DECIMALS.get(column, 2))


def _in_kg(value: float, unit: str | None) -> float:
    return value / LB_PER_KG if unit == "lb" else value


def normalise(extraction: InBodyExtraction) -> Normalised:
    values: dict[str, float | None] = {}
    low: set[str] = set()
    flags: list[str] = []
    for name, (column, kind) in COLUMNS.items():
        f = getattr(extraction, name)
        values[column] = None
        if f.value is None:
            continue
        if f.confidence == "low":
            low.add(column)
        if f.unit not in UNITS_OK[kind]:
            flags.append(f"unit:{column}")
            continue
        value = _in_kg(f.value, f.unit) if kind in (MASS, VOLUME) else f.value
        value = _round(column, value)
        lo, hi = DB_RANGES[column]
        if not lo <= value <= hi:
            flags.append(f"{RANGE_RULE.get(column, 'range')}:{column}")
            continue
        values[column] = value

    segmental: dict[str, dict[str, float]] = {}
    for part, fields in (("lean", extraction.segmental_lean), ("fat", extraction.segmental_fat)):
        if fields:
            kept: dict[str, float] = {
                str(seg): round(_in_kg(f.value, f.unit), 2)
                for seg, f in fields.items()
                if f.value is not None and f.unit in ("kg", "lb")
            }
            if kept:
                segmental[part] = kept
    return Normalised(values, low, flags, segmental or None)


def check(
    values: Mapping[str, float | None],
    *,
    low_confidence: set[str] = frozenset(),  # type: ignore[assignment]
    earlier_flags: list[str] = (),  # type: ignore[assignment]
    test_date: date | None,
    today: date,
    recent_weight_kg: float | None,
) -> Report:
    """I1-I10 over column values (after `normalise`, or after the user's corrections)."""
    v = dict(values)
    flags = list(earlier_flags)

    def flag(rule: str, *columns: str) -> None:
        for c in columns:
            if f"{rule}:{c}" not in flags:
                flags.append(f"{rule}:{c}")

    w, lean, fat = v.get("weight_kg"), v.get("lean_body_mass_kg"), v.get("body_fat_mass_kg")
    smm, pbf = v.get("skeletal_muscle_mass_kg"), v.get("percent_body_fat")
    bmr, tbw, ratio = v.get("bmr_kcal"), v.get("total_body_water_l"), v.get("ecw_tbw_ratio")

    if w is not None and lean is not None and fat is not None:
        off = abs(lean + fat - w)
        if off > I1_TOLERANCE_KG:
            flag("I1", "weight_kg", "lean_body_mass_kg", "body_fat_mass_kg")
        if off > DB_SUM_TOLERANCE_KG:  # the row couldn't be stored with both
            v["lean_body_mass_kg"] = v["body_fat_mass_kg"] = None
    if w is not None and fat is not None and fat >= w:
        flag("I1", "body_fat_mass_kg")
        v["body_fat_mass_kg"] = None
    if pbf is not None and fat is not None and w:
        if abs(fat / w * 100 - pbf) > I2_TOLERANCE_POINTS:
            flag("I2", "percent_body_fat", "body_fat_mass_kg")
    if smm is not None:
        too_big = lean is not None and smm >= lean
        share = smm / w if w else None
        if too_big or (share is not None and not I3_SMM_SHARE[0] <= share <= I3_SMM_SHARE[1]):
            flag("I3", "skeletal_muscle_mass_kg")
    if bmr is not None and lean is not None:
        expected = 370 + 21.6 * lean  # InBody's own formula
        if abs(bmr - expected) > I4_TOLERANCE * expected:
            flag("I4", "bmr_kcal", "lean_body_mass_kg")
    if tbw is not None and lean is not None:
        expected = 0.73 * lean
        if abs(tbw - expected) > I5_TOLERANCE * expected:
            flag("I5", "total_body_water_l")
    notes = []
    if ratio is not None and not I6_TYPICAL[0] <= ratio <= I6_TYPICAL[1]:
        notes.append("ecw_tbw_outside_typical")  # shown neutrally, never interpreted
    if test_date is not None and (test_date > today or (today - test_date).days > I8_MAX_AGE_DAYS):
        flag("I8", "measured_at")
    if w is not None and recent_weight_kg:
        if abs(w - recent_weight_kg) / recent_weight_kg > I9_TOLERANCE:
            flag("I9", "weight_kg")
    for column in sorted(low_confidence):
        flag("I10", column)
    return Report(v, flags, notes)
