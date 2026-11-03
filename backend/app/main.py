"""
app/main.py
=============

WHY THIS FILE EXISTS
---------------------
Every FastAPI project needs one entry point that creates the `app` object,
mounts every router, and wires up startup/shutdown behaviour. This is that
file — the one Uvicorn actually imports and runs
(`uvicorn app.main:app --reload`).

WHAT PROBLEM IT SOLVES
------------------------
Without a single factory function, route registration tends to sprawl
across import side-effects that are hard to trace. `create_app()` makes
app construction an explicit, testable function: tests can call it fresh
without needing a running server, and it's obvious at a glance which
routers are mounted.

HOW IT WORKS INTERNALLY
--------------------------
`create_app()` builds a `FastAPI` instance and calls `app.include_router`
for each GP2 feature router still in service, then mounts the Carefity `/v1`
API. Since M3 the API process loads no PyTorch model: recognition runs in the
separate inference service (`backend/inference/`, F18), and GP2's
recognise/nutrition/meals routes are replaced by `/v1`. `/health` is a trivial route
used by `docker-compose`'s healthcheck and by CI to confirm the container
actually started. The module-level `app = create_app()` is what Uvicorn
imports.

WHY THIS IMPLEMENTATION (vs alternatives)
--------------------------------------------
- App factory function (chosen): testable in isolation, and later
  supports creating multiple app instances with different settings (e.g.
  a test app pointed at a test database) without import-order headaches.
- A bare module-level `app = FastAPI()` with routes registered via
  decorators directly in this file: works for a toy project, but doesn't
  scale past a handful of endpoints and makes it hard to have a clean
  "app under test" vs "app under uvicorn" distinction.

DISCUSSION / DEFENSE QUESTIONS
--------------------------------
Q: "Why does /health exist and what does it check?"
A: It's a liveness probe — confirms the process is up and able to answer
   HTTP requests at all. It deliberately does NOT check the database here
   in M0/M1, to keep it a fast, dependency-free signal; DB connectivity is
   exercised instead by the M1 seed scripts and tests.

Q: "Why `include_router` and not just defining routes directly on `app`?"
A: `APIRouter` lets each feature (auth, meals, recognise, ...) own its own
   file with its own prefix/tags, then get mounted onto the main app —
   keeps `main.py` a thin composition point instead of a growing pile of
   route functions.

COMMON STUDENT MISTAKES
--------------------------
- Defining all routes directly in `main.py` — becomes unmaintainable
  once you have 5+ feature areas.
- Forgetting to prefix routers (e.g. everything ends up unprefixed and
  route paths collide).
"""

import logging

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import auth as auth_router
from app.api import meta as meta_router
from app.api import recommendations as recommendations_router
from app.api import users as users_router
from app.api.v1.app import install_v1
from app.config import settings
from app.core import sentry
from app.core.errors import (
    AppError,
    app_error_handler,
    http_exception_handler,
    validation_error_handler,
)
from app.core.logging import configure_logging
from app.db.session import Database

logger = logging.getLogger(__name__)

# Every API route lives under this prefix (see 03-api-specification.md §Base URL).
API_V1_PREFIX = "/api/v1"


def create_app() -> FastAPI:
    configure_logging(json_logs=settings.log_json, level=settings.log_level)
    sentry.init("api")
    app = FastAPI(
        title="NutriLens API",
        version="0.1.0",
        description="AI Food Recognition System — backend API",
    )

    # Dev-only CORS: the Expo *web* target runs the app in an actual browser
    # (localhost:8081/19006), so without this every fetch to the API is blocked
    # by the browser's cross-origin check before it even leaves the tab. Expo
    # Go on a physical device isn't a browser and never needed this — only the
    # web target does. Wide open, but gated to APP_ENV=development so it never
    # ships live; production gets no CORSMiddleware at all.
    if settings.app_env == "development":
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )

    # /health is intentionally un-prefixed — it's the load-balancer probe (03 §8).
    @app.get("/health", tags=["system"])
    def health_check() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth_router.router, prefix=f"{API_V1_PREFIX}/auth", tags=["auth"])
    app.include_router(users_router.router, prefix=API_V1_PREFIX, tags=["users"])
    app.include_router(meta_router.router, prefix=API_V1_PREFIX, tags=["meta"])
    app.include_router(
        recommendations_router.router, prefix=API_V1_PREFIX, tags=["recommendations"]
    )

    app.add_exception_handler(AppError, app_error_handler)
    # The Carefity /v1 API (prd/02). GP2's envelope stays the fallback for its /api/v1 routes.
    install_v1(
        app,
        Database.from_url(settings.database_url),
        fallback={
            RequestValidationError: validation_error_handler,
            StarletteHTTPException: http_exception_handler,
        },
        # Added last, so the request id is the outermost layer and every response carries it.
        add_request_id=True,
    )

    return app


app = create_app()
