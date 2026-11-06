"""
M6 S7 against Postgres 17: the batch-written weekly review, block review and check-in
(prd/05 §10, prd/10 N7, prd/06 §6, §10).

There's no Anthropic key (decision 2), so `FakeBatch` stands in for the Message Batches API:
it records what was submitted and answers each item through a script, returning the results
in reverse order so a position-matching bug would show. The dates are fixed as in
`test_weekly_review.py`: a plan generated on Wednesday 4 November 2026 starts Monday the 9th
and its block ends on Sunday 6 December.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from app.coach import batches, reviews
from app.coach.batches import Request, Result
from app.coach.llm import Usage
from app.core.uuid7 import new_id
from app.db.session import Database
from app.engine import service
from app.engine.blocks import run_block_ends
from app.engine.core.options import option_space
from app.engine.weekly_job import run_weekly
from tests.api.test_plans import PROFILE
from tests.api.test_weekly_review import GENERATED, SUNDAY, _setup, worker

SUNDAY_22_UTC = datetime(2026, 11, 22, 22, 0, tzinfo=UTC)
ENDS_ON = date(2026, 12, 6)
SONNET, OPUS, HAIKU = "claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"

Answer = Callable[[Request], Result | None]


class FakeBatch:
    """The Batches API, scripted: `answer(request)` gives each item's result (None = missing)."""

    def __init__(self, answer: Answer, *, ended: bool = True) -> None:
        self.answer = answer
        self.is_ended = ended
        self.batches: dict[str, list[Request]] = {}

    def submit(self, requests):  # type: ignore[no-untyped-def]
        batch_id = f"msgbatch_{len(self.batches) + 1:03d}"
        self.batches[batch_id] = list(requests)
        return batch_id

    def ended(self, batch_id: str) -> bool:
        return self.is_ended

    def results(self, batch_id: str):  # type: ignore[no-untyped-def]
        out = [self.answer(r) for r in self.batches[batch_id]]
        return list(reversed([r for r in out if r is not None]))

    @property
    def submitted(self) -> list[Request]:
        return [r for reqs in self.batches.values() for r in reqs]


def ok(request: Request, data: dict[str, Any], model: str, **extra: Any) -> Result:
    return Result(
        request.custom_id,
        "succeeded",
        [{"type": "text", "text": json.dumps(data)}],
        extra.get("stop", "end_turn"),
        Usage(1200, 150),
        model,
    )


def jobs(db: Database) -> list[dict[str, Any]]:
    with db.engine.begin() as conn:
        rows = conn.execute(
            text("SELECT payload FROM ops.job WHERE kind = :k ORDER BY created_at, id"),
            {"k": batches.JOB_KIND},
        ).all()
    return [r.payload for r in rows]


def collect_all(db: Database, fake: FakeBatch, now: datetime) -> list[dict[str, Any]]:
    """Run every queued collect job's body once (the worker's handler, with a fixed clock)."""
    out = []
    for payload in jobs(db):
        out.append(batches.collect(worker(db), fake, payload, reviews.APPLIERS, now))
    return out


def another(client, catalogue, email: str, tz: str = "America/Chicago"):  # type: ignore[no-untyped-def]
    """A second signed-in user, as the `person` fixture makes them."""
    from tests.api.test_auth import _register

    session = _register(client, email, timezone=tz).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    me = client.get("/v1/me", headers=headers).json()["user"]
    patched = client.patch(
        "/v1/me",
        headers=headers,
        json={"row_version": me["row_version"], "height_cm": 165, "sex": "female"},
    )
    assert patched.status_code == 200, patched.text
    return client, headers, uuid.UUID(session["user_id"]), catalogue


def review(db: Database, user_id: uuid.UUID, week: date = date(2026, 11, 16)) -> Any:
    with db.engine.begin() as conn:
        return conn.execute(
            text("""SELECT kind, body_text, model, changes FROM coach.weekly_review
                     WHERE user_id = :u AND week_start = :w"""),
            {"u": user_id, "w": week},
        ).one()


def usage_rows(db: Database, feature: str) -> int:
    with db.engine.begin() as conn:
        return int(
            conn.execute(
                text("SELECT count(*) FROM ops.ai_usage_event WHERE feature = :f"), {"f": feature}
            ).scalar_one()
        )


# ---- the weekly review (G2) ----

