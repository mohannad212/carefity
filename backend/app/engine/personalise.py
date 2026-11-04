"""
app/engine/personalise.py
=========================

WHY THIS FILE EXISTS
--------------------
Pro's personalised plan (prd/06 §6, E5): Claude Opus 5.5 chooses among options the engine
built, explains the choice in the user's words, and the validator checks every pick. The model
adds judgement (what the person likes, how they've been training) without ever setting a number
outside the coach's templates and the safety rules (E1, E9).

HOW IT WORKS
------------
1. **The job** (`plan_personalise`, queued by `POST /v1/plans/generate` for Pro): the draft's id
   is reserved in the payload. Reading the inputs is one short transaction; the model calls run
   outside any transaction (no lock across a network call, prd/01 §15.3); saving is another.
   A job retried after a crash finds its plan already saved and stops (idempotent).
2. **The prompt** (`prompts/personalise_system_v1.md`, cached): the option space
   (`core/options.py`), the weekdays rule, a profile snapshot without body numbers, the active
   memory facts, and the last 4 weeks of training per exercise.
3. **The call:** `messages.parse` with the `PersonalisedChoiceOut` schema, `effort: high`,
   `fallbacks: "default"` (a safety decline re-runs on Anthropic's recommended fallback model
   inside the same call), no SDK retries, a 120 s timeout. Each call is metered in
   `ops.ai_usage_event` (`feature = 'plan_personalise'`).
4. **Checking:** V16 (inside the space) and then the full validator on the plan the choice
   builds, with the targets. On any problem, **one** retry: the previous answer, then a user
   turn and a mid-conversation system message listing the violations. A second failure, a
   timeout, an API error, a refusal or malformed output falls back to the deterministic
   starter plan (§5) with a validator note, and the failure is recorded in the snapshot for
   the evaluation monitoring.
5. **Saved as** `kind = 'personalised'`, `generated_by = 'engine+claude-opus-5-5'`, with the
   option space, the choice, the rationale, the notes for the coach and the validator report
   in `snapshot` (E10). The fallback is saved as `starter`.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Connection, text

from app.config import settings
from app.core.uuid7 import new_id
from app.db.queries.jobs import ClaimedJob
from app.engine.content import Exercise, Template
from app.engine.core.options import (
    OptionSpace,
    PlanChoice,
    SlotPick,
    allowed_weekdays,
    check_choice,
    option_space,
    plan_from_choice,
)
from app.engine.core.plan_builder import PlanDraft, build_starter_plan
from app.engine.core.targets import Targets, compute_targets
from app.engine.core.types import EngineInput
from app.engine.core.validator import Report, validate
from app.engine.service import (
    USER,
    _fallbacks,
    _targets_snapshot,
    load_catalogue,
    load_input,
    load_templates,
    local_today,
    save_draft,
)

FEATURE = "plan_personalise"
JOB_KIND = "plan_personalise"
PROMPT_VERSION = "personalise_system_v1"
SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md").read_text()
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_ATTEMPTS = 2

Outcome = Literal["ok", "timeout", "error", "refusal"]


# ---- the model's output (prd/06 §6.3) ----


class SlotChoiceOut(BaseModel):
    day_index: int
    slot_index: int
    exercise_slug: str
    sets: int
    rep_min: int
    rep_max: int


class PersonalisedChoiceOut(BaseModel):
    template_slug: str
    weekdays: list[int]
    slots: list[SlotChoiceOut]
    rationale: str = Field(max_length=1200)
    notes_for_coach: list[str] = Field(default_factory=list, max_length=5)

    def as_choice(self) -> PlanChoice:
        return PlanChoice(
            template_slug=self.template_slug,
            weekdays=tuple(self.weekdays),
            slots=tuple(
                SlotPick(s.day_index, s.slot_index, s.exercise_slug, s.sets, s.rep_min, s.rep_max)
                for s in self.slots
            ),
        )


@dataclass
class ModelCall:
    outcome: Outcome
    choice: PersonalisedChoiceOut | None
    model: str
    raw_text: str | None = None  # the answer as given, for the retry turn
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    latency_ms: int = 0
    served_by: str | None = None  # the model that produced the message (after any fallback)

    @property
    def cost_micro_usd(self) -> int:
        return round(
            self.input_tokens * settings.plan_llm_price_input
            + self.output_tokens * settings.plan_llm_price_output
            + self.cache_read_tokens * settings.plan_llm_price_cache_read
            + self.cache_write_tokens * settings.plan_llm_price_cache_write
        )


class PlanModel(Protocol):
    model: str

    def choose(self, messages: list[dict[str, Any]]) -> ModelCall: ...


class ClaudePlanModel:
    """Claude Opus 5.5 through the official SDK (prd/05 §2)."""

    def __init__(self, client: Any = None, model: str | None = None) -> None:
        if client is None:
            import anthropic

            client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
        self.client = client
        self.model = model or settings.plan_llm_model

    def choose(self, messages: list[dict[str, Any]]) -> ModelCall:
        import anthropic

        started = time.perf_counter()
        try:
            response = self.client.with_options(
                timeout=settings.plan_llm_timeout_s, max_retries=0
            ).beta.messages.parse(
                model=self.model,
                max_tokens=16000,
                output_config={"effort": settings.plan_llm_effort},
                output_format=PersonalisedChoiceOut,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                system=[
                    {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
                ],
                messages=messages,
            )
        except anthropic.APITimeoutError:
            return ModelCall("timeout", None, self.model, latency_ms=_ms(started))
        except (anthropic.APIStatusError, anthropic.APIConnectionError):
            return ModelCall("error", None, self.model, latency_ms=_ms(started))
        except (ValidationError, ValueError):  # the answer didn't match the schema
            return ModelCall("error", None, self.model, latency_ms=_ms(started))
        usage = response.usage
        call = ModelCall(
            "ok",
            None,
            self.model,
            input_tokens=usage.input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
            cache_write_tokens=usage.cache_creation_input_tokens or 0,
            latency_ms=_ms(started),
            served_by=getattr(response, "model", None),
        )
        if response.stop_reason == "refusal":
            call.outcome = "refusal"
            return call
        call.raw_text = next((b.text for b in response.content if b.type == "text"), None)
        call.choice = response.parsed_output
        if call.choice is None:
            call.outcome = "error"
        return call


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


# ---- the prompt ----

MEMORY = text("""
    SELECT kind, content FROM coach.memory_fact
     WHERE user_id = :u AND superseded_at IS NULL ORDER BY created_at LIMIT 30
    """)


def profile_snapshot(inp: EngineInput) -> dict[str, Any]:
    """What the model may know about the person: no weight, height or age (prd/05 §4.3)."""
    return {
        "goal": inp.goal,
        "experience": inp.experience,
        "training_days_per_week": inp.training_days_per_week,
        "session_minutes": inp.session_minutes,
        "location": inp.location,
        "equipment": sorted(inp.equipment),
        "injuries": [{"region": i.region, "severity": i.severity} for i in inp.injuries],
    }


def training_summary(inp: EngineInput) -> list[dict[str, Any]]:
    """The last 4 weeks per exercise: sessions, and the latest session's sets."""
    out = []
    for slug, sessions in sorted(inp.history.sessions.items()):
        if not sessions:
            continue
        latest = sessions[0]
        out.append(
            {
                "exercise": slug,
                "sessions": len(sessions),
                "latest": [{"reps": s.reps, "load_kg": s.load_kg, "rir": s.rir} for s in latest],
            }
        )
    return out


