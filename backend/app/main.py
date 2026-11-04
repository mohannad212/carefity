"""
app/main.py
=============

WHY THIS FILE EXISTS
---------------------
The entry point Uvicorn imports (`uvicorn app.main:app`). `create_app()` builds the Carefity
API: `/health`, plus everything `install_v1` mounts (`/v1/...`, `/ready`).

GP2's `/api/v1` routes (auth, users, meta, recommendations) and their SQLAlchemy models retired
at M5's close-out (M5 S10). `/v1` had replaced each of them, and their tables were never part
of the Carefity schema, so they could no longer answer against a migrated database. With them
went GP2's error envelope: every path now gets the `/v1` problem shape (prd/02 §3).

Since M3 the API process loads no PyTorch model: recognition runs in the separate inference
service (`backend/inference/`, F18).

DISCUSSION / DEFENSE QUESTIONS
--------------------------------
Q: "Why does /health exist and what does it check?"
A: It's a liveness probe: the process is up and answering HTTP. It deliberately checks nothing
   else, so it stays fast; `/ready` is the readiness probe that checks the database.
"""

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.app import install_v1
from app.config import settings
from app.core import sentry
from app.core.logging import configure_logging
from app.db.session import Database

logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    configure_logging(json_logs=settings.log_json, level=settings.log_level)
    sentry.init("api")
    app = FastAPI(title="Carefity API", version="1.0.0")

    # Dev-only CORS: the Expo *web* target runs the app in a browser (localhost:8081/19006),
    # which blocks every cross-origin fetch without it. Expo Go on a phone never needed it.
    # Gated to APP_ENV=development, so staging and production get no CORSMiddleware at all.
    if settings.app_env == "development":
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )

    # /health is intentionally un-prefixed: it's the load-balancer probe.
    @app.get("/health", tags=["system"])
    def health_check() -> dict[str, str]:
        return {"status": "ok"}

    # Added last, so the request id is the outermost layer and every response carries it.
    install_v1(app, Database.from_url(settings.database_url), add_request_id=True)

    return app


app = create_app()