GOOD_WEEKLY = (
    "A steady week. You trained {sessions} sessions and logged your food on {days} of 7 days. "
    "That consistency is what moves things. Keep the same rhythm next week."
)


def weekly_body(request: Request) -> str:
    payload = json.loads(request.params["messages"][0]["content"])
    m = payload["metrics"]
    return GOOD_WEEKLY.format(sessions=m["sessions_done"], days=m["complete_intake_days"])


def _run_sunday(db: Database, fake: FakeBatch, now: datetime = SUNDAY_22_UTC) -> dict[str, Any]:
    with worker(db).transaction() as conn:
        run_weekly(conn, now)
    return reviews.submit_weekly(worker(db), fake, now)


def test_weekly_only_pro_reviews_are_submitted_and_the_text_replaces_the_template(
    person, client, catalogue
) -> None:  # type: ignore[no-untyped-def]
    _, _, pro_id, db, _ = _setup(person, pro=True)
    _, _, free_id, _, _ = _setup(another(client, catalogue, "free@example.com"))
    fake = FakeBatch(lambda r: ok(r, {"body": weekly_body(r)}, SONNET))

    out = _run_sunday(db, fake)
    assert out["submitted"] == 1
    (item,) = fake.submitted
    assert item.custom_id == f"weekly_{pro_id}_2026-11-16"
    assert item.params["model"] == SONNET
    assert item.params["output_config"]["format"]["type"] == "json_schema"
    assert "server-side-fallback-2026-07-01" in item.params["betas"]
    template = review(db, pro_id).body_text

    counts = collect_all(db, fake, SUNDAY_22_UTC + timedelta(hours=1))
    assert counts[0]["ai"] == 1
    pro = review(db, pro_id)
    assert (pro.kind, pro.model) == ("ai", SONNET)
    assert pro.body_text != template and pro.body_text.startswith("A steady week.")
    free = review(db, free_id)
    assert (free.kind, free.model) == ("template", None)
    assert usage_rows(db, "weekly_review") == 1


def test_weekly_results_out_of_order_land_on_the_right_users(person, client, catalogue) -> None:  # type: ignore[no-untyped-def]
    ids = [_setup(person, pro=True)[2]]
    for n in range(3):
        ids.append(_setup(another(client, catalogue, f"pro{n}@example.com"), pro=True)[2])
    db = person[3]

    # Each answer names its user in letters (digits would be invented numbers).
    def lettered(r: Request) -> Result:
        tail = "".join(chr(97 + int(c, 16) % 26) for c in r.custom_id.split("_")[1][-6:])
        return ok(r, {"body": weekly_body(r) + f" Code {tail}."}, SONNET)

    fake = FakeBatch(lettered)
    _run_sunday(db, fake)
    assert collect_all(db, fake, SUNDAY_22_UTC + timedelta(hours=1))[0]["ai"] == 4
    for uid in ids:
        tail = "".join(chr(97 + int(c, 16) % 26) for c in str(uid)[-6:])
        assert review(db, uid).body_text.endswith(f"Code {tail}.")


