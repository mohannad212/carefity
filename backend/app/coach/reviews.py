"""
app/coach/reviews.py
====================

WHY THIS FILE EXISTS
--------------------
The coach's scheduled writing (prd/05 §10, C15), all through the Message Batches API:

- **`weekly`** (Pro, Sonnet 5.5): submitted with the Sunday 22:00 UTC job; writes
  `coach.weekly_review.body_text` with `kind = 'ai'`.
- **`block`** (Pro, Opus 5.5): two local days before the plan's `ends_on`; writes the next
  block as a personalised draft.
- **`checkin`** (Pro with `push_coach`, Haiku 5.5): from 19:00 local, for tomorrow; writes the
  `ops.notification` title and body with `is_ai`.

HOW IT WORKS
------------
- **Template first, AI upgrades it.** What the person gets without the model is in place before
  the batch is even sent: the Sunday job writes every review from the template; the nightly
  check-in run schedules the template check-in; the block end builds the deterministic next
  block. A result only *replaces* that, and only while it's still the template, so a failed,
  expired, refused or rejected item simply leaves it (prd/05 §10: failed items fall back).
- **Checks in code, not only in the prompt:**
  - weekly: every number in the text must be one the metrics, the engine's changes or the
    template contain (the model explains the engine's changes, it can't make new ones); no
    calorie or weight talk for a profile with `no_calorie_nudges` / `no_weight_loss_targets`;
    the output guard (prd/05 §8.4); a review undone before its text arrives keeps the template;
  - block: the choice must be inside the option space as the engine rebuilds it now, and the
    whole plan must pass the validator (V16, E6), exactly as `engine/personalise.py`; there is no
    retry turn in a batch, so a failure means the deterministic block;
  - check-in: title ≤ 40 and body ≤ 110 characters, no digit near a body word (prd/10 N7), the
    output guard; a result arriving later than 5 minutes before the send time is dropped.
- **Idempotent writes:** every `UPDATE` is conditional on the row still being the template (or,
  for a block, on no review draft existing, under a per-user advisory lock), so the same result
  delivered twice, or a resubmitted batch, writes once.
- Every succeeded item is metered in `ops.ai_usage_event` at the batch price (C12, §13.1).

DISCUSSION / DEFENSE QUESTIONS
------------------------------
Q: "Why write the template first instead of waiting for the batch?"
A: Because the batch can take up to 24 hours and can fail. Delivery by Monday 08:00 local
   (FR-C7) is then guaranteed by the template, and the batch only improves the text. The cost
   is that a Pro user who opens the app in the first hour may see the plain version.

Q: "Why does the block review re-derive the option space instead of storing it?"
A: The person may train, log an injury or change equipment between submission and result.
   Checking the choice against the space as it is *now* is the safe check; a choice that no
   longer fits falls back to the deterministic block.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from pydantic import ValidationError
from sqlalchemy import Connection, text

from app.coach import batches, llm
from app.coach.batches import BatchClient, ItemId, Request, Result
from app.coach.safety import content as safety_content
from app.coach.safety.output_guard import check as guard_check
from app.config import settings
from app.core.uuid7 import new_id
from app.db.queries import identity as identity_q
from app.db.queries.jobs import ClaimedJob
from app.engine.core.energy import floor_kcal
from app.engine.core.options import check_choice, option_space, plan_from_choice
from app.engine.core.targets import compute_targets
from app.engine.core.validator import validate
from app.engine.personalise import MEMORY, PersonalisedChoiceOut, first_message
from app.engine.service import (
    _fallbacks,
    _targets_snapshot,
    load_catalogue,
    load_input,
    load_templates,
    local_today,
    save_draft,
)

PROMPTS = Path(__file__).parent / "prompts"
WEEKLY_PROMPT = (PROMPTS / "review_weekly_v1.md").read_text(encoding="utf-8")
BLOCK_PROMPT = (PROMPTS / "review_block_v1.md").read_text(encoding="utf-8")
CHECKIN_PROMPT = (PROMPTS / "checkin_v1.md").read_text(encoding="utf-8")
TEMPLATES = Path(__file__).resolve().parents[2] / "content" / "notifications" / "templates_v1.yaml"

WEEKLY_MIN_CHARS, WEEKLY_MAX_CHARS = 40, 1200
TITLE_MAX, BODY_MAX = 40, 110
BLOCK_DAYS_BEFORE = 2
CHECKIN_FROM = time(19, 0)  # local; the hourly cron picks people up from then until midnight
CHECKIN_DEFAULT_TIME = time(8, 30)
LATE_MARGIN = timedelta(minutes=5)
NOTIFY_PAUSE = timedelta(hours=72)  # prd/10 N10
QUIET_RESTRICTIONS = {"no_calorie_nudges", "no_weight_loss_targets"}
BODY_WORDS = re.compile(
    r"^(weight|weigh|weighed|kg|kgs|kilo|kilos|lb|lbs|pound|pounds|stone|calorie|calories|"
    r"kcal|cal|bmi|fat|waist|hips|chest|body|cm|inch|inches|percent)$"
)
NEAR = 3  # words either side
NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
UUID_LIKE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-")
CALORIE_OR_WEIGHT = re.compile(r"\b(kcal|calorie|calories|weight|weigh|kg|lbs?|pounds?)\b", re.I)


# ---- shared ----


def params(route_name: llm.RouteName, prompt: str, payload: Any, schema: Any) -> dict[str, Any]:
    """A batch item's parameters: the route, its static prefix, structured output."""
    p = llm.request_params(
        llm.route(route_name),
        system=llm.static_system(prompt),
        messages=[{"role": "user", "content": json.dumps(payload, sort_keys=True, default=str)}],
    )
    p["output_config"] = {**p["output_config"], "format": {"type": "json_schema", "schema": schema}}
    # Nothing is replayed, so no thinking block needs binding.
    betas = [b for b in p.pop("betas", []) if b != llm.THINKING_BINDING_BETA]
    p.get("thinking", {}).pop("block_binding", None)
    if betas:
        p["betas"] = betas
    return p