def first_message(
    inp: EngineInput, space: OptionSpace, memory: list[dict[str, str]]
) -> dict[str, Any]:
    rules = {t.slug: allowed_weekdays(space, inp, t) for t in space.templates}
    payload = {
        "option_space": space.as_json(),
        "weekdays_rule": rules,
        "profile": profile_snapshot(inp),
        "preferences": memory,
        "recent_training": training_summary(inp),
    }
    return {"role": "user", "content": json.dumps(payload, sort_keys=True)}


def retry_messages(previous: ModelCall, problems: list[str]) -> list[dict[str, Any]]:
    """The second attempt: the earlier answer, then the problems as a system message (§6.4)."""
    answer = previous.raw_text or (
        previous.choice.model_dump_json() if previous.choice else "(no valid answer)"
    )
    listed = "\n".join(f"- {p}" for p in problems)
    return [
        {"role": "assistant", "content": answer},
        {"role": "user", "content": "Please correct the choice."},
        {
            "role": "system",
            "content": f"The earlier choice broke these rules. Fix every one:\n{listed}",
        },
    ]


# ---- choosing, checking, falling back ----


@dataclass
class PersonaliseResult:
    plan: PlanDraft
    template: Template
    report: Report
    personalised: bool
    choice: PersonalisedChoiceOut | None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    calls: list[ModelCall] = field(default_factory=list)