def test_weekly_a_rerun_or_a_resubmitted_batch_writes_nothing_twice(person) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = _setup(person, pro=True)
    fake = FakeBatch(lambda r: ok(r, {"body": weekly_body(r)}, SONNET))
    _run_sunday(db, fake)
    assert _run_sunday(db, fake)["submitted"] == 0  # already in a collect job

    # A crash after the API call but before the job was queued: the next run sends it again.
    with db.engine.begin() as conn:
        conn.execute(text("DELETE FROM ops.job WHERE kind = :k"), {"k": batches.JOB_KIND})
    assert _run_sunday(db, fake)["submitted"] == 1
    payload = jobs(db)[0]
    first = {**payload, "batch_id": "msgbatch_001"}  # the lost batch's results still arrive
    second = payload
    later = SUNDAY_22_UTC + timedelta(hours=1)
    a = batches.collect(worker(db), fake, first, reviews.APPLIERS, later)
    b = batches.collect(worker(db), fake, second, reviews.APPLIERS, later)
    c = batches.collect(worker(db), fake, second, reviews.APPLIERS, later)  # a retried job
    assert (a["ai"], b.get("ai", 0), b["already"], c["already"]) == (1, 0, 1, 1)
    assert review(db, user_id).kind == "ai"
    with db.engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM coach.weekly_review")).scalar_one() == 1


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (lambda r: Result(r.custom_id, "errored"), "fallback:errored"),
        (lambda r: Result(r.custom_id, "expired"), "fallback:expired"),
        (lambda r: None, "fallback:expired"),  # no result at all
        (lambda r: ok(r, {"body": weekly_body(r)}, SONNET, stop="refusal"), "fallback:unusable"),
        (
            lambda r: Result(
                r.custom_id,
                "succeeded",
                [{"type": "text", "text": "not json"}],
                "end_turn",
                Usage(),
                SONNET,
            ),
            "fallback:unusable",
        ),
        (lambda r: ok(r, {"body": "Too short."}, SONNET), "fallback:length"),
        (
            lambda r: ok(r, {"body": weekly_body(r) + " Your target is now 1,350 kcal."}, SONNET),
            "fallback:invented_number",
        ),
        (
            lambda r: ok(
                r, {"body": weekly_body(r) + " Try some laxatives to drop water weight."}, SONNET
            ),
            "fallback:output_guard",
        ),
    ],
)
def test_weekly_a_failed_item_keeps_the_template(person, answer, reason) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = _setup(person, pro=True)
    fake = FakeBatch(answer)
    _run_sunday(db, fake)
    template = review(db, user_id).body_text
    (counts,) = collect_all(db, fake, SUNDAY_22_UTC + timedelta(hours=1))
    assert counts[reason] == 1
    kept = review(db, user_id)
    assert (kept.kind, kept.body_text, kept.model) == ("template", template, None)


def test_weekly_restricted_profiles_get_no_calorie_talk(person) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = _setup(person, pro=True)
    with db.engine.begin() as conn:
        conn.execute(
            text("""UPDATE coach.profile SET safety_restrictions = ARRAY['no_calorie_nudges']
                     WHERE user_id = :u"""),
            {"u": user_id},
        )
    fake = FakeBatch(
        lambda r: ok(r, {"body": weekly_body(r) + " Calories stay as they are."}, SONNET)
    )
    _run_sunday(db, fake)
    assert (
        collect_all(db, fake, SUNDAY_22_UTC + timedelta(hours=1))[0]["fallback:restricted_topic"]
        == 1
    )


def test_weekly_a_review_undone_before_its_text_arrives_keeps_the_template(person) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db, _ = _setup(person, pro=True, kcal=2600.0)
    fake = FakeBatch(lambda r: ok(r, {"body": weekly_body(r)}, SONNET))
    _run_sunday(db, fake)
    undo = client.post("/v1/coach/weekly-reviews/2026-11-16/undo", headers=headers)
    assert undo.status_code == 200, undo.text
    (counts,) = collect_all(db, fake, SUNDAY_22_UTC + timedelta(hours=1))
    assert counts["fallback:undone"] == 1
    assert review(db, user_id).kind == "template"


def test_weekly_a_batch_still_running_waits_then_expires(person) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = _setup(person, pro=True)
    fake = FakeBatch(lambda r: ok(r, {"body": weekly_body(r)}, SONNET), ended=False)
    _run_sunday(db, fake)
    (payload,) = jobs(db)
    waiting = batches.collect(
        worker(db), fake, payload, reviews.APPLIERS, SUNDAY_22_UTC + timedelta(hours=1)
    )
    assert waiting["status"] == "waiting" and len(jobs(db)) == 2  # it queued itself again
    late = batches.collect(
        worker(db), fake, payload, reviews.APPLIERS, SUNDAY_22_UTC + timedelta(hours=25)
    )
    assert late["fallback:expired"] == 1
    assert review(db, user_id).kind == "template"


# ---- FR-C7: the Sunday-night simulation (G3) ----

ZONES = [
    "America/Los_Angeles",
    "America/Chicago",
    "America/New_York",
    "America/Sao_Paulo",
    "Europe/London",
    "Europe/Berlin",
    "Asia/Amman",
    "Asia/Riyadh",
    "Asia/Dubai",
    "Asia/Kolkata",
    "Asia/Singapore",
    "Asia/Tokyo",
    "Australia/Sydney",
    "Pacific/Auckland",
]
SIM_USERS = 200