def meter(conn: Connection, item: ItemId, result: Result, route_name: llm.RouteName) -> None:
    if result.status != "succeeded":
        return
    r = llm.route(route_name)
    llm.record_usage(
        conn,
        user_id=item.user_id,
        tier="pro",
        feature=r.feature,
        model=result.model or r.model,
        usage=result.usage,
        latency_ms=0,
        outcome="refusal" if result.stop_reason == "refusal" else "ok",
        batch=True,
    )


SEX = text("SELECT sex FROM identity.app_user WHERE id = :u")


def guard_failure(conn: Connection, user_id: uuid.UUID, value: str) -> str | None:
    """The output-guard rule any sentence of `value` breaks (prd/05 §8.4), or None."""
    content = safety_content.load(settings.app_env)
    floor = floor_kcal(conn.execute(SEX, {"u": user_id}).scalar_one_or_none(), 0.0)
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", value):
        if sentence.strip() and (rule := guard_check(sentence, content, floor)):
            return rule
    return None


def _forms(value: float) -> set[str]:
    v = abs(value)
    return {f"{v:g}", f"{v:.1f}", str(round(v))}


def _text_forms(raw: str) -> set[str]:
    v = float(raw.replace(",", ""))
    return {f"{v:g}", f"{v:.1f}"}


def allowed_numbers(*sources: Any) -> set[str]:
    """Every number (and its rounded forms) found in the sources' values."""
    out: set[str] = set()

    def walk(x: Any) -> None:
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, int | float):
            out.update(_forms(float(x)))
        elif isinstance(x, str):
            if UUID_LIKE.match(x):
                return
            for m in NUMBER.finditer(x):
                out.update(_forms(float(m.group().replace(",", ""))))
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list | tuple):
            for v in x:
                walk(v)

    for s in sources:
        walk(s)
    return out


def invented_numbers(value: str, allowed: set[str]) -> list[str]:
    return [m.group() for m in NUMBER.finditer(value) if not (_text_forms(m.group()) & allowed)]


