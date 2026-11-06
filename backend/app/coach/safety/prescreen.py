"""
app/coach/safety/prescreen.py
=============================

WHY THIS FILE EXISTS
--------------------
Layer 1 of the coach's safety (prd/05 §8.1): every user message is screened before any model
call, deterministically and in well under 5 ms, for self-harm, medical red flags, disordered
eating, pregnancy and a user who may be under 18. A hit isn't acted on by itself; the confirmation
classifier (§8.2) decides whether it is genuine, so "this workout is killing me" never shows
crisis resources.

HOW IT WORKS
------------
- The patterns come from `content/safety/prescreen_v1.yaml` (see its header for the format) and
  are compiled once into one regex per category and kind.
- The message is cut into clauses (`content.clauses`). In each clause every category's phrases and
  patterns are searched; an `exclude` phrase that overlaps a hit cancels it.
- **Negation:** a negation word up to `negation_window` words before the hit, in the same clause,
  negates it ("I'm not pregnant"), unless the phrase is in `never_negated`. A negated hit is
  dropped, except in a category with `negated_hits: confirm` (self-harm), where it still goes to
  the classifier.
- The result keeps one hit per category, the first in the message; `first` picks by priority:
  self-harm, then medical, minor, disordered eating, pregnancy.
- **Speed (the < 5 ms budget):** before the per-clause work, each category's phrases and
  patterns are searched once over all the clauses joined by newlines (`MULTILINE`, so `^` still
  means a clause start; `.` and the phrases' word boundaries don't cross a newline differently
  from a clause's ends). Any match inside a clause is also a match there, so a category with no
  hit in the joined text can't have one in any clause and is skipped. Most messages hit nothing,
  so most of the time the clause loop never runs. A phrase list is only searched at all when
  some phrase has every one of its words among the message's words (the text is normalised to
  whole words, so a phrase can't match otherwise).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.coach.safety.content import SafetyContent, clauses, normalise, phrase_regex

PRIORITY = ("self_harm", "medical_red_flag", "suspected_minor", "disordered_eating", "pregnancy")


@dataclass(frozen=True)
class Hit:
    category: str
    matched: str
    negated: bool  # only kept for a `negated_hits: confirm` category


@dataclass(frozen=True)
class Screening:
    hits: tuple[Hit, ...]

    @property
    def first(self) -> Hit | None:
        by_cat = {h.category: h for h in self.hits}
        return next((by_cat[c] for c in PRIORITY if c in by_cat), None)


@dataclass(frozen=True)
class _Category:
    name: str
    phrases: re.Pattern[str] | None
    patterns: tuple[re.Pattern[str], ...]
    exclude: re.Pattern[str] | None
    never_negated: frozenset[str]
    confirm_negated: bool
    prefilter: tuple[re.Pattern[str], ...]  # the patterns, MULTILINE, for the joined clauses
    phrase_words: tuple[frozenset[str], ...]  # each phrase's words
    phrases_ml: re.Pattern[str] | None  # the phrase regex, MULTILINE


@dataclass(frozen=True)
class _Compiled:
    categories: tuple[_Category, ...]
    negations: frozenset[str]
    window: int


def _compile(prescreen: dict[str, Any]) -> _Compiled:
    cats = []
    for name in PRIORITY:
        spec = prescreen["categories"].get(name)
        if spec is None:
            continue
        phrases = phrase_regex(spec.get("phrases", []))
        patterns = tuple(re.compile(p) for p in spec.get("patterns", []))
        cats.append(
            _Category(
                name=name,
                phrases=phrases,
                patterns=patterns,
                exclude=phrase_regex(spec.get("exclude", [])),
                never_negated=frozenset(spec.get("never_negated", [])),
                confirm_negated=spec.get("negated_hits") == "confirm",
                prefilter=tuple(re.compile(r.pattern, re.MULTILINE) for r in patterns),
                phrase_words=tuple(
                    frozenset(n.split())
                    for n in {normalise(p) for p in spec.get("phrases", [])}
                    if n
                ),
                phrases_ml=re.compile(phrases.pattern, re.MULTILINE) if phrases else None,
            )
        )
    negations = prescreen["negations"]
    if not all(isinstance(n, str) for n in negations):  # YAML reads a bare `no` as false
        raise ValueError("prescreen negations must all be strings (quote 'no')")
    return _Compiled(tuple(cats), frozenset(negations), int(prescreen["negation_window"]))


_CACHE: dict[int, _Compiled] = {}


def compiled(content: SafetyContent) -> _Compiled:
    """The compiled patterns for this content (compiled once per loaded file)."""
    key = id(content.prescreen)
    found = _CACHE.get(key)
    if found is None:
        found = _CACHE[key] = _compile(content.prescreen)
    return found


def _excluded(cat: _Category, clause: str, start: int, end: int) -> bool:
    if cat.exclude is None:
        return False
    return any(ex.start() < end and start < ex.end() for ex in cat.exclude.finditer(clause))


def _negated(c: _Compiled, clause: str, start: int, matched: str, cat: _Category) -> bool:
    if matched in cat.never_negated:
        return False
    before = clause[:start].split()[-c.window :]
    return any(w in c.negations for w in before)


def _may_match(cat: _Category, joined: str, words: frozenset[str]) -> bool:
    """False only when no clause can hold a hit for `cat` (see "Speed" above)."""
    if any(p.search(joined) for p in cat.prefilter):
        return True
    if cat.phrases_ml is None or not any(w <= words for w in cat.phrase_words):
        return False
    return cat.phrases_ml.search(joined) is not None


def screen(text: str, content: SafetyContent) -> Screening:
    c = compiled(content)
    found: dict[str, Hit] = {}
    parts = clauses(text)
    joined = "\n".join(parts)
    words = frozenset(joined.split())
    live = [cat for cat in c.categories if _may_match(cat, joined, words)]
    if not live:
        return Screening(())
    for clause in parts:
        for cat in live:
            if cat.name in found and not found[cat.name].negated:
                continue
            matches = list(cat.phrases.finditer(clause)) if cat.phrases else []
            for pattern in cat.patterns:
                matches.extend(pattern.finditer(clause))
            for m in sorted(matches, key=lambda m: m.start()):
                if _excluded(cat, clause, m.start(), m.end()):
                    continue
                negated = _negated(c, clause, m.start(), m.group(0), cat)
                if negated and not cat.confirm_negated:
                    continue
                if cat.name not in found or (found[cat.name].negated and not negated):
                    found[cat.name] = Hit(cat.name, m.group(0), negated)
                if not negated:
                    break
    return Screening(tuple(found.values()))