def personalise_plan(
    inp: EngineInput,
    templates: list[Template],
    catalogue: dict[str, Exercise],
    model: PlanModel,
    *,
    user_key: str,
    memory: list[dict[str, str]],
    targets: Targets,
) -> tuple[PersonaliseResult, OptionSpace]:
    """Up to 2 model attempts, each checked (V16 + the validator); else the starter plan."""
    fallbacks = _fallbacks(catalogue)
    space = option_space(inp, templates, catalogue, user_key=user_key)
    by_slug = {t.slug: t for t in templates if space.template(t.slug)}
    messages = [first_message(inp, space, memory)]
    calls: list[ModelCall] = []
    attempts: list[dict[str, Any]] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        call = model.choose(messages)
        calls.append(call)
        if call.outcome != "ok" or call.choice is None:
            attempts.append({"attempt": attempt, "outcome": call.outcome})
            break  # an error or a refusal won't improve on a second try
        choice = call.choice.as_choice()
        template = by_slug.get(choice.template_slug)
        # V16 first: a plan can't even be built from an exercise or slot that isn't offered.
        problems = check_choice(space, inp, choice)
        if template is not None and not problems:
            plan = plan_from_choice(inp, template, catalogue, fallbacks, choice, user_key=user_key)
            report = validate(
                inp,
                plan=plan,
                template=template,
                catalogue=catalogue,
                targets=targets,
                option_space=space,
                choice=choice,
            )
            if report.ok:
                attempts.append({"attempt": attempt, "outcome": "ok"})
                return (
                    PersonaliseResult(plan, template, report, True, call.choice, attempts, calls),
                    space,
                )
            problems = [v.message for v in report.violations if v.severity == "hard"]
        attempts.append({"attempt": attempt, "outcome": "violations", "violations": problems})
        messages = [*messages, *retry_messages(call, problems)]

    plan = build_starter_plan(inp, templates, catalogue, fallbacks, user_key=user_key)
    template = next(t for t in templates if t.slug == plan.template_slug)
    report = validate(inp, plan=plan, template=template, catalogue=catalogue, targets=targets)
    return PersonaliseResult(plan, template, report, False, None, attempts, calls), space


# ---- the job ----

PLAN_EXISTS = text("SELECT 1 FROM training.plan WHERE user_id = :u AND id = :id")
USAGE_EVENT = text("""
    INSERT INTO ops.ai_usage_event (created_at, id, user_id, tier, feature, model, input_tokens,
        cached_input_tokens, cache_write_tokens, output_tokens, cost_micro_usd, latency_ms, outcome)
    VALUES (now(), :id, :u, :tier, :feature, :model, :input, :cached, :written, :output,
            :cost, :latency, :outcome)
    """)