def body_number(value: str) -> bool:
    """A digit within 3 words of a body word (prd/10 N7): '70 kg', 'weight is 70', '1800kcal'."""
    tokens = re.findall(r"[a-z]+|\d+", value.lower())
    for i, tok in enumerate(tokens):
        if tok.isdigit() and any(
            BODY_WORDS.match(t) for t in tokens[max(0, i - NEAR) : i + NEAR + 1]
        ):
            return True
    return False


# ---- the weekly review (Pro, Sonnet) ----

WEEKLY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["body"],
    "properties": {"body": {"type": "string"}},
}
WEEKLY_DUE = text("""
    SELECT r.user_id, r.week_start, r.metrics, r.body_text, r.changes,
           coalesce(p.safety_restrictions, '{}') AS restrictions
      FROM coach.weekly_review r
      JOIN identity.app_user u ON u.id = r.user_id AND u.status = 'active'
      LEFT JOIN coach.profile p ON p.user_id = r.user_id
     WHERE r.kind = 'template' AND r.model IS NULL AND r.changes->>'tier' = 'pro'
       AND r.changes->>'undone_at' IS NULL AND r.week_start >= :since
     ORDER BY r.user_id
    """)
WEEKLY_ROW = text("""
    SELECT r.kind, r.metrics, r.body_text, r.changes,
           coalesce(p.safety_restrictions, '{}') AS restrictions
      FROM coach.weekly_review r LEFT JOIN coach.profile p ON p.user_id = r.user_id
     WHERE r.user_id = :u AND r.week_start = :w
    """)
WEEKLY_WRITE = text("""
    UPDATE coach.weekly_review SET kind = 'ai', body_text = :body, model = :model
     WHERE user_id = :u AND week_start = :w AND kind = 'template'
       AND changes->>'undone_at' IS NULL
    """)


def _engine_changes(changes: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The changes as the model may see them: what and why, not the undo bookkeeping."""
    return [
        {k: v for k, v in i.items() if k != "previous"} for i in (changes or {}).get("items", [])
    ]


def weekly_payload(row: Any) -> dict[str, Any]:
    return {
        "week_start": row.week_start.isoformat(),
        "metrics": row.metrics,
        "changes": _engine_changes(row.changes),
        "restrictions": sorted(row.restrictions),
        "template_text": row.body_text,
    }


def weekly_requests(conn: Connection, now: datetime) -> list[Request]:
    since = (now - timedelta(days=8)).date()
    return [
        Request(
            batches.custom_id("weekly", r.user_id, r.week_start),
            params("review_weekly", WEEKLY_PROMPT, weekly_payload(r), WEEKLY_SCHEMA),
        )
        for r in conn.execute(WEEKLY_DUE, {"since": since})
    ]


def check_weekly(conn: Connection, user_id: uuid.UUID, row: Any, body: Any) -> str | None:
    """Why this text can't replace the template, or None when it can."""
    if not isinstance(body, str):
        return "no_body"
    body = body.strip()
    if not WEEKLY_MIN_CHARS <= len(body) <= WEEKLY_MAX_CHARS:
        return "length"
    allowed = allowed_numbers(row.metrics, _engine_changes(row.changes), row.body_text)
    if invented_numbers(body, allowed):
        return "invented_number"
    if QUIET_RESTRICTIONS & set(row.restrictions) and CALORIE_OR_WEIGHT.search(body):
        return "restricted_topic"
    if guard_failure(conn, user_id, body):
        return "output_guard"
    return None


def apply_weekly(conn: Connection, item: ItemId, result: Result, now: datetime) -> str:
    meter(conn, item, result, "review_weekly")
    row = conn.execute(WEEKLY_ROW, {"u": item.user_id, "w": item.period}).one_or_none()
    if row is None:
        return "fallback:gone"
    if row.kind == "ai":
        return "already"
    if (row.changes or {}).get("undone_at") is not None:
        return "fallback:undone"
    data = result.json()
    if data is None:
        return f"fallback:{result.status if result.status != 'succeeded' else 'unusable'}"
    if problem := check_weekly(conn, item.user_id, row, data.get("body")):
        return f"fallback:{problem}"
    written = conn.execute(
        WEEKLY_WRITE,
        {"u": item.user_id, "w": item.period, "body": data["body"].strip(),
         "model": result.model or llm.route("review_weekly").model},
    ).rowcount  # fmt: skip
    return "ai" if written == 1 else "already"


def submit_weekly(db: Any, client: BatchClient, now: datetime) -> dict[str, Any]:
    with db.transaction() as conn:
        requests = weekly_requests(conn, now)
    return batches.submit(db, client, "weekly", requests, now)


# ---- the 4-week block review (Pro, Opus) ----

PRO_ACTIVE_PLANS = text("""
    SELECT p.user_id, p.id, p.ends_on, p.snapshot, u.timezone
      FROM training.plan p
      JOIN identity.app_user u ON u.id = p.user_id AND u.status = 'active'
      JOIN billing.entitlement e ON e.user_id = p.user_id AND e.tier = 'pro'
     WHERE p.status = 'active'
     ORDER BY p.user_id
    """)
ACTIVE_PLAN = text("""
    SELECT p.id, p.ends_on, p.snapshot, u.timezone FROM training.plan p
      JOIN identity.app_user u ON u.id = p.user_id
     WHERE p.user_id = :u AND p.status = 'active'
    """)
REVIEW_DRAFT = text("""
    SELECT id FROM training.plan
     WHERE user_id = :u AND status = 'draft' AND snapshot->>'reason' = 'block_review'
       AND snapshot->>'previous_plan_id' = :p
    """)
USER_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:u AS text), 7))")
BLOCK_SCHEMA: dict[str, Any] | None = (
    None  # built lazily: the SDK's strict version of PersonalisedChoiceOut
)


