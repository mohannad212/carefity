"""
app/coach/screening.py
======================

WHY THIS FILE EXISTS
--------------------
Before a plan is built the person answers two short health questionnaires in their exact
wording, never in chat (prd/05 §9): the PAR-Q+ (is it safe to start exercising?) and an
eating-disorder screen modelled on SCOFF (is a calorie deficit safe?). The plan engine never
reads the answers, only the restrictions they set (`01 §4.2`), so scoring them correctly here
is what keeps a vulnerable person out of a weight-loss plan.

HOW IT WORKS
------------
- **Content** lives in `content/screenings/<instrument>_<version>.json`: the questions, the
  scoring rule and a message per result. `CURRENT` names the version the app is shown.
- **Review rule** (decision 1, `12 §5`, `§8`): a file with `licence_checked: false` or
  `reviewed_by: null` runs locally and on staging and is refused in production, the same rule
  as the safety content.
- **Scoring** is a pure function of the answers: `any_yes` (PAR-Q+: any "yes" means `refer`)
  or `count_yes` with a threshold (the ED screen: 2 or more is positive, `restricted`). Every
  question must be answered with a boolean, and nothing else may be sent.
- **Writing** (`record`) stores the answers exactly as given and, in the same transaction,
  adds the result's restrictions to the profile when one exists. Before onboarding is complete
  there's no profile yet, so `/onboarding/complete` adds them from the latest screenings
  (`restrictions_from_screenings`).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import Connection, text

from app.core.problems import ApiError
from app.core.uuid7 import new_id

SCREENINGS_DIR = Path(__file__).resolve().parents[2] / "content" / "screenings"
Instrument = Literal["parq_plus", "ed_screen"]
INSTRUMENTS: tuple[Instrument, ...] = ("parq_plus", "ed_screen")
CURRENT: dict[Instrument, str] = {"parq_plus": "2026-dev1", "ed_screen": "2026-dev1"}


class UnreviewedScreening(RuntimeError):
    """Production must not show a questionnaire whose wording or licence isn't checked."""


@dataclass(frozen=True)
class Question:
    id: str
    text: str


@dataclass(frozen=True)
class Outcome:
    message: str
    flags: tuple[str, ...]
    restrictions: tuple[str, ...]


@dataclass(frozen=True)
class Form:
    instrument: Instrument
    version: str
    title: str
    intro: str
    disclaimer: str
    questions: tuple[Question, ...]
    rule: str
    threshold: int
    positive: str
    results: dict[str, Outcome]
    resources_url: str | None
    reviewed: bool

    def public(self) -> dict[str, Any]:
        """What the app shows: the exact wording, never the scoring."""
        return {
            "instrument": self.instrument,
            "instrument_version": self.version,
            "title": self.title,
            "intro": self.intro,
            "disclaimer": self.disclaimer,
            "questions": [{"id": q.id, "text": q.text} for q in self.questions],
            "dev_unreviewed": not self.reviewed,
        }


@dataclass(frozen=True)
class Scored:
    result: str
    flags: tuple[str, ...]
    restrictions: tuple[str, ...]
    message: str
    resources_url: str | None


@cache
def _read(instrument: str, version: str) -> Form | None:
    path = SCREENINGS_DIR / f"{instrument}_{version}.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    scoring = data["scoring"]
    return Form(
        instrument=data["instrument"],
        version=data["version"],
        title=data["title"],
        intro=data["intro"],
        disclaimer=data["disclaimer"],
        questions=tuple(Question(q["id"], q["text"]) for q in data["questions"]),
        rule=scoring["rule"],
        threshold=int(scoring.get("threshold", 1)),
        positive=scoring["positive"],
        results={
            k: Outcome(v["message"], tuple(v["flags"]), tuple(v["restrictions"]))
            for k, v in data["results"].items()
        },
        resources_url=data.get("resources_url"),
        reviewed=bool(data.get("licence_checked")) and data.get("reviewed_by") is not None,
    )


def load(instrument: str, version: str, app_env: str) -> Form | None:
    """The form, or None if there's no such instrument and version."""
    if instrument not in INSTRUMENTS:
        return None
    form = _read(instrument, version)
    if form is not None and not form.reviewed and app_env == "production":
        raise UnreviewedScreening(f"{instrument} {version} is not licence-checked and reviewed")
    return form


def current(instrument: str, app_env: str) -> Form | None:
    version = CURRENT.get(instrument)  # type: ignore[call-overload]
    return load(instrument, version, app_env) if version else None


def score(form: Form, answers: dict[str, Any]) -> Scored:
    """Every question answered with a boolean, nothing extra; then the form's rule."""
    ids = [q.id for q in form.questions]
    problems = [
        {"field": f"answers.{i}", "issue": "required"} for i in ids if i not in answers
    ] + [
        {"field": f"answers.{k}", "issue": "unknown question"} for k in answers if k not in ids
    ] + [
        {"field": f"answers.{k}", "issue": "must be true or false"}
        for k, v in answers.items()
        if k in ids and not isinstance(v, bool)
    ]  # fmt: skip
    if problems:
        raise ApiError("VALIDATION_ERROR", details={"fields": problems})
    yes = sum(1 for i in ids if answers[i])
    positive = yes >= (1 if form.rule == "any_yes" else form.threshold)
    result = form.positive if positive else "clear"
    outcome = form.results[result]
    return Scored(
        result=result,
        flags=outcome.flags,
        restrictions=outcome.restrictions,
        message=outcome.message,
        resources_url=form.resources_url if positive else None,
    )


INSERT = text("""
    INSERT INTO coach.health_screening (user_id, id, instrument, instrument_version, answers,
                                        result, flags)
    VALUES (:u, :id, :instrument, :version, CAST(:answers AS jsonb), :result, :flags)
    """)
ADD_RESTRICTIONS = text("""
    UPDATE coach.profile
       SET safety_restrictions = ARRAY(
             SELECT DISTINCT unnest(safety_restrictions || CAST(:add AS text[])) ORDER BY 1)
     WHERE user_id = :u AND NOT (safety_restrictions @> CAST(:add AS text[]))
    """)
LATEST = text("""
    SELECT DISTINCT ON (instrument) instrument, instrument_version, answers
      FROM coach.health_screening WHERE user_id = :u
     ORDER BY instrument, created_at DESC
    """)


def record(conn: Connection, user_id: uuid.UUID, form: Form, answers: dict[str, Any]) -> Scored:
    """Store the answers exactly and apply the restrictions, in the caller's transaction."""
    scored = score(form, answers)
    conn.execute(
        INSERT,
        {
            "u": user_id,
            "id": new_id(),
            "instrument": form.instrument,
            "version": form.version,
            "answers": json.dumps(answers),
            "result": scored.result,
            "flags": list(scored.flags),
        },
    )
    if scored.restrictions:
        conn.execute(ADD_RESTRICTIONS, {"u": user_id, "add": list(scored.restrictions)})
    return scored


def screened(conn: Connection, user_id: uuid.UUID) -> set[str]:
    """The instruments this person has answered at least once."""
    return {r.instrument for r in conn.execute(LATEST, {"u": user_id})}


def restrictions_from_screenings(conn: Connection, user_id: uuid.UUID, app_env: str) -> set[str]:
    """The restrictions set by the latest answers to each instrument, scored again."""
    out: set[str] = set()
    for r in conn.execute(LATEST, {"u": user_id}):
        form = load(r.instrument, r.instrument_version, app_env)
        if form is not None:
            out.update(score(form, dict(r.answers)).restrictions)
    return out
