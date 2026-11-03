"""
app/api/v1/system.py
====================

WHY THIS FILE EXISTS
--------------------
Three routes the platform and the app need before anything else (prd/02 §5.1):

- `GET /ready` decides whether an instance gets traffic. It checks that the database answers
  within 1 second. `GET /health` (kept from GP2) is the liveness probe and touches nothing.
- `GET /v1/meta/config` is public and cacheable for 5 minutes. It carries the minimum and
  latest app versions, the store links, the legal document versions the user agrees to,
  the server-side feature switches, and the free plan's limits **for display**. The limits
  are read from `billing.plan_limit`, so changing a row there changes what the app shows.
  Enforcement happens on each request (A3).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text

from app.config import settings
from app.core.problems import ERROR_RESPONSES, ApiError
from app.db.session import Database

router = APIRouter(responses=ERROR_RESPONSES)

FREE_LIMITS = text("""
    SELECT feature, period, limit_value FROM billing.plan_limit WHERE tier = 'free'
    """)


class PlatformVersions(BaseModel):
    ios: str
    android: str


class MetaConfig(BaseModel):
    min_supported_version: PlatformVersions
    latest_version: PlatformVersions
    store_urls: PlatformVersions
    legal: dict[str, str]
    features: dict[str, bool]
    plan_limits: dict[str, dict[str, int]]
    support_email: str


def database(request: Request) -> Database:
    db: Database = request.app.state.database
    return db


@router.get("/ready", tags=["system"], include_in_schema=False)
def ready(request: Request) -> JSONResponse:
    if database(request).ping(timeout_ms=1000):
        return JSONResponse({"status": "ready"})
    raise ApiError("SERVICE_UNAVAILABLE", headers={"Retry-After": "5"})


def _plan_limits(db: Database) -> dict[str, dict[str, int]]:
    with db.transaction() as conn:
        rows = conn.execute(FREE_LIMITS).all()
    names = {
        ("coach_message", "day"): "coach_message",
        ("ai_food_scan", "day"): "ai_food_scan",
        ("inbody_extract", "month"): "inbody_extract_per_month",
        ("rewarded_bonus", "day"): "rewarded_bonus_per_day",
    }
    return {"free": {names[(f, p)]: v for f, p, v in rows if (f, p) in names}}


@router.get("/v1/meta/config", response_model=MetaConfig, tags=["meta"])
def meta_config(request: Request, response: Response) -> Any:
    body = MetaConfig(
        min_supported_version=PlatformVersions(**settings.min_versions()),
        latest_version=PlatformVersions(
            ios=settings.latest_version_ios, android=settings.latest_version_android
        ),
        store_urls=PlatformVersions(**settings.store_urls()),
        legal={
            "terms": settings.legal_terms,
            "privacy": settings.legal_privacy,
            "health_data": settings.legal_health_data,
            "body_photos_store": settings.legal_body_photos_store,
            "images_train": settings.legal_images_train,
        },
        features={
            "depth_lidar": settings.feature_depth_lidar,
            "depth_arcore": settings.feature_depth_arcore,
            "rewarded_ads": settings.feature_rewarded_ads,
            "barcode": settings.feature_barcode,
            "recognition_fallback": settings.feature_recognition_fallback,
        },
        plan_limits=_plan_limits(database(request)),
        support_email=settings.support_email,
    )
    etag = (
        '"'
        + hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()[:32]
        + '"'
    )
    if request.headers.get("if-none-match") == etag:
        return Response(
            status_code=304, headers={"ETag": etag, "Cache-Control": "public, max-age=300"}
        )
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "public, max-age=300"
    return body