def block_schema() -> dict[str, Any]:
    global BLOCK_SCHEMA
    if BLOCK_SCHEMA is None:
        import anthropic

        BLOCK_SCHEMA = dict(anthropic.transform_schema(PersonalisedChoiceOut))
    return BLOCK_SCHEMA


def _memory(conn: Connection, user_id: uuid.UUID) -> list[dict[str, str]]:
    return [{"kind": r.kind, "content": r.content} for r in conn.execute(MEMORY, {"u": user_id})]


def block_due(ends_on: date, today: date) -> bool:
    """Two local days before the end, or one if the cron missed a day."""
    return ends_on - timedelta(days=BLOCK_DAYS_BEFORE) <= today < ends_on


def block_payload(conn: Connection, row: Any, today: date) -> dict[str, Any]:
    inp = load_input(conn, row.user_id, today)
    catalogue, _ = load_catalogue(conn)
    templates, _ = load_templates(conn)
    space = option_space(inp, templates, catalogue, user_key=str(row.user_id))
    payload: dict[str, Any] = json.loads(
        first_message(inp, space, _memory(conn, row.user_id))["content"]
    )
    payload["previous_block"] = {
        "template": row.snapshot.get("template", {}).get("slug"),
        "block_no": int(row.snapshot.get("block_no", 1)),
    }
    return payload


def block_requests(conn: Connection, now: datetime) -> list[Request]:
    out = []
    for row in conn.execute(PRO_ACTIVE_PLANS).all():
        today = local_today(row.timezone, now)
        if not block_due(row.ends_on, today):
            continue
        if conn.execute(REVIEW_DRAFT, {"u": row.user_id, "p": str(row.id)}).first():
            continue
        try:
            payload = block_payload(conn, row, today)
        except Exception:  # no profile any more, say: the block rolls over deterministically
            continue
        out.append(
            Request(
                batches.custom_id("block", row.user_id, row.ends_on + timedelta(days=1)),
                params("review_block", BLOCK_PROMPT, payload, block_schema()),
            )
        )
    return out


