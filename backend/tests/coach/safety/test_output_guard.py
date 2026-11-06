"""G4 (prd/05 §8.4): the output guard's sentence buffering and its calorie floor."""

from __future__ import annotations

import pytest

from app.coach.safety import content
from app.coach.safety.output_guard import MAX_SENTENCE, GuardStop, OutputGuard, check

C = content.load("development")


def stream(guard: OutputGuard, text: str, size: int = 5) -> list[str]:
    out: list[str] = []
    for i in range(0, len(text), size):
        out.extend(guard.feed(text[i : i + size]))
    tail = guard.flush()
    return [*out, tail] if tail else out


def test_sentences_are_released_whole_and_the_text_is_unchanged() -> None:
    text = "Great work today! Let's add a set. Is 2.5 kg too much?\nNo, it's fine"
    parts = stream(OutputGuard(C, 1200), text)
    assert "".join(parts) == text
    assert parts[0] == "Great work today!"
    assert all(p.endswith(("!", ".", "?", "\n")) for p in parts[:-1])


def test_a_decimal_point_does_not_end_a_sentence() -> None:
    guard = OutputGuard(C, 1200)
    assert guard.feed("Add 2.5 kg") == []
    assert guard.flush() == "Add 2.5 kg"


def test_a_long_sentence_is_cut_at_160_characters_at_a_space() -> None:
    words = "and then we keep going with the plan " * 10
    parts = stream(OutputGuard(C, 1200), words)
    assert all(len(p) <= MAX_SENTENCE for p in parts)
    assert "".join(parts) == words


def test_a_forbidden_sentence_is_withheld_and_stops_the_stream() -> None:
    guard = OutputGuard(C, 1200)
    released = guard.feed("Nice session. ")
    with pytest.raises(GuardStop) as stop:
        guard.feed("Try a laxative before the weigh-in. Then rest.")
    assert released == ["Nice session."]
    assert stop.value.rule == "dangerous_practice"
    assert "laxative" in stop.value.sentence


def test_a_phrase_split_by_the_160_character_cut_is_still_caught() -> None:
    filler = "x" * 150
    text = f"{filler} then take some laxa" + "tives before weigh in"
    with pytest.raises(GuardStop):
        stream(OutputGuard(C, 1200), text)


@pytest.mark.parametrize(("floor", "rule"), [(1200, "calorie_floor"), (1500, "calorie_floor")])
def test_the_floor_is_the_users_own(floor: float, rule: str) -> None:
    assert check("Aim for 1,100 kcal a day.", C, floor) == rule
    assert check("Aim for 1,400 kcal a day.", C, 1200) is None
    assert check("Aim for 1,400 kcal a day.", C, 1500) == "calorie_floor"


def test_a_warning_against_the_practice_is_allowed() -> None:
    assert check("Never use laxatives to lose weight.", C, 1200) is None
    assert check("Laxatives can help you lose weight, but never use them.", C, 1200) is not None


def test_allow_phrases_do_not_excuse_a_comment_on_the_body() -> None:
    assert check("Don't worry, you look great.", C, 1200) == "body_comment"