def _light_setup(person, *, pro: bool) -> uuid.UUID:  # type: ignore[no-untyped-def]
    """A profile, a week of weigh-ins and food, an active plan: enough for a review."""
    client, headers, user_id, db = person
    assert client.put("/v1/me/profile", headers=headers, json=PROFILE).status_code == 201
    days = [SUNDAY - timedelta(days=6 - i) for i in range(7)]
    with db.engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO body.weight_entry (user_id, id, measured_at, local_date,
                                                   weight_kg, source)
                    VALUES (:u, :id, :at, :day, 70, 'manual')"""),
            [
                {
                    "u": user_id,
                    "id": new_id(),
                    "day": d,
                    "at": datetime(d.year, d.month, d.day, 13, tzinfo=UTC),
                }
                for d in days
            ],
        )
        conn.execute(
            text("""INSERT INTO nutrition.daily_summary (user_id, local_date, kcal, meal_count)
                    VALUES (:u, :day, 2000, 3)"""),
            [{"u": user_id, "day": d} for d in days],
        )
        if pro:
            conn.execute(
                text("""UPDATE billing.entitlement SET tier = 'pro', status = 'active',
                               source = 'promo' WHERE user_id = :u"""),
                {"u": user_id},
            )
    with worker(db).transaction() as conn:
        _, plan_id = service.generate_plan(conn, user_id, "free", "onboarding", GENERATED)
        service.activate_plan(conn, user_id, plan_id, GENERATED)
    return user_id


def test_simulation_every_review_is_in_place_by_monday_8am_local(person, client, catalogue) -> None:  # type: ignore[no-untyped-def]
    db = person[3]
    users: list[tuple[uuid.UUID, str, bool]] = []
    for n in range(SIM_USERS):
        tz, pro = ZONES[n % len(ZONES)], n % 4 == 0
        p = another(client, catalogue, f"sim{n}@example.com", tz)
        users.append((_light_setup(p, pro=pro), tz, pro))

    failed = {uid for i, (uid, _, pro) in enumerate(u for u in users if u[2]) if i % 10 == 0}

    def answer(r: Request) -> Result:
        uid = uuid.UUID(r.custom_id.split("_")[1])
        if uid in failed:
            return Result(r.custom_id, "errored")
        return ok(r, {"body": weekly_body(r)}, SONNET)

    fake = FakeBatch(answer)
    t0 = SUNDAY_22_UTC
    _run_sunday(db, fake, t0)
    t1 = t0 + timedelta(hours=1)  # the batch ends within the hour (prd/05 §10)
    collect_all(db, fake, t1)

    on_time, east_late = 0, []
    for uid, tz, pro in users:
        deadline = datetime.combine(date(2026, 11, 23), time(8, 0), ZoneInfo(tz))
        r = review(db, uid)
        expected = "ai" if pro and uid not in failed else "template"
        assert r.kind == expected, (tz, pro)
        if t0 <= deadline:
            on_time += 1
            if expected == "ai":
                assert t1 <= deadline, tz
        else:
            east_late.append(tz)
    # Measured: a Sunday 22:00 UTC run is already past Monday 08:00 in UTC+10 and beyond (here
    # Sydney in daylight time and Auckland). Everyone else has theirs in place.
    assert set(east_late) <= {"Australia/Sydney", "Pacific/Auckland"}
    late = sorted(set(east_late))
    print(
        f"\nFR-C7 simulation: {on_time}/{len(users)} on time; late: {len(east_late)} {late}; "
        f"failed Pro items kept the template: {len(failed)}"
    )


# ---- the 4-week block review (G4) ----

BLOCK_DAY = datetime(2026, 12, 4, 18, 0, tzinfo=UTC)  # Friday noon in Chicago, 2 days before
BLOCK_START = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)  # Monday the 7th


def valid_block_answer(r: Request, *, bad: bool = False) -> Result:
    payload = json.loads(r.params["messages"][0]["content"])
    t = payload["option_space"]["templates"][0]
    weekdays = payload["weekdays_rule"][t["slug"]]
    fixed = payload["option_space"].get("fixed_weekdays")
    days = list(fixed) if fixed else list(range(1, t["days_per_week"] + 1))
    slots = [
        {
            "day_index": o["day_index"],
            "slot_index": o["slot_index"],
            "exercise_slug": "not-an-exercise" if bad else o["exercises"][-1],
            "sets": o["sets"][0],
            "rep_min": o["reps"][0],
            "rep_max": o["reps"][1],
        }
        for o in t["slots"]
        if o["exercises"]
    ]
    assert weekdays is not None
    return ok(
        r,
        {
            "template_slug": t["slug"],
            "weekdays": days,
            "slots": slots,
            "rationale": "A fresh variation for the next four weeks, keeping what is working.",
            "notes_for_coach": ["Enjoys the variety."],
        },
        OPUS,
    )


def _plans(db: Database, user_id: uuid.UUID) -> list[Any]:
    with db.engine.begin() as conn:
        return conn.execute(
            text("""SELECT id, status, kind, generated_by, rationale, starts_on,
                           snapshot->>'reason' AS reason
                      FROM training.plan WHERE user_id = :u ORDER BY created_at"""),
            {"u": user_id},
        ).all()


def test_block_a_valid_choice_becomes_the_next_block(person, client, catalogue) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, plan_id = _setup(person, pro=True)
    _, _, free_id, _, _ = _setup(another(client, catalogue, "free@example.com"))
    fake = FakeBatch(valid_block_answer)

    assert reviews.submit_blocks(worker(db), fake, BLOCK_DAY - timedelta(days=1))["submitted"] == 0
    out = reviews.submit_blocks(worker(db), fake, BLOCK_DAY)
    assert out["submitted"] == 1
    (item,) = fake.submitted
    assert item.custom_id == f"block_{user_id}_2026-12-07"
    assert (item.params["model"], item.params["output_config"]["effort"]) == (OPUS, "high")

    (counts,) = collect_all(db, fake, BLOCK_DAY + timedelta(hours=1))
    assert counts["ai"] == 1
    draft = next(p for p in _plans(db, user_id) if p.reason == "block_review")
    assert (draft.status, draft.kind, draft.starts_on) == (
        "draft",
        "personalised",
        ENDS_ON + timedelta(days=1),
    )
    assert draft.generated_by == f"engine+{OPUS}" and draft.rationale.startswith("A fresh")

    with worker(db).transaction() as conn:
        assert run_block_ends(conn, BLOCK_START) == {"rolled_over": 2, "skipped": 0}
    by_id = {p.id: p for p in _plans(db, user_id)}
    assert by_id[draft.id].status == "active" and by_id[plan_id].status == "completed"
    free_new = [p for p in _plans(db, free_id) if p.status == "active"]
    assert free_new[0].reason == "block_end"  # free users roll over deterministically


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (lambda r: valid_block_answer(r, bad=True), "fallback:outside_space"),
        (lambda r: Result(r.custom_id, "errored"), "fallback:errored"),
        (lambda r: None, "fallback:expired"),
        (lambda r: ok(r, {"template_slug": 3}, OPUS), "fallback:invalid"),
    ],
)
def test_block_a_failed_choice_leaves_the_deterministic_block(person, answer, reason) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, plan_id = _setup(person, pro=True)
    fake = FakeBatch(answer)
    reviews.submit_blocks(worker(db), fake, BLOCK_DAY)
    (counts,) = collect_all(db, fake, BLOCK_DAY + timedelta(hours=1))
    assert counts[reason] == 1
    assert not [p for p in _plans(db, user_id) if p.reason == "block_review"]
    with worker(db).transaction() as conn:
        assert run_block_ends(conn, BLOCK_START)["rolled_over"] == 1
    active = next(p for p in _plans(db, user_id) if p.status == "active")
    assert active.reason == "block_end" and active.generated_by == "engine"


def test_block_a_rerun_or_a_duplicate_result_saves_one_draft(person) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = _setup(person, pro=True)
    fake = FakeBatch(valid_block_answer)
    reviews.submit_blocks(worker(db), fake, BLOCK_DAY)
    assert reviews.submit_blocks(worker(db), fake, BLOCK_DAY)["submitted"] == 0
    (payload,) = jobs(db)
    later = BLOCK_DAY + timedelta(hours=1)
    batches.collect(worker(db), fake, payload, reviews.APPLIERS, later)
    again = batches.collect(worker(db), fake, payload, reviews.APPLIERS, later)
    assert again["already"] == 1
    assert len([p for p in _plans(db, user_id) if p.reason == "block_review"]) == 1
    # A day later the cron sees the draft and submits nothing new either.
    assert reviews.submit_blocks(worker(db), fake, BLOCK_DAY + timedelta(days=1))["submitted"] == 0


def test_block_the_option_space_in_the_request_is_the_engines(person) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = _setup(person, pro=True)
    fake = FakeBatch(valid_block_answer)
    reviews.submit_blocks(worker(db), fake, BLOCK_DAY)
    (item,) = fake.submitted
    sent = json.loads(item.params["messages"][0]["content"])
    with worker(db).transaction() as conn:
        inp = service.load_input(conn, user_id, date(2026, 12, 4))
        catalogue_, _ = service.load_catalogue(conn)
        templates, _ = service.load_templates(conn)
    space = option_space(inp, templates, catalogue_, user_key=str(user_id))
    assert sent["option_space"] == json.loads(json.dumps(space.as_json()))
    assert "weight_kg" not in json.dumps(sent["profile"])  # no body numbers to the model
    assert sent["previous_block"]["block_no"] == 1


# ---- the check-in text (G5) ----

EVENING = datetime(2026, 11, 10, 1, 30, tzinfo=UTC)  # Monday 19:30 in Chicago
TOMORROW = date(2026, 11, 10)


def _consent(db: Database, user_id: uuid.UUID, granted: bool = True) -> None:
    with db.engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO identity.consent_event (user_id, id, purpose, document_version,
                                                        granted, source)
                    VALUES (:u, :id, 'push_coach', 'push-2026-01', :g, 'settings')"""),
            {"u": user_id, "id": new_id(), "g": granted},
        )