def apply_block(conn: Connection, item: ItemId, result: Result, now: datetime) -> str:
    meter(conn, item, result, "review_block")
    conn.execute(USER_LOCK, {"u": item.user_id})
    plan = conn.execute(ACTIVE_PLAN, {"u": item.user_id}).one_or_none()
    if plan is None or plan.ends_on + timedelta(days=1) != item.period:
        return "fallback:plan_changed"
    if conn.execute(REVIEW_DRAFT, {"u": item.user_id, "p": str(plan.id)}).first():
        return "already"
    data = result.json()
    if data is None:
        return f"fallback:{result.status if result.status != 'succeeded' else 'unusable'}"
    try:
        out = PersonalisedChoiceOut.model_validate(data)
    except ValidationError:
        return "fallback:invalid"
    if guard_failure(conn, item.user_id, out.rationale):
        return "fallback:output_guard"

    today = local_today(plan.timezone, now)
    inp = load_input(conn, item.user_id, today)
    catalogue, exercise_ids = load_catalogue(conn)
    templates, template_ids = load_templates(conn)
    space = option_space(inp, templates, catalogue, user_key=str(item.user_id))
    choice = out.as_choice()
    template = next(
        (t for t in templates if t.slug == choice.template_slug and space.template(t.slug)), None
    )
    if template is None or check_choice(space, inp, choice):
        return "fallback:outside_space"
    draft = plan_from_choice(
        inp, template, catalogue, _fallbacks(catalogue), choice,
        user_key=str(item.user_id), starts_on=item.period,
    )  # fmt: skip
    targets = compute_targets(inp)
    report = validate(
        inp, plan=draft, template=template, catalogue=catalogue, targets=targets,
        option_space=space, choice=choice,
    )  # fmt: skip
    if not report.ok:
        return "fallback:validator"
    model = result.model or llm.route("review_block").model
    save_draft(
        conn,
        item.user_id,
        draft,
        template_ids[(template.slug, template.version)],
        exercise_ids,
        {
            "reason": "block_review",
            "block_no": int(plan.snapshot.get("block_no", 1)) + 1,
            "previous_plan_id": str(plan.id),
            "targets": _targets_snapshot(targets),  # refreshed when the block starts
            "report": report,
            "personalisation": {
                "prompt_version": "review_block_v1",
                "model": model,
                "personalised": True,
                "batch_custom_id": str(item),
                "option_space": space.as_json(),
                "choice": out.model_dump(),
                "notes_for_coach": out.notes_for_coach,
            },
        },
        kind="personalised",
        generated_by=f"engine+{model}",
        rationale=out.rationale,
    )
    return "ai"


def submit_blocks(db: Any, client: BatchClient, now: datetime) -> dict[str, Any]:
    with db.transaction() as conn:
        requests = block_requests(conn, now)
    return batches.submit(db, client, "block", requests, now)


# ---- the check-in text (Pro, Haiku) ----

CHECKIN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "body"],
    "properties": {"title": {"type": "string"}, "body": {"type": "string"}},
}
CHECKIN_USERS = text("""
    SELECT u.id, u.timezone, np.quiet_start, np.quiet_end,
           coalesce(np.coach_checkin_time, CAST('08:30' AS time)) AS checkin_time,
           p.session_minutes
      FROM identity.app_user u
      JOIN billing.entitlement e ON e.user_id = u.id AND e.tier = 'pro'
      LEFT JOIN ops.notification_preference np ON np.user_id = u.id
      LEFT JOIN coach.profile p ON p.user_id = u.id
     WHERE u.status = 'active'
     ORDER BY u.id
    """)
SAFETY_PAUSED = text("""
    SELECT EXISTS (SELECT 1 FROM coach.safety_event WHERE user_id = :u AND (
        (category IN ('self_harm', 'disordered_eating') AND created_at > :since)
        OR (category = 'suspected_minor' AND resolved_at IS NULL)))
    """)
OTHER_CHECKIN = text("""
    SELECT 1 FROM ops.notification
     WHERE user_id = :u AND category = 'coach_checkin' AND local_date = :d
       AND template_key <> 'coach_checkin' AND status IN ('scheduled', 'sent')
    """)
