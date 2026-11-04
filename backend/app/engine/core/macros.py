"""
app/engine/core/macros.py
=========================

WHY THIS FILE EXISTS
--------------------
Protein, fat and carbohydrate targets from a calorie target (prd/06 §3.4).

HOW IT WORKS
------------
- **Protein** `f × ref_weight`: f = 2.0 g/kg (lose_fat, recomp), 1.8 (build_muscle), 1.6
  (get_fit, maintain). `ref_weight` is the body weight below BMI 27, else the weight at BMI 27
  for the user's height, so targets stay achievable at higher body weights. Bounds: at least
  1.2 g/kg of `ref_weight`, at most 2.5 g/kg of body weight.
- **Fat** `max(0.6 × weight, 20 % of kcal)`, capped at 35 % of kcal.
- **Carbohydrates** take the rest, at least 50 g. Below that (only near the floors), fat goes
  down to 20 % of kcal first, then protein to 1.6 g/kg of `ref_weight`; if carbohydrates are
  still short, kcal is raised to fit 50 g and `floor_adjusted` is set.
- **Rounding** (§3.4): kcal to 10, macros to 5 g, never below the kcal floor. Carbohydrates
  are recomputed from the rounded numbers, so `4p + 4c + 9f` stays within 10 kcal of the target
  (V2 allows ±2 %).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.engine.core.types import Goal

PROTEIN_G_PER_KG: dict[Goal, float] = {
    "lose_fat": 2.0,
    "recomp": 2.0,
    "build_muscle": 1.8,
    "get_fit": 1.6,
    "maintain": 1.6,
}
PROTEIN_MIN_PER_REF_KG = 1.2
PROTEIN_MAX_PER_KG = 2.5
PROTEIN_REDUCED_PER_REF_KG = 1.6
REFERENCE_BMI = 27.0
FAT_MIN_PER_KG = 0.6
FAT_MIN_SHARE = 0.20
FAT_MAX_SHARE = 0.35
CARBS_MIN_G = 50.0
FIBRE_G_PER_1000_KCAL = 14.0


@dataclass(frozen=True)
class Macros:
    kcal: int
    protein_g: int
    carbs_g: int
    fat_g: int
    fibre_g: int
    floor_adjusted: bool
    reference_weight_kg: float
    unrounded: dict[str, float]


def reference_weight(weight_kg: float, height_cm: float) -> float:
    height_m = height_cm / 100.0
    if weight_kg / height_m**2 < REFERENCE_BMI:
        return weight_kg
    return REFERENCE_BMI * height_m**2


def round5(x: float) -> int:
    return int(5 * math.floor(x / 5 + 0.5))


def round10(x: float) -> int:
    return int(10 * math.floor(x / 10 + 0.5))


def ceil10(x: float) -> int:
    return int(10 * math.ceil(x / 10 - 1e-9))


def compute_macros(
    kcal: float, goal: Goal, weight_kg: float, height_cm: float, floor_kcal: float
) -> Macros:
    ref = reference_weight(weight_kg, height_cm)

    protein = PROTEIN_G_PER_KG[goal] * ref
    protein = min(max(protein, PROTEIN_MIN_PER_REF_KG * ref), PROTEIN_MAX_PER_KG * weight_kg)

    fat = min(max(FAT_MIN_PER_KG * weight_kg, FAT_MIN_SHARE * kcal / 9), FAT_MAX_SHARE * kcal / 9)

    def carbs_left() -> float:
        return (kcal - 4 * protein - 9 * fat) / 4

    floor_adjusted = False
    if carbs_left() < CARBS_MIN_G:
        fat = max(FAT_MIN_SHARE * kcal / 9, fat - (CARBS_MIN_G - carbs_left()) * 4 / 9)
    if carbs_left() < CARBS_MIN_G:
        lowest = min(protein, PROTEIN_REDUCED_PER_REF_KG * ref)
        protein = max(lowest, protein - (CARBS_MIN_G - carbs_left()))
    if carbs_left() < CARBS_MIN_G:
        kcal = 4 * protein + 9 * fat + 4 * CARBS_MIN_G
        floor_adjusted = True
    carbs = carbs_left()
    unrounded = {"kcal": kcal, "protein_g": protein, "fat_g": fat, "carbs_g": carbs}

    kcal_r = round10(kcal)
    if kcal_r < floor_kcal or (floor_adjusted and kcal_r < kcal):
        kcal_r = ceil10(max(kcal, floor_kcal))
    protein_r = round5(protein)
    fat_r = round5(fat)
    carbs_r = round5((kcal_r - 4 * protein_r - 9 * fat_r) / 4)
    if carbs_r < CARBS_MIN_G:
        carbs_r = int(CARBS_MIN_G)
        kcal_r = ceil10(4 * protein_r + 4 * carbs_r + 9 * fat_r)
        floor_adjusted = True

    return Macros(
        kcal=kcal_r,
        protein_g=protein_r,
        carbs_g=carbs_r,
        fat_g=fat_r,
        fibre_g=round(FIBRE_G_PER_1000_KCAL * kcal_r / 1000),
        floor_adjusted=floor_adjusted,
        reference_weight_kg=ref,
        unrounded=unrounded,
    )