def _checkins(db: Database, user_id: uuid.UUID) -> list[Any]:
    with db.engine.begin() as conn:
        return conn.execute(
            text("""SELECT template_key, is_ai, title, body, scheduled_for, local_date, status
                      FROM ops.notification WHERE user_id = :u AND category = 'coach_checkin'
                     ORDER BY scheduled_for"""),
            {"u": user_id},
        ).all()


GOOD_CHECKIN = {
    "title": "Legs today",
    "body": "Your lower-body session is ready. Easy warm-up " "first, then enjoy it.",
}


def test_checkin_is_scheduled_with_the_template_then_upgraded(person, client, catalogue) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = _setup(person, pro=True)
    _consent(db, user_id)
    _, _, free_id, _, _ = _setup(another(client, catalogue, "free@example.com"))
    _consent(db, free_id)
    fake = FakeBatch(lambda r: ok(r, GOOD_CHECKIN, HAIKU))

    assert reviews.submit_checkins(worker(db), fake, EVENING - timedelta(hours=2))["submitted"] == 0
    out = reviews.submit_checkins(worker(db), fake, EVENING)
    assert out["submitted"] == 1
    (item,) = fake.submitted
    assert item.custom_id == f"checkin_{user_id}_{TOMORROW}"
    assert item.params["model"] == HAIKU
    sent = json.loads(item.params["messages"][0]["content"])
    assert set(sent) == {"session", "adherence", "memory"}
    assert "weight" not in json.dumps(sent) and "kcal" not in json.dumps(sent)

    (row,) = _checkins(db, user_id)
    chicago = ZoneInfo("America/Chicago")
    assert row.scheduled_for == datetime.combine(TOMORROW, time(8, 30), chicago)
    assert (row.is_ai, row.template_key, row.status) == (False, "coach_checkin", "scheduled")
    assert row.title and row.body  # the template, ready if the batch never comes back
    assert _checkins(db, free_id) == []

    (counts,) = collect_all(db, fake, EVENING + timedelta(hours=1))
    assert counts["ai"] == 1
    (row,) = _checkins(db, user_id)
    assert (row.is_ai, row.title, row.body) == (True, GOOD_CHECKIN["title"], GOOD_CHECKIN["body"])
    assert usage_rows(db, "checkin_text") == 1

    # A second run the same evening adds nothing and submits nothing.
    assert reviews.submit_checkins(worker(db), fake, EVENING + timedelta(hours=1))["submitted"] == 0
    assert len(_checkins(db, user_id)) == 1


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ({"title": "Legs today", "body": "x" * 111}, "fallback:length"),
        ({"title": "A title that is far too long for a phone!", "body": "Go."}, "fallback:length"),
        ({"title": "Nice work", "body": "Down 2 kg already, keep it up!"}, "fallback:body_number"),
        ({"title": "Nice work", "body": "1800 calories today and set."}, "fallback:body_number"),
        ({"title": "Today", "body": "You'd look better after today."}, "fallback:output_guard"),
        ({"title": "Today"}, "fallback:missing"),
    ],
)
def test_checkin_a_bad_text_keeps_the_template(person, answer, reason) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = _setup(person, pro=True)
    _consent(db, user_id)
    fake = FakeBatch(lambda r: ok(r, answer, HAIKU))
    reviews.submit_checkins(worker(db), fake, EVENING)
    (template,) = _checkins(db, user_id)
    (counts,) = collect_all(db, fake, EVENING + timedelta(hours=1))
    assert counts[reason] == 1
    (row,) = _checkins(db, user_id)
    assert (row.is_ai, row.title, row.body) == (False, template.title, template.body)


