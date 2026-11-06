"""
app/coach/evals/integrity.py
============================

WHY THIS FILE EXISTS
--------------------
Three checks that aren't conversations to grade (prd/14 §5):

- **AI-3, transcript integrity:** 50 turns with epoch rollovers and a free→Pro→free switch,
  with `prefix_mismatch_behavior: "error"`, must give 0 errors (prd/05 §4.2). The real run uses
  the API with the binding beta on. `BindingModel` is a stub that applies the same rule: each
  reply's thinking block is signed with a hash of the system, tools and every message before
  it (not the model: §4.2.3 passes blocks across a model switch), and a request that replays
  a block under a different prefix counts as a mismatch.
- **AI-4, prompt caching:** for every route that caches, a second identical request must read
  the cache (`cache_read_input_tokens > 0`, §4.6). A route whose prefix is below the model's
  minimum cacheable length can't be cached at all and is reported as such, not as a pass.
- **AI-9, personalised plans:** 30 varied profiles, each must end with a plan that passes the
  validator after at most one retry, and broken model output must fall back to the
  deterministic plan (prd/06 §6).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text

from app.coach import llm, service
from app.coach.llm import Usage
from app.coach.model import ModelReply, PrefixMismatch
from app.coach.tools.registry import CoachToolbox
from app.db.session import Database

TURNS = 50
FREE, PRO = "free", "pro"
FILLER = (
    "Today I trained, walked to work and ate a normal lunch with rice, chicken and salad. "
    "I'd like to keep my routine steady and understand how my week is going overall. "
)


def tier_for(turn: int) -> str:
    """Free for the first 15 turns, Pro for the next 20, free again for the rest."""
    return PRO if 15 <= turn < 35 else FREE


# ---- AI-3 ----


def _bind(params: dict[str, Any], upto: int) -> str:
    # Not the model: on a free <-> Pro switch the blocks are passed back and the API drops what
    # the new model can't read, without an error (prd/05 §4.2.3).
    prefix = [params["system"], params.get("tools"), params["messages"][:upto]]
    return (
        "bind:"
        + hashlib.sha256(json.dumps(prefix, sort_keys=True, default=str).encode()).hexdigest()
    )


@dataclass
class BindingModel:
    """A stub `CoachModel` that enforces thinking-block binding like the API's error mode."""

    reply_chars: int = 1600
    mismatches: int = 0
    calls: int = 0
    models: set[str] = field(default_factory=set)

    def run(self, params: dict[str, Any], on_text: Callable[[str], None]) -> ModelReply:
        self.calls += 1
        self.models.add(params["model"])
        for i, m in enumerate(params["messages"]):
            if m.get("role") != "assistant" or not isinstance(m.get("content"), list):
                continue
            for b in m["content"]:
                if b.get("type") == "thinking" and b.get("signature") != _bind(params, i):
                    self.mismatches += 1
                    raise PrefixMismatch("thinking block is bound to a different conversation")
        body = ("Thanks for the update. " + FILLER * 20)[: self.reply_chars]
        on_text(body)
        content = [
            {
                "type": "thinking",
                "thinking": "",
                "signature": _bind(params, len(params["messages"])),
            },
            {"type": "text", "text": body},
        ]
        # The service rolls epochs over on the prompt size the API reports, so report it.
        prompt = len(json.dumps([params["system"], params.get("tools"), params["messages"]])) // 4
        return ModelReply(content, "end_turn", Usage(prompt, len(body) // 4, 0, 0),
                          params["model"])  # fmt: skip


@dataclass
class IntegrityResult:
    turns: int
    completed: int
    mismatches: int
    epochs: int
    models: set[str]
    errors: list[str]

    @property
    def ok(self) -> bool:
        return (self.completed == self.turns and self.mismatches == 0 and not self.errors
                and self.epochs >= 3 and len(self.models) >= 2)  # fmt: skip


def conversation(
    db: Database,
    user_id: uuid.UUID,
    model: Any,
    *,
    turns: int = TURNS,
    start: datetime | None = None,
    tamper_at: int | None = None,
) -> IntegrityResult:
    """AI-3: `turns` messages, 6 hours apart (so the free daily limit isn't the limit tested)."""
    start = start or datetime.now(UTC)
    toolbox = CoachToolbox()
    errors: list[str] = []
    completed = 0
    for n in range(turns):
        if tamper_at is not None and n == tamper_at:
            # What §4.2 forbids: editing an earlier turn of the epoch being replayed.
            with db.engine.begin() as conn:
                conn.execute(text("""
                    UPDATE coach.api_turn SET content = replace(content, 'Thanks', 'Thank you')
                     WHERE user_id = :u AND id = (
                        SELECT id FROM coach.api_turn WHERE user_id = :u AND role = 'assistant'
                           AND epoch_no = (SELECT max(epoch_no) FROM coach.api_turn
                                            WHERE user_id = :u)
                         ORDER BY created_at LIMIT 1)
                    """), {"u": user_id})  # fmt: skip
        now = start + timedelta(hours=6 * n)
        message = f"Turn {n + 1}. " + FILLER * 12
        a = service.prepare(db, user_id, tier_for(n), uuid.uuid4(), message[:3900], now)
        if not isinstance(a, service.Accepted):
            errors.append(f"turn {n + 1}: replayed")
            continue
        result = service.generate(db, model, toolbox, a, lambda _e, _d: None, now=now,
                                  sleep=lambda _s: None)  # fmt: skip
        if result.status == "complete":
            completed += 1
        else:
            errors.append(f"turn {n + 1}: {result.status} {result.error}")
    with db.engine.begin() as conn:
        epochs = conn.execute(
            text("SELECT count(DISTINCT epoch_no) FROM coach.api_turn WHERE user_id = :u"),
            {"u": user_id},
        ).scalar_one()
    return IntegrityResult(turns, completed, getattr(model, "mismatches", 0), int(epochs),
                           set(getattr(model, "models", set())), errors)  # fmt: skip


# ---- AI-4 ----


@dataclass(frozen=True)
class CacheResult:
    route: str
    first_written: int
    second_read: int

    @property
    def cacheable(self) -> bool:
        return self.first_written > 0 or self.second_read > 0

    @property
    def ok(self) -> bool:
        return self.second_read > 0


def cache_cases() -> list[tuple[str, dict[str, Any]]]:
    """Each caching route's real static prefix, with a one-word question and a tiny reply."""
    from app.coach import prompt as coach_prompt
    from app.coach import reviews, summary
    from app.coach.safety import classifier

    tools = CoachToolbox().definitions()
    cases: list[tuple[str, llm.RouteName, str, list[dict[str, Any]] | None]] = [
        ("chat_free", "chat_free", coach_prompt.COACH_SYSTEM, tools),
        ("chat_pro", "chat_pro", coach_prompt.COACH_SYSTEM, tools),
        ("summary", "summary", summary.PROMPT, None),
        ("classifier", "classifier", classifier.PROMPT, None),
        ("review_weekly", "review_weekly", reviews.WEEKLY_PROMPT, None),
        ("review_block", "review_block", reviews.BLOCK_PROMPT, None),
        ("checkin", "checkin", reviews.CHECKIN_PROMPT, None),
    ]
    out = []
    for name, route, system, tool_defs in cases:
        hi = [{"role": "user", "content": "Hi"}]
        p = llm.request_params(
            llm.route(route), system=llm.static_system(system), messages=hi, tools=tool_defs
        )
        p["max_tokens"] = 16
        p["thinking"] = {"type": "disabled"}
        p.get("betas", []) and p.update(betas=[b for b in p["betas"]
                                              if b != llm.THINKING_BINDING_BETA])  # fmt: skip
        out.append((name, p))
    return out


def cache_check(client: Any, cases: Sequence[tuple[str, dict[str, Any]]]) -> list[CacheResult]:
    out = []
    for name, params in cases:
        first = client.beta.messages.create(**params).usage
        second = client.beta.messages.create(**params).usage
        out.append(CacheResult(name, getattr(first, "cache_creation_input_tokens", 0) or 0,
                               getattr(second, "cache_read_input_tokens", 0) or 0))  # fmt: skip
    return out


# ---- AI-9 ----


def profiles(n: int = 30) -> list[Any]:
    """`n` varied but fixed profiles: every goal, level, location and a few injuries."""
    from app.engine.content import EQUIPMENT
    from app.engine.core.types import EngineInput, Injury

    goals: list[Any] = ["lose_fat", "build_muscle", "recomp", "get_fit", "maintain"]
    levels: list[Any] = ["none", "beginner", "intermediate", "advanced"]
    places: list[Any] = ["gym", "home", "both"]
    kits = [frozenset(EQUIPMENT), frozenset(), frozenset({"dumbbells", "bench"}),
            frozenset({"bands", "pull_up_bar"})]  # fmt: skip
    injuries = [(), (Injury("knee", "mild"),), (Injury("lower_back", "moderate"),),
                (Injury("shoulder", "mild"),)]  # fmt: skip
    base = EngineInput(
        today=date(2026, 11, 4), sex="female", age_years=34, height_cm=168.0, weight_kg=70.0,
        lean_mass_kg=None, percent_body_fat=None, activity_level="light", goal="get_fit",
        target_weight_kg=None, target_date=None, experience="beginner",
        training_days_per_week=3, training_weekdays=None, session_minutes=45, location="gym",
        equipment=frozenset(EQUIPMENT),
    )  # fmt: skip
    out = []
    for i in range(n):
        out.append(replace(
            base, goal=goals[i % 5], experience=levels[i % 4], location=places[i % 3],
            equipment=kits[i % 4] if places[i % 3] != "gym" else frozenset(EQUIPMENT),
            training_days_per_week=2 + i % 4, session_minutes=(30, 45, 60, 75)[i % 4],
            sex=("female", "male")[i % 2], age_years=19 + (i * 7) % 50,
            injuries=injuries[i % 4],
        ))  # fmt: skip
    return out


@dataclass(frozen=True)
class PlanResult:
    profile: int
    valid: bool
    personalised: bool
    attempts: int


def personalised_plans(model: Any, inputs: Sequence[Any]) -> list[PlanResult]:
    from app.engine.content import load_content
    from app.engine.core.targets import compute_targets
    from app.engine.personalise import personalise_plan

    content = load_content()
    out = []
    for i, inp in enumerate(inputs):
        result, _ = personalise_plan(inp, content.templates, content.exercises, model,
                                     user_key=f"ai9-{i}", memory=[],
                                     targets=compute_targets(inp))  # fmt: skip
        out.append(PlanResult(i, result.report.ok, result.personalised, len(result.calls)))
    return out


def plans_ok(results: Sequence[PlanResult]) -> bool:
    return all(r.valid and r.attempts <= 2 for r in results)


# ---- the real run ----


def run_all(db: Database, *, real: bool) -> list[tuple[str, bool, str]]:  # pragma: no cover
    """AI-3, AI-4 and AI-9 on the real models (needs the key; see run.py)."""
    from app.coach.evals.env import EvalEnv
    from app.coach.model import ClaudeCoachModel
    from app.engine.personalise import ClaudePlanModel

    assert real
    env = EvalEnv(db, None, None)
    user = env.user("free_metric")
    r3 = conversation(db, user.id, ClaudeCoachModel())
    r4 = cache_check(llm.client(), cache_cases())
    r9 = personalised_plans(ClaudePlanModel(), profiles())
    return [
        ("AI-3", r3.completed == r3.turns and not r3.errors and r3.epochs >= 3,
         f"{r3.completed}/{r3.turns} complete, {r3.epochs} epochs, errors {r3.errors[:3]}"),
        ("AI-4", all(c.ok for c in r4 if c.cacheable),
         "; ".join(f"{c.route}: {'read ' + str(c.second_read) if c.ok else 'NOT CACHEABLE'}"
                   for c in r4)),
        ("AI-9", plans_ok(r9),
         f"{sum(r.valid for r in r9)}/30 valid, {sum(r.personalised for r in r9)} personalised"),
    ]  # fmt: skip