JOB_RESULT = text("UPDATE ops.job SET result = CAST(:result AS jsonb) WHERE id = :id")
QUEUE = text("""
    INSERT INTO ops.job (id, kind, payload, user_id, status, max_attempts)
    VALUES (:id, :kind, CAST(:payload AS jsonb), :u, 'queued', 3)
    """)


def enabled() -> bool:
    return settings.feature_plan_personalisation and bool(settings.anthropic_api_key)


def queue(conn: Connection, user_id: uuid.UUID, reason: str) -> tuple[uuid.UUID, uuid.UUID]:
    """Reserve the plan id and queue the job (POST /plans/generate, Pro)."""
    job_id, plan_id = new_id(), new_id()
    conn.execute(
        QUEUE,
        {
            "id": job_id,
            "kind": JOB_KIND,
            "u": user_id,
            "payload": json.dumps({"plan_id": str(plan_id), "reason": reason}),
        },
    )
    return job_id, plan_id


def run_job(
    db: Any, job: ClaimedJob, model: PlanModel, now: datetime | None = None
) -> dict[str, Any]:
    """The worker's handler body: build, check and save the personalised plan."""
    now = now or datetime.now(ZoneInfo("UTC"))
    user_id = job.user_id
    assert user_id is not None
    plan_id = uuid.UUID(job.payload["plan_id"])
    reason = job.payload.get("reason", "user_request")
    result = {"plan_id": str(plan_id)}

    with db.transaction() as conn:
        if conn.execute(PLAN_EXISTS, {"u": user_id, "id": plan_id}).first():
            return result  # a retried job: the plan is already there
        tz = conn.execute(USER, {"u": user_id}).one().timezone
        inp = load_input(conn, user_id, local_today(tz, now))
        catalogue, exercise_ids = load_catalogue(conn)
        templates, template_ids = load_templates(conn)
        memory = [
            {"kind": r.kind, "content": r.content} for r in conn.execute(MEMORY, {"u": user_id})
        ]

    targets = compute_targets(inp)
    outcome, space = personalise_plan(
        inp,
        templates,
        catalogue,
        model,
        user_key=str(user_id),
        memory=memory,
        targets=targets,
    )

    with db.transaction() as conn:
        for call in outcome.calls:
            conn.execute(
                USAGE_EVENT,
                {
                    "id": new_id(),
                    "u": user_id,
                    "tier": "pro",
                    "feature": FEATURE,
                    "model": call.served_by or call.model,
                    "input": call.input_tokens,
                    "cached": call.cache_read_tokens,
                    "written": call.cache_write_tokens,
                    "output": call.output_tokens,
                    "cost": call.cost_micro_usd,
                    "latency": call.latency_ms,
                    "outcome": call.outcome,
                },
            )
        if conn.execute(PLAN_EXISTS, {"u": user_id, "id": plan_id}).first():
            return result
        choice = outcome.choice
        save_draft(
            conn,
            user_id,
            outcome.plan,
            template_ids[(outcome.template.slug, outcome.template.version)],
            exercise_ids,
            {
                "reason": reason,
                "targets": _targets_snapshot(targets),
                "report": outcome.report,
                "personalisation": {
                    "prompt_version": PROMPT_VERSION,
                    "model": model.model,
                    "personalised": outcome.personalised,
                    "attempts": outcome.attempts,
                    "option_space": space.as_json(),
                    "choice": choice.model_dump() if choice else None,
                    "notes_for_coach": choice.notes_for_coach if choice else [],
                },
            },
            plan_id=plan_id,
            kind="personalised" if outcome.personalised else "starter",
            generated_by=f"engine+{model.model}" if outcome.personalised else "engine",
            rationale=choice.rationale if choice else None,
        )
        conn.execute(JOB_RESULT, {"id": job.id, "result": json.dumps(result)})
    return result


def handle(ctx: Any, job: ClaimedJob) -> None:
    """`ops.job` handler for `plan_personalise`."""
    model = ctx.clients.get("plan_model") or ClaudePlanModel()
    run_job(ctx.db, job, model)
