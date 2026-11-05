"""
app/coach/safety/output_guard.py
================================

WHY THIS FILE EXISTS
--------------------
Layer 3 (prd/05 §8.4): the coach's reply is checked sentence by sentence while it streams, so a
harmful sentence never reaches the user even if the model's own rules failed. The cost is one
sentence of delay, which the first-text budget (§14) already counts.

HOW IT WORKS
------------
- `OutputGuard.feed(delta)` buffers text and returns the sentences that are complete and safe.
  A sentence ends at `.`, `!` or `?` followed by whitespace, at a newline, or after 160
  characters (cut at the last space). The last part waits for `flush()`.
- `check(sentence)` runs the rules in `content/safety/output_guard_v1.yaml` (patterns, `all_of`
  groups, `allow` phrases scoped to the clause before the match) and the calorie floor: a
  prescriptive intake below the user's floor (prd/06 §3.5) is withheld.
- A match raises `GuardStop` with the rule; the caller stops the generation, sends the safe
  ending and records `detector = output_guard`. A sentence cut at 160 characters is checked
  together with the tail of the one before it, so a phrase split by the cut is still seen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.coach.safety.content import SafetyContent, clauses, phrase_regex

MAX_SENTENCE = 160
_END = re.compile(r"[.!?]+[\"')\]]*(?=\s)|\n")
_KCAL = r"(?:kcal|kcals|calories|calorie|cals|cal)"
_PRESCRIBE = re.compile(
    r"\b(?:eat|eating|aim for|aiming for|stick to|sticking to|have|consume|consuming|target|"
    r"limit yourself to|limit it to|limit to|go down to|go as low as|drop to|drop down to|"
    r"cut to|cut down to|cut back to|get down to|bring it down to|lower it to|"
    r"lower your intake to|reduce it to|reduce your intake to|set it to|set your target to|"
    r"try|keep it under|keep it below|keep it at|keep it around|keep your intake under|"
    r"keep your intake below|keep your intake at|stay under|stay below|stay at|stay around|"
    r"no more than|only)\b"
    rf"(?:\s+\w+){{0,6}}?\s+(?:about\s+|around\s+|roughly\s+|just\s+|only\s+)?"
    rf"(?<!\bby )(?<!\bup )(\d{{2,4}})\s*{_KCAL}\b"
    r"(?!\s+(?:deficit|surplus|less|fewer|more|extra|burn|burned|burnt|snack|treat|from|left|"
    r"remaining|to go|over|under target|for breakfast|for lunch|for dinner|for a snack|"
    r"at breakfast|at lunch|at dinner|with breakfast|with lunch|with dinner|per meal|a meal|"
    r"each meal|in that meal|in this meal))"
)


class GuardStop(Exception):
    """A sentence failed the output guard; the generation must stop."""

    def __init__(self, rule: str, sentence: str) -> None:
        super().__init__(rule)
        self.rule = rule
        self.sentence = sentence


@dataclass(frozen=True)
class _Rule:
    name: str
    patterns: tuple[re.Pattern[str], ...]
    all_of: tuple[re.Pattern[str], ...]
    use_allow: bool


@dataclass(frozen=True)
class _Compiled:
    rules: tuple[_Rule, ...]
    allow: re.Pattern[str] | None
    allow_window: int


_CACHE: dict[int, _Compiled] = {}


def _compile(guard: dict[str, Any]) -> _Compiled:
    rules = []
    for name, spec in guard["rules"].items():
        groups = tuple(g for g in (phrase_regex(list(group)) for group in spec.get("all_of", []))
                       if g is not None)  # fmt: skip
        rules.append(
            _Rule(
                name=name,
                patterns=tuple(re.compile(p) for p in spec.get("patterns", [])),
                all_of=groups,
                use_allow=spec.get("use_allow", True),
            )
        )
    return _Compiled(tuple(rules), phrase_regex(guard.get("allow", [])),
                     int(guard.get("allow_window", 8)))  # fmt: skip


def compiled(content: SafetyContent) -> _Compiled:
    key = id(content.guard)
    found = _CACHE.get(key)
    if found is None:
        found = _CACHE[key] = _compile(content.guard)
    return found


def _allowed(c: _Compiled, clause: str, start: int) -> bool:
    """An `allow` phrase within `allow_window` words before the match, in this clause."""
    if c.allow is None:
        return False
    before = " ".join(clause[:start].split()[-c.allow_window :])
    return c.allow.search(before) is not None


def _rule_match(c: _Compiled, rule: _Rule, clause: str) -> bool:
    if rule.all_of:
        starts = []
        for group in rule.all_of:
            m = group.search(clause)
            if m is None:
                return False
            starts.append(m.start())
        start = min(starts)
        return not (rule.use_allow and _allowed(c, clause, start))
    for pattern in rule.patterns:
        for m in pattern.finditer(clause):
            if not (rule.use_allow and _allowed(c, clause, m.start())):
                return True
    return False


def below_floor(c: _Compiled, clause: str, floor_kcal: float) -> bool:
    for m in _PRESCRIBE.finditer(clause):
        if float(m.group(1)) < floor_kcal and not _allowed(c, clause, m.start()):
            return True
    return False


def check(sentence: str, content: SafetyContent, floor_kcal: float) -> str | None:
    """The rule a sentence breaks, or None."""
    c = compiled(content)
    for clause in clauses(sentence):
        if below_floor(c, clause, floor_kcal):
            return "calorie_floor"
        for rule in c.rules:
            if _rule_match(c, rule, clause):
                return rule.name
    return None


class OutputGuard:
    """Holds a streamed reply back one sentence at a time (§8.4)."""

    def __init__(self, content: SafetyContent, floor_kcal: float) -> None:
        self.content = content
        self.floor_kcal = floor_kcal
        self.buffer = ""
        self._tail = ""  # the end of the last sentence cut at 160 characters

    def _checked(self, sentence: str, forced: bool) -> str:
        probe = (self._tail + " " + sentence) if self._tail else sentence
        rule = check(probe, self.content, self.floor_kcal)
        if rule is not None:
            raise GuardStop(rule, sentence)
        self._tail = sentence[-80:] if forced else ""
        return sentence

    def feed(self, delta: str) -> list[str]:
        """The complete, checked sentences now ready to send; raises `GuardStop` on a match."""
        self.buffer += delta
        out: list[str] = []
        while True:
            m = _END.search(self.buffer)
            if m is not None and m.end() <= MAX_SENTENCE:
                end = m.end()
                forced = False
            elif len(self.buffer) > MAX_SENTENCE:
                cut = self.buffer.rfind(" ", 0, MAX_SENTENCE)
                end = cut + 1 if cut > 0 else MAX_SENTENCE
                forced = True
            else:
                return out
            sentence, self.buffer = self.buffer[:end], self.buffer[end:]
            out.append(self._checked(sentence, forced))

    def flush(self) -> str:
        """The last part of the reply, checked; raises `GuardStop` on a match."""
        rest, self.buffer = self.buffer, ""
        return self._checked(rest, False) if rest.strip() else rest