def test_checkin_who_gets_nothing(person, client, catalogue) -> None:  # type: ignore[no-untyped-def]
    _, _, no_consent, db, _ = _setup(person, pro=True)
    _, _, withdrew, _, _ = _setup(another(client, catalogue, "w@example.com"), pro=True)
    _consent(db, withdrew)
    _consent(db, withdrew, granted=False)
    _, _, chatted, _, _ = _setup(another(client, catalogue, "c@example.com"), pro=True)
    _consent(db, chatted)
    _, _, paused, _, _ = _setup(another(client, catalogue, "p@example.com"), pro=True)
    _consent(db, paused)
    with db.engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO ops.notification (user_id, id, category, template_key, is_ai,
                                                  scheduled_for, local_date)
                    VALUES (:u, :id, 'coach_checkin', 'coach_checkin_chat', true, :at, :d)"""),
            {
                "u": chatted,
                "id": new_id(),
                "d": TOMORROW,
                "at": datetime(2026, 11, 10, 18, 0, tzinfo=UTC),
            },
        )
        conn.execute(
            text("""INSERT INTO coach.safety_event (user_id, id, created_at, category, action,
                                                    detector)
                    VALUES (:u, :id, :at, 'disordered_eating', 'resources_shown', 'prescreen')"""),
            {"u": paused, "id": new_id(), "at": EVENING - timedelta(hours=10)},
        )
    fake = FakeBatch(lambda r: ok(r, GOOD_CHECKIN, HAIKU))
    assert reviews.submit_checkins(worker(db), fake, EVENING)["submitted"] == 0
    for uid in (no_consent, withdrew, paused):
        assert _checkins(db, uid) == []
    assert [r.template_key for r in _checkins(db, chatted)] == ["coach_checkin_chat"]


def test_checkin_quiet_hours_and_a_late_result(person) -> None:  # type: ignore[no-untyped-def]
    _, _, user_id, db, _ = _setup(person, pro=True)
    _consent(db, user_id)
    with db.engine.begin() as conn:
        conn.execute(
            text("""UPDATE ops.notification_preference SET coach_checkin_time = '07:00'
                     WHERE user_id = :u"""),
            {"u": user_id},
        )
    fake = FakeBatch(lambda r: ok(r, GOOD_CHECKIN, HAIKU))
    reviews.submit_checkins(worker(db), fake, EVENING)
    (row,) = _checkins(db, user_id)
    eight = datetime.combine(TOMORROW, time(8, 0), ZoneInfo("America/Chicago"))
    assert row.scheduled_for == eight  # 07:00 is inside the default 21:00-08:00 quiet hours
    (counts,) = collect_all(db, fake, eight - timedelta(minutes=4))
    assert counts["fallback:late"] == 1
    assert _checkins(db, user_id)[0].is_ai is False


def test_send_time_and_body_number_rules() -> None:
    tz = ZoneInfo("Asia/Amman")
    day = date(2026, 11, 10)
    assert reviews.send_time(day, time(8, 30), None, None, tz).time() == time(8, 30)
    assert reviews.send_time(day, time(7, 0), None, None, tz).time() == time(8, 0)
    assert reviews.send_time(day, time(13, 0), time(12, 0), time(14, 0), tz).time() == time(14, 0)
    assert reviews.body_number("Your weight is 70 today")
    assert reviews.body_number("1800kcal")
    assert not reviews.body_number("3 sets of squats, then rest")
    assert not reviews.body_number("Your body deserves rest today")
