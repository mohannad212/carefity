"""
app/coach/safety/content.py
===========================

WHY THIS FILE EXISTS
--------------------
The safety layers' words live in `content/safety/*.yaml` (prd/05 §8), not in code, so a
clinician can review them as files (prd/12 §8). This module loads them once, normalises text the
same way for the pre-screen and the output guard, and enforces the review rule: a file whose
`reviewed_by` is null runs locally and on staging (`dev_unreviewed`) and is refused in production.

HOW IT WORKS
------------
- `normalise()`: thousands separators removed ("1,200" -> "1200"), a decimal point spelled out
  ("2.5" -> "2point5"), lower case, accents removed (NFKD), apostrophes dropped ("don't" ->
  "dont"), every other non-letter/digit a space.
- `clauses()`: the text cut at sentence ends and at `, ; :`, each clause normalised. Negation
  and `allow` phrases only reach within their own clause ("No, I passed out" is still a hit).
- `load()`: the three files, checked against `APP_ENV`; cached per environment.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml

SAFETY_DIR = Path(__file__).resolve().parents[3] / "content" / "safety"
FILES = ("prescreen_v1.yaml", "templates_v1.yaml", "output_guard_v1.yaml")

_APOSTROPHES = re.compile(r"['’‘ʼ`]")
_THOUSANDS = re.compile(r"(?<=\d)[,\u00a0](?=\d{3}\b)")
_DECIMAL = re.compile(r"(?<=\d)\.(?=\d)")
_NON_WORD = re.compile(r"[^a-z0-9]+")
_CLAUSE_END = re.compile(r"[.!?\n;:,]+")


class UnreviewedSafetyContent(RuntimeError):
    """Production refuses safety content no clinician has reviewed (prd/12 §8)."""


def _numbers(text: str) -> str:
    """ "1,200" -> "1200"; "2.5" -> "2point5", so a decimal is neither a clause end nor a
    different number ("2.5 days" must not read as "25 days")."""
    return _DECIMAL.sub("point", _THOUSANDS.sub("", text))


def normalise(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", _numbers(text))
    ascii_only = "".join(c for c in decomposed if not unicodedata.combining(c))
    lowered = _APOSTROPHES.sub("", ascii_only.lower())
    return _NON_WORD.sub(" ", lowered).strip()


def clauses(text: str) -> list[str]:
    """The text's clauses, normalised, empty ones dropped."""
    return [c for c in (normalise(part) for part in _CLAUSE_END.split(_numbers(text))) if c]


def phrase_regex(phrases: list[str]) -> re.Pattern[str] | None:
    """One regex for a list of normalised phrases, whole words only, longest first."""
    cleaned = sorted({normalise(p) for p in phrases if normalise(p)}, key=len, reverse=True)
    if not cleaned:
        return None
    body = "|".join(r"\s+".join(re.escape(w) for w in p.split()) for p in cleaned)
    return re.compile(rf"\b(?:{body})\b")


@dataclass(frozen=True)
class SafetyContent:
    prescreen: dict[str, Any]
    templates: dict[str, Any]
    guard: dict[str, Any]
    unreviewed: tuple[str, ...]  # the files with `reviewed_by: null`

    @property
    def dev_unreviewed(self) -> bool:
        return bool(self.unreviewed)


def read(directory: Path = SAFETY_DIR) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name in FILES:
        with (directory / name).open(encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if not isinstance(data, dict) or "reviewed_by" not in data:
            raise ValueError(f"{name}: a safety file must carry `reviewed_by` (prd/12 §8)")
        out[name] = data
    return out


def check(files: dict[str, dict[str, Any]], app_env: str) -> SafetyContent:
    unreviewed = tuple(n for n, d in files.items() if not d.get("reviewed_by"))
    if unreviewed and app_env == "production":
        raise UnreviewedSafetyContent(
            "production refuses safety content no clinician has reviewed (prd/12 §8): "
            + ", ".join(unreviewed)
        )
    return SafetyContent(
        prescreen=files["prescreen_v1.yaml"],
        templates=files["templates_v1.yaml"],
        guard=files["output_guard_v1.yaml"],
        unreviewed=unreviewed,
    )


@cache
def load(app_env: str) -> SafetyContent:
    return check(read(), app_env)
