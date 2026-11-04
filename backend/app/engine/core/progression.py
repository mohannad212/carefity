"""
app/engine/core/progression.py
==============================

WHY THIS FILE EXISTS
--------------------
What to lift today, from what the user lifted last time (prd/06 §9, FR-T3/T4). The workout
screen shows it as "Last time 60 kg × 10, 10, 9 → today 60 kg, aim for 10, 10, 10"; the app
formats that sentence from the structured `Suggestion` returned here.

HOW IT WORKS
------------
**Double progression (§9.1)** for a slot with a rep range `[r_min, r_max]` and a target RIR:
1. **Increase the load** when every working set last time reached `r_max` at or below the
   target RIR. Increments: barbell +5 kg for lower-body patterns, +2.5 kg for upper-body;
   dumbbells the next pair (+2 kg per dumbbell); kettlebells the next bell (+4 kg); machines and
   cables the next stack step (+5 kg). The new target is `r_min` on every set.
2. **Keep the load and aim for +1 rep** on each set below `r_max`.
3. **Reduce the load by 10 %** (rounded to the equipment's step, at least one step) when, for
   **2 sessions in a row**, the first set ended below `r_min`, or reached RIR 0 before `r_min`.

**Bodyweight and bands** have no load to add: reps progress up to `r_max + 4`, and then the
catalogue's `progression_next` exercise is suggested.

**Estimated one-rep max (§9.2):** Epley with RIR, `load × (1 + (reps + rir) / 30)`, only when
`reps + rir ≤ 12`. A set logged without RIR counts as RIR 0.

**No history:** a related exercise (same pattern, same equipment class) the user has done seeds
a suggestion at 80 % of its last top load, marked as a starting suggestion. Otherwise there is
no load (§5 step 5: never invent one), and the app asks for "a weight you could lift for
{r_max + rir} reps".
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from app.engine.content import Exercise
from app.engine.core.types import Session, SetLog

LOWER_BODY_PATTERNS = frozenset({"squat", "hinge", "lunge", "calf"})
BODYWEIGHT_EXTRA_REPS = 4
REDUCTION = 0.10
RELATED_FACTOR = 0.80
E1RM_MAX_REPS = 12

EquipmentClass = Literal["barbell", "dumbbells", "kettlebell", "machine", "bodyweight"]
Action = Literal[
    "increase",
    "hold",
    "reduce",
    "progress_reps",
    "progress_exercise",
    "seed_related",
    "no_history",
]


@dataclass(frozen=True)
class Suggestion:
    action: Action
    load_kg: float | None
    target_reps: tuple[int, ...]  # one per planned set
    last: Session | None  # what the user did last time, for "Last time …"
    progression_next: str | None = None  # bodyweight: the harder exercise to move to
    seeded_from: str | None = None  # the related exercise a starting suggestion came from


def equipment_class(e: Exercise) -> EquipmentClass:
    kit = set(e.equipment)
    if "barbell" in kit:
        return "barbell"
    if "dumbbells" in kit:
        return "dumbbells"
    if "kettlebell" in kit:
        return "kettlebell"
    if kit & {"machines", "cables"}:
        return "machine"
    return "bodyweight"  # bodyweight, bands, a pull-up bar, a bench


def increment(e: Exercise) -> float:
    match equipment_class(e):
        case "barbell":
            return 5.0 if e.pattern in LOWER_BODY_PATTERNS else 2.5
        case "dumbbells":
            return 2.0
        case "kettlebell":
            return 4.0
        case "machine":
            return 5.0
        case _:
            return 0.0


def e1rm(load_kg: float, reps: int, rir: int | None) -> float | None:
    effective = reps + (rir or 0)
    if load_kg <= 0 or reps < 1 or effective > E1RM_MAX_REPS:
        return None
    return load_kg * (1 + effective / 30)


def best_e1rm(session: Session) -> float | None:
    values = [e1rm(s.load_kg, s.reps, s.rir) for s in session if s.load_kg is not None]
    known = [v for v in values if v is not None]
    return max(known) if known else None


def top_set(session: Session) -> SetLog:
    """The heaviest set, then the one with the most reps."""
    return max(session, key=lambda s: (s.load_kg or 0.0, s.reps))


def _round_to_step(x: float, step: float) -> float:
    return round(round(x / step) * step, 1)


def _struggled(session: Session, rep_min: int) -> bool:
    """The first set ended below r_min (stopped short, or reached RIR 0 before it)."""
    return session[0].reps < rep_min


def _hit_top(session: Session, rep_top: int, target_rir: int) -> bool:
    return all(s.reps >= rep_top and (s.rir is None or s.rir <= target_rir) for s in session)


def _plus_one(session: Session, sets: int, rep_min: int, cap: int) -> tuple[int, ...]:
    reps = [min(cap, max(rep_min, s.reps + 1 if s.reps < cap else s.reps)) for s in session]
    while len(reps) < sets:
        reps.append(reps[-1] if reps else rep_min)
    return tuple(reps[:sets])


def suggest(
    exercise: Exercise,
    *,
    sets: int,
    rep_min: int,
    rep_max: int,
    target_rir: int,
    history: Sequence[Session],
    related: Mapping[str, Session] | None = None,
    catalogue: Mapping[str, Exercise] | None = None,
) -> Suggestion:
    """Today's load and reps. `history` is this exercise's sessions, most recent first."""
    sessions = [s for s in history if s]
    if not sessions:
        return _without_history(exercise, sets, rep_min, related or {}, catalogue or {})
    last = sessions[0]
    cls = equipment_class(exercise)

    if cls == "bodyweight":
        cap = rep_max + BODYWEIGHT_EXTRA_REPS
        if _hit_top(last, cap, target_rir) and exercise.progression_next:
            return Suggestion(
                "progress_exercise",
                None,
                (rep_min,) * sets,
                last,
                progression_next=exercise.progression_next,
            )
        return Suggestion("progress_reps", None, _plus_one(last, sets, rep_min, cap), last)

    load = top_set(last).load_kg
    if load is None:  # logged without a weight: treat like a first session
        return _without_history(exercise, sets, rep_min, related or {}, catalogue or {})
    step = increment(exercise)

    if len(sessions) >= 2 and _struggled(sessions[0], rep_min) and _struggled(sessions[1], rep_min):
        reduced = min(load - step, _round_to_step(load * (1 - REDUCTION), step))
        return Suggestion("reduce", max(0.0, reduced), (rep_min,) * sets, last)
    if _hit_top(last, rep_max, target_rir):
        return Suggestion("increase", round(load + step, 1), (rep_min,) * sets, last)
    return Suggestion("hold", load, _plus_one(last, sets, rep_min, rep_max), last)


def _without_history(
    exercise: Exercise,
    sets: int,
    rep_min: int,
    related: Mapping[str, Session],
    catalogue: Mapping[str, Exercise],
) -> Suggestion:
    """§9.2: a related exercise may seed a starting suggestion; otherwise no load."""
    cls = equipment_class(exercise)
    if cls != "bodyweight":
        for slug in sorted(related):
            other = catalogue.get(slug)
            session = related[slug]
            if (
                other is None
                or other.slug == exercise.slug
                or other.pattern != exercise.pattern
                or equipment_class(other) != cls
                or not session
            ):
                continue
            load = top_set(session).load_kg
            if load:
                step = increment(exercise)
                seeded = max(step, _round_to_step(load * RELATED_FACTOR, step))
                return Suggestion("seed_related", seeded, (rep_min,) * sets, None, seeded_from=slug)
    return Suggestion("no_history", None, (rep_min,) * sets, None)
