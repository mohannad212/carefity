"""
app/engine/core/targets.py
==========================

WHY THIS FILE EXISTS
--------------------
One call from an `EngineInput` to a complete calorie and macro target (prd/06 §3), with the
record that answers "why is my target X?" (E10, F15): the formula used, every input it read,
the unrounded values, and the notes the coach explains (a raised activity level, a goal that
became `maintain`, a deadline that was too soon, the floor).

`inputs` is stored as `nutrition.target.inputs`, and `method` as `nutrition.target.method`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from app.engine.core import ENGINE_VERSION
from app.engine.core.energy import compute_energy
from app.engine.core.macros import compute_macros
from app.engine.core.types import EngineInput, Goal


@dataclass(frozen=True)
class Targets:
    kcal: int
    protein_g: int
    carbs_g: int
    fat_g: int
    fibre_g: int
    method: str  # 'katch_mcardle' | 'mifflin_st_jeor'
    goal_used: Goal
    realistic_target_date: date | None
    floor_adjusted: bool
    notes: tuple[str, ...]
    inputs: dict[str, Any]


def compute_targets(
    inp: EngineInput, tdee_override: float | None = None, kcal_override: float | None = None
) -> Targets:
    """The target for this input. The weekly job passes `tdee_override` (the adaptive estimate,
    §3.6) and `kcal_override` (a limited or adjusted kcal, §8); macros are always split anew."""
    energy = compute_energy(inp, tdee_override)
    kcal = energy.kcal if kcal_override is None else max(energy.floor_kcal, kcal_override)
    macros = compute_macros(kcal, energy.goal_used, inp.weight_kg, inp.height_cm, energy.floor_kcal)
    notes = energy.notes + (("floor_adjusted",) if macros.floor_adjusted else ())

    inputs: dict[str, Any] = {
        "engine_version": ENGINE_VERSION,
        "formula": energy.bmr_method,
        "today": inp.today.isoformat(),
        "sex": inp.sex,
        "age_years": inp.age_years,
        "height_cm": inp.height_cm,
        "weight_kg": inp.weight_kg,
        "lean_mass_kg": inp.lean_mass_kg,
        "percent_body_fat": inp.percent_body_fat,
        "activity_level_chosen": energy.activity_level_chosen,
        "activity_level_used": energy.activity_level_used,
        "training_days_per_week": inp.training_days_per_week,
        "pal": energy.pal,
        "goal_chosen": energy.goal_chosen,
        "goal_used": energy.goal_used,
        "target_weight_kg": inp.target_weight_kg,
        "target_date": inp.target_date.isoformat() if inp.target_date else None,
        "restrictions": sorted(inp.restrictions),
        "bmr_kcal": energy.bmr,
        "tdee_kcal": energy.tdee,
        "tdee_source": "formula" if tdee_override is None else "adaptive",
        "kcal_before_override": energy.kcal if kcal_override is not None else None,
        "rate_per_week": energy.rate_per_week,
        "floor_kcal": energy.floor_kcal,
        "reference_weight_kg": macros.reference_weight_kg,
        "unrounded": macros.unrounded,
        "realistic_target_date": (
            energy.realistic_target_date.isoformat() if energy.realistic_target_date else None
        ),
        "notes": list(notes),
    }
    return Targets(
        kcal=macros.kcal,
        protein_g=macros.protein_g,
        carbs_g=macros.carbs_g,
        fat_g=macros.fat_g,
        fibre_g=macros.fibre_g,
        method=energy.bmr_method,
        goal_used=energy.goal_used,
        realistic_target_date=energy.realistic_target_date,
        floor_adjusted=macros.floor_adjusted,
        notes=notes,
        inputs=inputs,
    )
