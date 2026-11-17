"""
M5 S9 against Postgres 17: Pro's personalised plan through the job, and the exercise swap
(prd/06 §6, prd/02 §5.10). The model is a stub; nothing here calls Anthropic.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.api.v1.deps import _status_cache
from app.config import settings
from app.db.queries.jobs import ClaimedJob
from app.db.session import WORKER_ROLE, Database
from app.engine import personalise
from app.engine.personalise import ModelCall, PersonalisedChoiceOut
from tests.api.test_plans import _generate, _ready


def _pro(db: Database, user_id: uuid.UUID) -> None:
    with db.engine.begin() as conn:
        conn.execute(
            text("""UPDATE billing.entitlement SET tier = 'pro', status = 'active', source = 'promo'
                     WHERE user_id = :u"""),
            {"u": user_id},
        )
    _status_cache.pop(user_id, None)  # the API caches a user's tier for a few seconds


class FirstOptions:
    """Chooses the second listed exercise of every slot of the first template."""

    model = "claude-opus-5-5"

    def __init__(self, broken_first: bool = False) -> None:
        self.broken_first = broken_first
        self.calls = 0

    def choose(self, messages: list[dict[str, Any]]) -> ModelCall:
        import json

        self.calls += 1
        space = json.loads(messages[0]["content"])["option_space"]
        t = space["templates"][0]
        choice = PersonalisedChoiceOut(
            template_slug="invented" if self.broken_first and self.calls == 1 else t["slug"],
            weekdays=list(range(1, t["days_per_week"] * 2, 2))[: t["days_per_week"]],
            slots=[
                {
                    "day_index": o["day_index"],
                    "slot_index": o["slot_index"],
                    "exercise_slug": o["exercises"][min(1, len(o["exercises"]) - 1)],
                    "sets": o["sets"][0],
                    "rep_min": o["reps"][0],
                    "rep_max": o["reps"][1],
                }
                for o in t["slots"]
                if o["exercises"]
            ],
            rationale="Three spaced sessions, with the variations that suit your gym.",
            notes_for_coach=["Chose second-ranked variations."],
        )
        return ModelCall(
            "ok",
            choice,
            self.model,
            raw_text=choice.model_dump_json(),
            input_tokens=19000,
            output_tokens=5200,
            latency_ms=31000,
        )


@pytest.fixture
def personalisation_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    monkeypatch.setattr(settings, "feature_plan_personalisation", True)


def _job(db: Database, job_id: str) -> ClaimedJob:
    with db.engine.begin() as conn:
        row = conn.execute(
            text("SELECT id, kind, payload, user_id, attempts FROM ops.job WHERE id = :id"),
            {"id": job_id},
        ).one()
    return ClaimedJob(row.id, row.kind, row.payload, row.user_id, row.attempts)


def test_pro_gets_a_personalised_plan_through_the_job(person, personalisation_on) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = _ready(person)
    _pro(db, user_id)
    generated = _generate(client, headers, "onboarding")
    assert generated.status_code == 202, generated.text
    job_id, plan_id = generated.json()["job_id"], generated.json()["plan_id"]
    assert client.get(f"/v1/jobs/{job_id}", headers=headers).json()["status"] == "queued"
    assert client.get(f"/v1/plans/{plan_id}", headers=headers).status_code == 404  # not yet

    model = FirstOptions(broken_first=True)
    worker = Database(db.engine, WORKER_ROLE)
    job = _job(db, job_id)
    assert personalise.run_job(worker, job, model) == {"plan_id": plan_id}
    assert model.calls == 2  # one retry, with the violations
    assert personalise.run_job(worker, job, model) == {"plan_id": plan_id}  # idempotent
    assert model.calls == 2

    with db.engine.begin() as conn:  # the worker marks the job done after the handler
        conn.execute(text("UPDATE ops.job SET status = 'succeeded' WHERE id = :id"), {"id": job_id})
    done = client.get(f"/v1/jobs/{job_id}", headers=headers).json()
    assert (done["status"], done["result"]) == ("succeeded", {"plan_id": plan_id})

    plan = client.get(f"/v1/plans/{plan_id}", headers=headers).json()
    assert (plan["status"], plan["kind"], plan["generated_by"]) == (
        "draft",
        "personalised",
        "engine+claude-opus-5-5",
    )
    assert plan["rationale"].startswith("Three spaced sessions")
    assert client.post(f"/v1/plans/{plan_id}/activate", headers=headers).status_code == 200
    with db.engine.begin() as conn:
        snapshot = conn.execute(
            text("SELECT snapshot FROM training.plan WHERE id = :id"), {"id": plan_id}
        ).scalar_one()
        usage = conn.execute(
            text("""SELECT feature, model, input_tokens, output_tokens, cost_micro_usd, outcome
                      FROM ops.ai_usage_event WHERE user_id = :u ORDER BY created_at"""),
            {"u": user_id},
        ).all()
    p = snapshot["personalisation"]
    assert p["personalised"] and [a["outcome"] for a in p["attempts"]] == ["violations", "ok"]
    assert p["notes_for_coach"] == ["Chose second-ranked variations."]
    assert p["option_space"]["templates"] and snapshot["validator"]["ok"]
    assert len(snapshot["slot_keys"]) == sum(len(s["exercises"]) for s in plan["sessions"])
    assert [(u.feature, u.outcome, u.cost_micro_usd) for u in usage] == [
        ("plan_personalise", "ok", 19000 * 4 + 5200 * 20)
    ] * 2


def test_without_a_key_pro_gets_the_starter_plan_at_once(person, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    client, headers, user_id, db = _ready(person)
    _pro(db, user_id)
    generated = _generate(client, headers).json()
    job = client.get(f"/v1/jobs/{generated['job_id']}", headers=headers).json()
    assert job["status"] == "succeeded"
    assert (
        client.get(f"/v1/plans/{generated['plan_id']}", headers=headers).json()["kind"] == "starter"
    )


def test_a_failed_personalisation_saves_the_starter_plan(person, personalisation_on) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = _ready(person)
    _pro(db, user_id)
    generated = _generate(client, headers).json()

    class Refuses:
        model = "claude-opus-5-5"

        def choose(self, messages: list[dict[str, Any]]) -> ModelCall:
            return ModelCall("refusal", None, self.model, input_tokens=15000, output_tokens=10)

    personalise.run_job(Database(db.engine, WORKER_ROLE), _job(db, generated["job_id"]), Refuses())
    plan = client.get(f"/v1/plans/{generated['plan_id']}", headers=headers).json()
    assert (plan["kind"], plan["generated_by"], plan["rationale"]) == ("starter", "engine", None)


# ---- swap ----


def _active(client, headers):  # type: ignore[no-untyped-def]
    plan_id = _generate(client, headers).json()["plan_id"]
    assert client.post(f"/v1/plans/{plan_id}/activate", headers=headers).status_code == 200
    return client.get("/v1/plans/active", headers=headers).json()


def test_free_users_cant_swap(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = _ready(person)
    plan = _active(client, headers)
    first = plan["sessions"][0]["exercises"][0]
    swapped = client.post(
        "/v1/plans/active/swap-exercise",
        headers=headers,
        json={"plan_exercise_id": first["id"], "reason": "preference"},
    )
    assert (swapped.status_code, swapped.json()["error"]["code"]) == (403, "PRO_REQUIRED")


def test_a_swap_changes_that_slot_in_every_remaining_session(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = _ready(person)
    plan = _active(client, headers)
    _pro(db, user_id)
    first = plan["sessions"][0]["exercises"][0]
    title = plan["sessions"][0]["title"]
    swapped = client.post(
        "/v1/plans/active/swap-exercise",
        headers=headers,
        json={"plan_exercise_id": first["id"], "reason": "preference"},
    )
    assert swapped.status_code == 200, swapped.text
    new = swapped.json()["plan_exercise"]
    assert new["id"] == first["id"] and new["slug"] != first["slug"]
    after = client.get("/v1/plans/active", headers=headers).json()
    assert after["row_version"] == plan["row_version"] + 1
    same_slot = [
        e
        for s in after["sessions"]
        if s["title"] == title
        for e in s["exercises"]
        if e["position"] == first["position"]
    ]
    assert {e["slug"] for e in same_slot} == {new["slug"]}
    assert [s["id"] for s in after["sessions"]] == [s["id"] for s in plan["sessions"]]

    # Asking for something that doesn't fit the slot is refused with the reason.
    other = next(
        e
        for s in plan["sessions"]
        for e in s["exercises"]
        if e["exercise_id"] != first["exercise_id"] and e["position"] != first["position"]
    )
    refused = client.post(
        "/v1/plans/active/swap-exercise",
        headers=headers,
        json={
            "plan_exercise_id": first["id"],
            "reason": "preference",
            "replacement_exercise_id": other["exercise_id"],
        },
    )
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "PLAN_VALIDATION_FAILED")
    missing = client.post(
        "/v1/plans/active/swap-exercise",
        headers=headers,
        json={"plan_exercise_id": str(uuid.uuid4()), "reason": "pain"},
    )
    assert missing.status_code == 404


def test_a_swap_still_works_after_a_newer_template_version_is_published(person) -> None:  # type: ignore[no-untyped-def]
    """A plan keeps the template version it was built from: publishing v+1 (with a different
    first slot) must not break swaps in plans built on v (load_templates only has the latest)."""
    client, headers, user_id, db = _ready(person)
    plan = _active(client, headers)
    _pro(db, user_id)
    with db.engine.begin() as conn:
        row = conn.execute(
            text(
                "SELECT t.* FROM training.program_template t"
                " JOIN training.plan p ON p.template_id = t.id WHERE p.id = :p"
            ),
            {"p": plan["id"]},
        ).one()
        body = dict(row.body)
        body["version"] = row.version + 1
        body["days"] = [dict(d) for d in body["days"]]
        body["days"][0]["slots"] = body["days"][0]["slots"][1:]  # v+1 has a different first slot
        conn.execute(
            text(
                "INSERT INTO training.program_template (id, slug, version, goal, level,"
                " days_per_week, location, weeks, author, reviewed_by, status, body, published_at)"
                " VALUES (:id, :slug, :v, :goal, :level, :d, :loc, :w, :a, :r, 'published',"
                " CAST(:b AS jsonb), now())"
            ),
            {"id": uuid.uuid4(), "slug": row.slug, "v": row.version + 1, "goal": row.goal,
             "level": row.level, "d": row.days_per_week, "loc": row.location, "w": row.weeks,
             "a": row.author, "r": row.reviewed_by, "b": json.dumps(body)},
        )  # fmt: skip
    first = plan["sessions"][0]["exercises"][0]
    swapped = client.post(
        "/v1/plans/active/swap-exercise",
        headers=headers,
        json={"plan_exercise_id": first["id"], "reason": "preference"},
    )
    assert swapped.status_code == 200, swapped.text
    assert swapped.json()["plan_exercise"]["slug"] != first["slug"]