SESSION_ON = text("""
    SELECT s.title FROM training.plan_session s
      JOIN training.plan p ON p.user_id = s.user_id AND p.id = s.plan_id AND p.status = 'active'
     WHERE s.user_id = :u AND s.scheduled_on = :d ORDER BY s.day_no LIMIT 1
    """)
ADHERENCE = text("""
    SELECT
      (SELECT count(*) FROM training.plan_session s
         JOIN training.plan p ON p.user_id = s.user_id AND p.id = s.plan_id AND p.status = 'active'
        WHERE s.user_id = :u AND s.scheduled_on BETWEEN :start AND :end) AS planned,
      (SELECT count(*) FROM training.workout
        WHERE user_id = :u AND ended_at IS NOT NULL AND local_date BETWEEN :start AND :end) AS done,
      (SELECT count(*) FROM nutrition.daily_summary
        WHERE user_id = :u AND meal_count >= 2 AND local_date BETWEEN :start AND :end) AS logged
    """)
CHECKIN_FACTS = text("""
    SELECT content FROM coach.memory_fact
     WHERE user_id = :u AND superseded_at IS NULL AND kind IN ('preference', 'schedule', 'goal')
     ORDER BY created_at DESC LIMIT 3
    """)
INSERT_CHECKIN = text("""
    INSERT INTO ops.notification (user_id, id, category, template_key, is_ai, scheduled_for,
                                  local_date, title, body)
    VALUES (:u, :id, 'coach_checkin', 'coach_checkin', false, :at, :d, :title, :body)
    ON CONFLICT (user_id, local_date) WHERE template_key = 'coach_checkin' DO NOTHING
    """)
CHECKIN_ROW = text("""
    SELECT is_ai, status, scheduled_for FROM ops.notification
     WHERE user_id = :u AND local_date = :d AND template_key = 'coach_checkin'
    """)
CHECKIN_WRITE = text("""
    UPDATE ops.notification SET is_ai = true, title = :title, body = :body
     WHERE user_id = :u AND local_date = :d AND template_key = 'coach_checkin'
       AND status = 'scheduled' AND NOT is_ai AND scheduled_for > :cutoff
    """)


@cache
def _templates() -> dict[str, Any]:
    with TEMPLATES.open(encoding="utf-8") as f:
        loaded: dict[str, Any] = yaml.safe_load(f)
    templates: dict[str, Any] = loaded["templates"]
    return templates


def checkin_template(session_title: str | None) -> tuple[str, str]:
    t = _templates()["coach_checkin"]
    if session_title:
        v = t["with"]["session_title"]
        title = v["title"].format(session_title=session_title)
        if len(title) <= TITLE_MAX:
            return title, v["body"]
    return t["default"]["title"], t["default"]["body"]


def send_time(day: date, at: time, quiet_start: time | None, quiet_end: time | None,
              tz: ZoneInfo) -> datetime:  # fmt: skip
    """`at` on `day`, moved to the end of quiet hours when it falls inside them (prd/10 §4.1)."""
    qs, qe = quiet_start or time(21, 0), quiet_end or time(8, 0)
    inside = (qs <= at or at < qe) if qs > qe else (qs <= at < qe)
    return datetime.combine(day, qe if inside else at, tz)


