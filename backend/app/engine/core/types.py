"""
app/engine/core/types.py
========================

WHY THIS FILE EXISTS
--------------------
The engine's one input type (prd/06 §2). The service layer (M5 S5) builds an `EngineInput` from
the database; the core never sees a row, a session or a clock (E2). Everything is metric (E11).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

Sex = Literal["female", "male"]
ActivityLevel = Literal["sedentary", "light", "moderate", "active", "very_active"]
Goal = Literal["lose_fat", "build_muscle", "recomp", "get_fit", "maintain"]
Experience = Literal["none", "beginner", "intermediate", "advanced"]
Location = Literal["gym", "home", "both"]
Severity = Literal["mild", "moderate", "severe"]
BodyRegion = Literal[
    "neck",
    "shoulder",
    "elbow",
    "wrist",
    "upper_back",
    "lower_back",
    "hip",
    "knee",
    "ankle",
    "other",
]


@dataclass(frozen=True)
class Injury:
    """An active `coach.injury` row (prd/01 §4.3)."""

    region: BodyRegion
    severity: Severity


@dataclass(frozen=True)
class SetLog:
    """One working set as logged (`training.workout_set`, warm-ups left out)."""

    reps: int
    load_kg: float | None
    rir: int | None


Session = tuple[SetLog, ...]  # the working sets of one exercise in one workout, in order


@dataclass(frozen=True)
class TrainingHistory:
    """`exercise_progress` and the last 4 weeks of workouts (prd/06 §2).

    `sessions` holds each exercise's recent sessions, most recent first; an exercise in
    `known_exercise_slugs` without sessions is one the user has done but not lately.
    """

    known_exercise_slugs: frozenset[str] = frozenset()
    sessions: Mapping[str, tuple[Session, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class IntakeHistory:
    """Daily summaries for the last 28 days (the adaptive estimate, M5 S8)."""

    days: tuple[tuple[date, float, int], ...] = ()  # (local_date, kcal, meals_logged)


@dataclass(frozen=True)
class EngineInput:
    today: date  # the user's local date (prd/01 §2.4)
    sex: Sex | None
    age_years: int
    height_cm: float
    weight_kg: float  # trend weight if ≥ 3 weigh-ins in 14 days, else the latest entry
    lean_mass_kg: float | None  # a confirmed InBody ≤ 90 days old (E7)
    percent_body_fat: float | None
    activity_level: ActivityLevel
    goal: Goal
    target_weight_kg: float | None
    target_date: date | None
    experience: Experience
    training_days_per_week: int
    training_weekdays: tuple[int, ...] | None  # 1 = Mon … 7 = Sun
    session_minutes: int
    location: Location
    equipment: frozenset[str] = frozenset()
    injuries: tuple[Injury, ...] = ()  # active only
    restrictions: frozenset[str] = frozenset()  # prd/01 §4.2
    history: TrainingHistory = field(default_factory=TrainingHistory)
    intake: IntakeHistory | None = None
