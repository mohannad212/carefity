"""
app/api/v1/app.py
=================

WHY THIS FILE EXISTS
--------------------
The `/v1` API is assembled in one place, so the production app and the API tests get exactly
the same routes, middleware and error handling.

HOW IT WORKS
------------
- `install_v1(app, database)` adds the `/v1` routers, the error envelope, and the middleware in
  prd/02 §4.8's order. Starlette runs the last-added middleware first, so it's added in
  reverse. From the outside in: the request id, the access log, the security headers, the
  version check, the per-user rate limit, idempotency, and the catch-all that turns a crash
  into an envelope still carrying the request id.
- `create_v1_app(database)` builds a FastAPI app with only `/v1` (no `/health`, Sentry or
  logging setup), which keeps the API tests fast. `app.main.create_app` calls `install_v1`
  on the served app.
"""

from __future__ import annotations

import httpx
from fastapi import FastAPI

from app.api.v1 import (
    auth,
    coach,
    foods,
    me,
    meals,
    profile,
    recognitions,
    reviews,
    sync,
    system,
    training,
)
from app.api.v1.idempotency import IdempotencyMiddleware
from app.api.v1.middleware import (
    AppVersionMiddleware,
    RequestLogMiddleware,
    SecurityHeadersMiddleware,
    UnhandledErrorMiddleware,
    UserRateLimitMiddleware,
)
from app.coach.model import ClaudeCoachModel, CoachModel
from app.coach.tools.base import Toolbox
from app.coach.tools.registry import CoachToolbox
from app.config import settings
from app.core.logging import RequestIdMiddleware
from app.core.problems import install_problem_handlers
from app.db.session import Database
from app.identity.oauth import OAuthClient
from app.nutrition.off_live import OffClient
from app.recognition.fallback_llm import FallbackClient
from app.recognition.inference_client import InferenceClient
from app.storage import Storage
from app.storage import from_settings as storage_from_settings

ROUTERS = (
    system.router,
    auth.router,
    me.router,
    profile.router,
    foods.router,
    foods.nutrition_router,
    foods.meta_router,
    meals.router,
    training.router,
    reviews.router,
    sync.router,
    recognitions.router,
    coach.router,
)


def install_v1(
    app: FastAPI,
    database: Database,
    add_request_id: bool = True,
    oauth: OAuthClient | None = None,
    off_client: OffClient | None = None,
    inference: InferenceClient | None = None,
    llm_fallback: FallbackClient | None = None,
    storage: Storage | None = None,
    coach_model: CoachModel | None = None,
    coach_tools: Toolbox | None = None,
) -> None:
    app.state.database = database
    # None without an Anthropic key: the coach answers COACH_UNAVAILABLE and spends nothing.
    app.state.coach_model = coach_model or (
        ClaudeCoachModel() if settings.anthropic_api_key else None
    )
    app.state.coach_tools = coach_tools or CoachToolbox()
    app.state.inference = inference or InferenceClient(httpx.Client())
    # None when no Anthropic key is configured: the fallback reports "unavailable".
    app.state.fallback = (
        llm_fallback if llm_fallback is not None else FallbackClient.from_settings()
    )
    app.state.storage = storage or storage_from_settings()
    app.state.oauth = oauth or OAuthClient(httpx.Client())
    app.state.off_client = off_client or OffClient(httpx.Client())
    for router in ROUTERS:
        app.include_router(router)
    install_problem_handlers(app)
    # Innermost first: Starlette runs the last-added middleware first.
    app.add_middleware(UnhandledErrorMiddleware)
    app.add_middleware(IdempotencyMiddleware, database=database)
    app.add_middleware(
        UserRateLimitMiddleware,
        per_minute=settings.user_rate_per_minute,
        burst=settings.user_rate_burst,
    )
    app.add_middleware(
        AppVersionMiddleware, minimums=settings.min_versions, store_urls=settings.store_urls
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestLogMiddleware)
    if add_request_id:
        app.add_middleware(RequestIdMiddleware)


def create_v1_app(
    database: Database,
    oauth: OAuthClient | None = None,
    off_client: OffClient | None = None,
    inference: InferenceClient | None = None,
    llm_fallback: FallbackClient | None = None,
    storage: Storage | None = None,
) -> FastAPI:
    app = FastAPI(title="Carefity API", version="1.0.0")
    install_v1(app, database, oauth=oauth, off_client=off_client, inference=inference,
               llm_fallback=llm_fallback, storage=storage)  # fmt: skip
    return app
