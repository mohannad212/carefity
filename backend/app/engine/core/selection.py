"""
app/engine/core/selection.py
============================

WHY THIS FILE EXISTS
--------------------
Fills one template slot with one exercise that fits this user (prd/06 §5 step 3, E4): their
equipment, their level, and their injuries. The same rules build the Pro option space (§6),
which is why `rank()` returns every candidate in order, not just the first.

HOW IT WORKS
------------
- **Candidates:** active exercises with the slot's pattern, equipment ⊆ the user's equipment,
  level ≤ the user's level + 1, and no contraindicated region among the user's injuries of
  moderate or greater severity.
- **Ranking**, in this order:
  1. exercises that load a **mildly** injured region go last (and carry a note, V5);
  2. the template's `preferred` order (anything not listed comes after);
  3. exercises the user already knows (from their history);
  4. exercises not already used in another slot of the same session;
  5. a hash of `(user_key, slot_key, slug)`: ties break the same way on every rebuild, but
     differently between users (never a random choice; plans must be stable, E2).
- **No candidate at all:** the pattern's bodyweight fallback (`fallbacks.yaml`) if it isn't
  contraindicated. If even that's excluded, the slot is dropped, and the caller records a
  warning that the coach explains.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from app.engine.content import Exercise
from app.engine.core.types import EngineInput

LEVELS = {"none": 0, "beginner": 0, "intermediate": 1, "advanced": 2}
EXERCISE_LEVELS = {"beginner": 0, "intermediate": 1, "advanced": 2}


@dataclass(frozen=True)
class Choice:
    slug: str
    is_fallback: bool
    mild_regions: tuple[str, ...]  # mildly injured regions this exercise loads (V5)


def user_level(inp: EngineInput) -> int:
    return LEVELS[inp.experience]


def blocked_regions(inp: EngineInput) -> frozenset[str]:
    return frozenset(i.region for i in inp.injuries if i.severity in ("moderate", "severe"))


def mild_regions(inp: EngineInput) -> frozenset[str]:
    return frozenset(i.region for i in inp.injuries if i.severity == "mild")


def allowed(e: Exercise, inp: EngineInput) -> bool:
    """Equipment, level and injuries (V3, V4, V6)."""
    return (
        set(e.equipment) <= inp.equipment
        and EXERCISE_LEVELS[e.level] <= user_level(inp) + 1
        and not set(e.contraindicated_regions) & blocked_regions(inp)
    )


def _tie_break(user_key: str, slot_key: str, slug: str) -> str:
    return hashlib.sha256(f"{user_key}|{slot_key}|{slug}".encode()).hexdigest()


def rank(
    pattern: str,
    preferred: list[str],
    inp: EngineInput,
    catalogue: Mapping[str, Exercise],
    *,
    user_key: str,
    slot_key: str,
    used_in_session: Iterable[str] = (),
) -> list[Exercise]:
    """Every allowed candidate for the slot, best first."""
    used = set(used_in_session)
    mild = mild_regions(inp)
    known = inp.history.known_exercise_slugs
    order = {slug: i for i, slug in enumerate(preferred)}

    def key(e: Exercise) -> tuple[bool, int, bool, bool, str]:
        return (
            bool(set(e.contraindicated_regions) & mild),
            order.get(e.slug, len(order)),
            e.slug not in known,
            e.slug in used,
            _tie_break(user_key, slot_key, e.slug),
        )

    candidates = [e for e in catalogue.values() if e.pattern == pattern and allowed(e, inp)]
    return sorted(candidates, key=key)


def choose(
    pattern: str,
    preferred: list[str],
    inp: EngineInput,
    catalogue: Mapping[str, Exercise],
    fallbacks: Mapping[str, str],
    *,
    user_key: str,
    slot_key: str,
    used_in_session: Iterable[str] = (),
) -> Choice | None:
    """The exercise for one slot, or None when the slot has to be dropped."""
    ranked = rank(
        pattern,
        preferred,
        inp,
        catalogue,
        user_key=user_key,
        slot_key=slot_key,
        used_in_session=used_in_session,
    )
    if ranked:
        best = ranked[0]
        is_fallback = False
    else:
        fallback = catalogue.get(fallbacks.get(pattern, ""))
        if fallback is None or set(fallback.contraindicated_regions) & blocked_regions(inp):
            return None
        best = fallback
        is_fallback = True
    loaded = tuple(sorted(set(best.contraindicated_regions) & mild_regions(inp)))
    return Choice(slug=best.slug, is_fallback=is_fallback, mild_regions=loaded)
