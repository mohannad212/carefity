"""prd/05 §9, prd/01 §4.2: the screening forms' content, the review rule and the scoring."""

from __future__ import annotations

import pytest

from app.coach import screening
from app.coach.screening import CURRENT, INSTRUMENTS, UnreviewedScreening, current, load, score
from app.core.problems import ApiError


def _answers(form: screening.Form, yes: int) -> dict[str, bool]:
    return {q.id: i < yes for i, q in enumerate(form.questions)}


@pytest.mark.parametrize("instrument", INSTRUMENTS)
def test_both_forms_load_with_their_wording(instrument: str) -> None:
    form = current(instrument, "development")
    assert form is not None and form.version == CURRENT[instrument]  # type: ignore[index]
    assert form.questions and all(q.text.strip() for q in form.questions)
    assert len({q.id for q in form.questions}) == len(form.questions)
    public = form.public()
    assert public["dev_unreviewed"] is True and "scoring" not in public
    assert [q["id"] for q in public["questions"]] == [q.id for q in form.questions]


@pytest.mark.parametrize("instrument", INSTRUMENTS)
def test_production_refuses_an_unchecked_form(instrument: str) -> None:
    with pytest.raises(UnreviewedScreening):
        current(instrument, "production")
    assert current(instrument, "staging") is not None


def test_an_unknown_instrument_or_version_is_none() -> None:
    assert load("parq_plus", "1999-old", "development") is None
    assert load("astrology", "2026-dev1", "development") is None


def test_parq_plus_is_clear_only_when_every_answer_is_no() -> None:
    form = current("parq_plus", "development")
    assert form is not None and len(form.questions) == 7
    clear = score(form, _answers(form, 0))
    assert (clear.result, clear.restrictions, clear.resources_url) == ("clear", (), None)
    one = score(form, {**_answers(form, 0), "q6": True})
    assert one.result == "refer" and one.flags == ("parq_follow_up",)
    assert one.restrictions == ()  # it asks for a doctor's word; the engine isn't restricted


def test_the_ed_screen_is_positive_from_two_yes_answers() -> None:
    form = current("ed_screen", "development")
    assert form is not None and len(form.questions) == 5
    assert score(form, _answers(form, 1)).result == "clear"
    positive = score(form, _answers(form, 2))
    assert positive.result == "restricted"
    assert positive.restrictions == ("no_weight_loss_targets", "no_calorie_nudges")
    assert positive.flags == ("ed_screen_positive",)
    assert positive.resources_url == "https://findahelpline.com"
    assert score(form, _answers(form, 5)).result == "restricted"


@pytest.mark.parametrize(
    ("change", "issue"),
    [
        (lambda a: a.pop("q1"), "required"),
        (lambda a: a.update(q9=True), "unknown question"),
        (lambda a: a.update(q2="yes"), "must be true or false"),
        (lambda a: a.update(q3=1), "must be true or false"),
    ],
)
def test_answers_are_all_booleans_and_nothing_else(change, issue: str) -> None:  # type: ignore[no-untyped-def]
    form = current("ed_screen", "development")
    assert form is not None
    answers: dict[str, object] = dict(_answers(form, 0))
    change(answers)
    with pytest.raises(ApiError) as err:
        score(form, answers)
    assert err.value.code == "VALIDATION_ERROR"
    assert issue in [f["issue"] for f in err.value.details["fields"]]
