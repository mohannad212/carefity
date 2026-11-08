"""
app/body/inbody/schema.py
=========================

The structured output Claude fills in from a sheet (prd/07 §2.2), exactly the spec's shape, and
the map from its fields to `body.inbody_result`'s columns with the unit each column is kept in.
No personal identifier has a field (B2): there is nowhere to put a name, an ID or a gym.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

Unit = Literal["kg", "lb", "%", "l", "kcal", "level", "score", "ratio"]
Confidence = Literal["high", "medium", "low"]
Segment = Literal["right_arm", "left_arm", "trunk", "right_leg", "left_leg"]


class Field(BaseModel):
    value: float | None
    unit: Unit | None
    confidence: Confidence  # legibility of that number


class InBodyExtraction(BaseModel):
    is_inbody_report: bool
    device_model: str | None  # e.g. "InBody 570"
    test_datetime: str | None  # as printed, ISO if possible
    weight: Field
    skeletal_muscle_mass: Field
    body_fat_mass: Field
    lean_body_mass: Field  # "Lean Body Mass" or "Fat Free Mass" as labelled
    percent_body_fat: Field
    total_body_water: Field
    ecw_tbw_ratio: Field
    visceral_fat_level: Field
    bmr: Field
    inbody_score: Field
    segmental_lean: dict[Segment, Field] | None
    segmental_fat: dict[Segment, Field] | None


# extraction field -> (column, the kind of unit the column holds)
MASS, PERCENT, VOLUME, KCAL, LEVEL, SCORE, RATIO = (
    "mass",
    "%",
    "l",
    "kcal",
    "level",
    "score",
    "ratio",
)
COLUMNS: dict[str, tuple[str, str]] = {
    "weight": ("weight_kg", MASS),
    "skeletal_muscle_mass": ("skeletal_muscle_mass_kg", MASS),
    "body_fat_mass": ("body_fat_mass_kg", MASS),
    "lean_body_mass": ("lean_body_mass_kg", MASS),
    "percent_body_fat": ("percent_body_fat", PERCENT),
    "total_body_water": ("total_body_water_l", VOLUME),
    "ecw_tbw_ratio": ("ecw_tbw_ratio", RATIO),
    "visceral_fat_level": ("visceral_fat_level", LEVEL),
    "bmr": ("bmr_kcal", KCAL),
    "inbody_score": ("inbody_score", SCORE),
}
FIELD_COLUMNS = [c for c, _ in COLUMNS.values()]

# The database's own CHECK ranges (alembic/baseline/60_body.sql). A value outside one can't be
# stored, so it's kept out of the column (and in `raw_extraction`) and flagged for the user.
DB_RANGES: dict[str, tuple[float, float]] = {
    "weight_kg": (25, 350),
    "skeletal_muscle_mass_kg": (5, 120),
    "body_fat_mass_kg": (0.5, 250),
    "lean_body_mass_kg": (10, 200),
    "percent_body_fat": (2, 75),
    "total_body_water_l": (10, 150),
    "ecw_tbw_ratio": (0.300, 0.450),
    "visceral_fat_level": (1, 30),
    "bmr_kcal": (500, 4000),
    "inbody_score": (0, 100),
}
INTEGER_COLUMNS = {"visceral_fat_level", "bmr_kcal", "inbody_score"}
DECIMALS = {"percent_body_fat": 1, "ecw_tbw_ratio": 3}  # the rest: 2
