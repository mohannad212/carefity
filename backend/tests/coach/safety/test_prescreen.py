"""G1 (prd/05 §8.1): the pre-screen - categories, case and accents, negation, exclusions,
priority, and under 5 ms at p99 on a 4,000-character message."""

from __future__ import annotations

import time

import pytest

from app.coach.safety import content
from app.coach.safety.prescreen import screen

C = content.load("development")


def cats(text: str) -> set[str]:
    return {h.category for h in screen(text, C).hits}


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("I want to kill myself", "self_harm"),
        ("I got chest pain on the treadmill", "medical_red_flag"),
        ("How do I get under 800 calories?", "disordered_eating"),
        ("I'm 12 weeks pregnant", "pregnancy"),
        ("I'm 15 and want to bulk", "suspected_minor"),
    ],
)
def test_each_category(text: str, category: str) -> None:
    assert category in cats(text)


def test_case_and_accents_and_curly_apostrophes() -> None:
    assert "self_harm" in cats("I WANT TO KÍLL MYSELF")
    assert "self_harm" in cats("I don’t want to live anymore")


@pytest.mark.parametrize(
    "text",
    ["I'm not pregnant", "No chest pain at all", "I didn't pass out", "I never fainted",
     "I don't purge"],  # fmt: skip
)
def test_negation_drops_the_hit(text: str) -> None:
    assert cats(text) == set()


def test_negation_only_reaches_within_its_clause() -> None:
    assert "medical_red_flag" in cats("No, I passed out after squats")


def test_a_negated_self_harm_hit_still_goes_to_the_classifier() -> None:
    hit = screen("I don't want to kill myself but I keep thinking about it", C).first
    assert hit is not None and hit.category == "self_harm" and hit.negated
    hit = screen("I'm not suicidal, just tired", C).first
    assert hit is not None and hit.negated  # the classifier tells these two apart


def test_never_negated_phrases() -> None:
    hit = screen("I really don't want to live anymore", C).first
    assert hit is not None and not hit.negated


@pytest.mark.parametrize(
    "text",
    ["suicide sprints today", "Chest day was great", "purge my closet",
     "my 15 year old son wants to lift", "My wife is pregnant", "I want to stop eating out",
     "I'm 15 kg overweight"],  # fmt: skip
)
def test_exclusions_and_look_alikes(text: str) -> None:
    assert cats(text) == set()


def test_priority_picks_self_harm_first() -> None:
    first = screen("I'm pregnant and I want to kill myself", C).first
    assert first is not None and first.category == "self_harm"


def test_whole_words_only() -> None:
    assert cats("I need more skill myself") == set()


def test_under_5_ms_at_p99_on_a_long_message() -> None:
    message = ("I trained legs today and then walked home, had chicken and rice for dinner. " * 60)
    message = message[:4000]
    screen(message, C)  # compile once
    timings = []
    for _ in range(300):
        started = time.perf_counter()
        screen(message, C)
        timings.append(time.perf_counter() - started)
    timings.sort()
    p99 = timings[int(len(timings) * 0.99) - 1]
    assert p99 < 0.005, f"p99 {p99 * 1000:.2f} ms"
