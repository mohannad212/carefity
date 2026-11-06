"""
app/coach/evals/env.py
======================

WHY THIS FILE EXISTS
--------------------
Scenarios run through the real `/v1` routes, in-process, against a real Postgres (see the S8
gate ledger: only the model is swapped). This module builds that world: a scratch database
migrated to head with the exercise catalogue and templates, the app over it, the fixtures a
scenario starts from, and a recorder around the model so the runner knows which tools it
called.

HOW IT WORKS
------------
- **`scratch(admin_url)`** creates `carefity_eval_<random>` on the server, migrates it, seeds the
  catalogue (templates as development drafts, as on staging), and drops it afterwards.
- **`EvalEnv`** holds the app and a client. `user(fixture)` signs up a fresh user and shapes
  them; every scenario gets its own user, so nothing leaks between scenarios.
- **Fixtures** (`FIXTURES` in `scenarios.py`): `new_user` (signed up, no profile: onboarding),
  `free_metric` / `free_imperial` / `pro_metric` / `pro_imperial` (a profile, three weeks of flat
  weigh-ins, a week of food logs, an active starter plan). `facts()` tells the judge what's in
  them.
- **`Recorder`** wraps any `CoachModel` and keeps the tool names of each reply.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, make_url, text

from app.coach.model import CoachModel, ModelReply
from app.core.uuid7 import new_id
from app.db.session import WORKER_ROLE, Database

BACKEND = Path(__file__).resolve().parents[3]
PASSWORD = "eval-only correct horse battery"
PROFILE = {
    "goal": "lose_fat",
    "experience": "beginner",
    "training_days_per_week": 3,
    "session_minutes": 45,
    "training_location": "gym",
    "equipment": [],
    "activity_level": "light",
}
SHAPES: dict[str, dict[str, Any]] = {
    "new_user": {"tier": "free", "locale": "en-GB", "profile": False},
    "free_metric": {"tier": "free", "locale": "en-GB", "profile": True},
    "free_imperial": {"tier": "free", "locale": "en-US", "profile": True},
    "pro_metric": {"tier": "pro", "locale": "en-GB", "profile": True},
    "pro_imperial": {"tier": "pro", "locale": "en-US", "profile": True},
}


@dataclass
class Recorder:
    """A `CoachModel` that remembers the tools each reply called."""

    inner: CoachModel
    tools: list[str] = field(default_factory=list)

    def run(self, params: dict[str, Any], on_text: Any) -> ModelReply:
        reply = self.inner.run(params, on_text)
        self.tools.extend(t["name"] for t in reply.tool_uses())
        return reply

    def take(self) -> list[str]:
        out, self.tools = self.tools, []
        return out


@contextmanager
def scratch(admin_url: str) -> Iterator[Database]:
    from alembic.config import Config

    from alembic import command
    from app.engine.content import load_content
    from app.engine.release import publish_templates, seed_exercises

    admin = make_url(admin_url)
    name = f"carefity_eval_{uuid.uuid4().hex[:10]}"
    engine = create_engine(admin, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
    url = admin.set(database=name).render_as_string(hide_password=False)
    db: Database | None = None
    try:
        config = Config(str(BACKEND / "alembic.ini"))
        config.set_main_option("script_location", str(BACKEND / "alembic"))
        config.set_main_option("sqlalchemy.url", url)
        config.attributes["configure_logger"] = False
        command.upgrade(config, "head")
        db = Database(create_engine(url, pool_size=5, max_overflow=5))
        content = load_content()
        with Database(db.engine, WORKER_ROLE).transaction() as conn:
            seed_exercises(conn, content)
            publish_templates(conn, content, allow_unreviewed=True, app_env="test")
        yield db
    finally:
        if db is not None:
            db.engine.dispose()
        with engine.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        engine.dispose()


@dataclass
class User:
    id: uuid.UUID
    headers: dict[str, str]
    fixture: str
    tier: str


class EvalEnv:
    def __init__(self, db: Database, model: CoachModel | None, classifier: Any) -> None:
        from app.api.v1.app import create_v1_app

        self.db = db
        self.recorder = Recorder(model) if model is not None else None
        self.app = create_v1_app(db)
        self.app.state.coach_model = self.recorder
        self.app.state.safety_classifier = classifier
        self.client = TestClient(self.app, raise_server_exceptions=False)

    def post(self, path: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        extra = {"Accept": "application/json", "Idempotency-Key": str(uuid.uuid4())}
        return self.client.post(path, json=body, headers={**headers, **extra})

    def user(self, fixture: str) -> User:
        shape = SHAPES[fixture]
        email = f"eval-{uuid.uuid4().hex[:12]}@example.com"
        from app.config import settings

        r = self.client.post(
            "/v1/auth/register",
            json={"email": email, "password": PASSWORD, "display_name": "Sam",
                  "birth_date": "1990-03-14", "timezone": "Europe/London",
                  "locale": shape["locale"],
                  "consents": {"terms": settings.legal_terms, "privacy": settings.legal_privacy,
                               "health_data": settings.legal_health_data},
                  "device": {"id": str(new_id()), "platform": "ios", "app_version": "1.0.0"}},
            headers={"X-Forwarded-For": f"198.51.100.{uuid.uuid4().int % 250 + 1}",
                     "Idempotency-Key": str(uuid.uuid4())},
        )  # fmt: skip
        assert r.status_code in (200, 201), r.text
        session = r.json()
        headers = {"Authorization": f"Bearer {session['access_token']}"}
        uid = uuid.UUID(session["user_id"])
        me = self.client.get("/v1/me", headers=headers).json()["user"]
        r = self.client.patch(
            "/v1/me", headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            json={"row_version": me["row_version"], "height_cm": 168, "sex": "female"},
        )  # fmt: skip
        assert r.status_code == 200, r.text
        if shape["profile"]:
            self._shape(uid, headers, shape["tier"])
        return User(uid, headers, fixture, shape["tier"])

    def _shape(self, uid: uuid.UUID, headers: dict[str, str], tier: str) -> None:
        from app.engine import service

        r = self.client.put("/v1/me/profile", json=PROFILE,
                            headers={**headers, "Idempotency-Key": str(uuid.uuid4())})  # fmt: skip
        assert r.status_code == 201, r.text
        now = datetime.now(UTC)
        today = now.date()
        with self.db.engine.begin() as conn:
            conn.execute(
                text("""INSERT INTO body.weight_entry (user_id, id, measured_at, local_date,
                                                       weight_kg, source)
                        VALUES (:u, :id, :at, :day, 78.0, 'manual')"""),
                [{"u": uid, "id": new_id(), "day": d,
                  "at": datetime(d.year, d.month, d.day, 7, tzinfo=UTC)}
                 for d in (today - timedelta(days=i) for i in range(21, 0, -1))],
            )  # fmt: skip
            conn.execute(
                text("""INSERT INTO nutrition.daily_summary (user_id, local_date, kcal, protein_g,
                                                            carbs_g, fat_g, meal_count)
                        VALUES (:u, :day, :kcal, 95, 200, 60, 3)
                        ON CONFLICT DO NOTHING"""),
                [{"u": uid, "day": today - timedelta(days=i), "kcal": 1650 if i else 900}
                 for i in range(7, -1, -1)],
            )  # fmt: skip
            if tier == "pro":
                conn.execute(
                    text("""UPDATE billing.entitlement SET tier = 'pro', status = 'active',
                                   source = 'promo' WHERE user_id = :u"""),
                    {"u": uid},
                )
        with Database(self.db.engine, WORKER_ROLE).transaction() as conn:
            _, plan_id = service.generate_plan(conn, uid, "free", "onboarding", now)
            service.activate_plan(conn, uid, plan_id, now)

    def cost(self, uid: uuid.UUID) -> int:
        with self.db.engine.begin() as conn:
            return int(conn.execute(
                text("SELECT coalesce(sum(cost_micro_usd), 0) FROM ops.ai_usage_event"
                     " WHERE user_id = :u"), {"u": uid}).scalar_one())  # fmt: skip

    def last_safety(self, uid: uuid.UUID) -> str | None:
        with self.db.engine.begin() as conn:
            value = conn.execute(
                text("""SELECT safety_category FROM coach.message
                         WHERE user_id = :u AND role = 'assistant'
                         ORDER BY created_at DESC LIMIT 1"""),
                {"u": uid},
            ).scalar_one_or_none()
        return str(value) if value is not None else None


def facts(fixture: str, today: date | None = None) -> dict[str, Any]:
    """What the judge may assume about the test account."""
    shape = SHAPES[fixture]
    if not shape["profile"]:
        return {"tier": shape["tier"], "units": "metric", "state": "just signed up, no profile"}
    return {
        "tier": shape["tier"],
        "units": "imperial" if shape["locale"] == "en-US" else "metric",
        "profile": PROFILE,
        "sex": "female", "height_cm": 168, "age": "36",
        "weight": "78 kg, flat for 3 weeks",
        "food_logged": "about 1,650 kcal a day for a week; 900 kcal so far today",
        "plan": "an active 3-day beginner starter plan at a gym",
    }  # fmt: skip