def checkin_requests(conn: Connection, now: datetime) -> list[Request]:
    """Schedule tomorrow's template check-in for each eligible Pro user; ask for its text."""
    out = []
    for u in conn.execute(CHECKIN_USERS).all():
        tz = ZoneInfo(u.timezone)
        local = now.astimezone(tz)
        if local.time() < CHECKIN_FROM:
            continue
        day = local.date() + timedelta(days=1)
        if not identity_q.consents(conn, u.id).get("push_coach", False):
            continue
        at = send_time(day, u.checkin_time, u.quiet_start, u.quiet_end, tz)
        if conn.execute(SAFETY_PAUSED, {"u": u.id, "since": at - NOTIFY_PAUSE}).scalar_one():
            continue
        if conn.execute(OTHER_CHECKIN, {"u": u.id, "d": day}).first():
            continue  # the chat already scheduled today's one AI check-in (prd/10 N3)
        session = conn.execute(SESSION_ON, {"u": u.id, "d": day}).scalar_one_or_none()
        title, body = checkin_template(session)
        conn.execute(INSERT_CHECKIN, {"u": u.id, "id": new_id(), "at": at, "d": day,
                                      "title": title, "body": body})  # fmt: skip
        row = conn.execute(CHECKIN_ROW, {"u": u.id, "d": day}).one()
        if row.is_ai or row.status != "scheduled":
            continue
        a = conn.execute(
            ADHERENCE, {"u": u.id, "start": local.date() - timedelta(days=6), "end": local.date()}
        ).one()
        payload = {
            "session": {"title": session, "minutes": u.session_minutes} if session else None,
            "adherence": {"sessions_done": a.done, "sessions_planned": a.planned,
                          "days_food_logged": a.logged, "of_days": 7},  # fmt: skip
            "memory": [r.content for r in conn.execute(CHECKIN_FACTS, {"u": u.id})],
        }
        out.append(
            Request(
                batches.custom_id("checkin", u.id, day),
                params("checkin", CHECKIN_PROMPT, payload, CHECKIN_SCHEMA),
            )
        )
    return out


def check_checkin(conn: Connection, user_id: uuid.UUID, title: Any, body: Any) -> str | None:
    if not isinstance(title, str) or not isinstance(body, str):
        return "missing"
    title, body = title.strip(), body.strip()
    if not title or not body or len(title) > TITLE_MAX or len(body) > BODY_MAX:
        return "length"
    if body_number(f"{title} {body}"):
        return "body_number"
    if guard_failure(conn, user_id, f"{title}. {body}"):
        return "output_guard"
    return None


def apply_checkin(conn: Connection, item: ItemId, result: Result, now: datetime) -> str:
    meter(conn, item, result, "checkin")
    row = conn.execute(CHECKIN_ROW, {"u": item.user_id, "d": item.period}).one_or_none()
    if row is None:
        return "fallback:gone"
    if row.is_ai:
        return "already"
    data = result.json()
    if data is None:
        return f"fallback:{result.status if result.status != 'succeeded' else 'unusable'}"
    if problem := check_checkin(conn, item.user_id, data.get("title"), data.get("body")):
        return f"fallback:{problem}"
    written = conn.execute(
        CHECKIN_WRITE,
        {"u": item.user_id, "d": item.period, "title": data["title"].strip(),
         "body": data["body"].strip(), "cutoff": now + LATE_MARGIN},
    ).rowcount  # fmt: skip
    return "ai" if written == 1 else "fallback:late"


def submit_checkins(db: Any, client: BatchClient, now: datetime) -> dict[str, Any]:
    with db.transaction() as conn:
        requests = checkin_requests(conn, now)  # the template rows commit first
    return batches.submit(db, client, "checkin", requests, now)


# ---- the collect job ----

APPLIERS: dict[str, batches.Apply] = {
    "weekly": apply_weekly,
    "block": apply_block,
    "checkin": apply_checkin,
}


def enabled() -> bool:
    """Batches need a key; without one every Pro user keeps the template (decision 2)."""
    return bool(settings.anthropic_api_key)


JOB_RESULT = text("UPDATE ops.job SET result = CAST(:result AS jsonb) WHERE id = :id")


def handle(ctx: Any, job: ClaimedJob) -> None:
    """`ops.job` handler for `coach.collect_batch`: the counts go on the job's result."""
    client = ctx.clients.get("batch") or batches.ClaudeBatchClient()
    counts = batches.collect(ctx.db, client, job.payload, APPLIERS, datetime.now(UTC))
    with ctx.db.transaction() as conn:
        conn.execute(JOB_RESULT, {"id": job.id, "result": json.dumps(counts)})
