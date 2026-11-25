"""
app/api/v1/billing.py
=====================

WHY THIS FILE EXISTS
--------------------
The two billing routes the store purchase flow needs on the server (prd/02 §5.13, prd/09
§3-§4): the app's "I just bought something, check now", and RevenueCat's webhook.

HOW IT WORKS
------------
- **`POST /v1/billing/refresh`** (signed in, 10 an hour): fetches the caller's subscriber
  from RevenueCat with no transaction open, derives the entitlement (prd/09 §4.2) and writes
  it with the ordering guard, clears this process's entitlement cache, and returns the
  entitlement. If RevenueCat can't be reached (or isn't configured) it's
  `503 BILLING_PROVIDER_UNAVAILABLE`: the app shows "Activating your subscription…" and the
  webhook catches up (prd/09 §3 step 4). It writes only the entitlement; the worker upserts
  the store subscription when the webhook arrives.
- **`POST /v1/webhooks/revenuecat`** (RevenueCat's shared secret): stores the event in the
  inbox and answers `200` at once (`app/billing/webhooks.py`). The worker does the rest
  (`app/billing/processor.py`).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.api.v1.deps import CurrentUser, current_user, database, forget_cached_status
from app.api.v1.me import EntitlementOut
from app.billing import entitlements, webhooks
from app.billing.revenuecat import RevenueCatUnavailable, SubscriberSource
from app.config import settings
from app.core.problems import ERROR_RESPONSES, ApiError
from app.db.queries import ops as ops_q
from app.db.session import Database

router = APIRouter(prefix="/v1", tags=["billing"], responses=ERROR_RESPONSES)

REFRESH_PER_HOUR = 10


class RefreshOut(BaseModel):
    entitlement: EntitlementOut


class WebhookOut(BaseModel):
    received: bool


def _rate_limit(db: Database, user: CurrentUser, now: datetime) -> None:
    window = timedelta(hours=1)
    with db.transaction() as conn:
        hits = ops_q.hit_rate_limit(conn, f"billing_refresh:{user.id}", now, window)
    if hits > REFRESH_PER_HOUR:
        seconds = int(window.total_seconds())
        retry_after = seconds - int(now.timestamp()) % seconds
        raise ApiError("RATE_LIMITED", headers={"Retry-After": str(max(retry_after, 1))})


@router.post("/billing/refresh", response_model=RefreshOut)
def refresh(
    request: Request,
    user: CurrentUser = Depends(current_user),
    db: Database = Depends(database),
) -> dict[str, Any]:
    now = datetime.now(UTC)
    _rate_limit(db, user, now)
    source: SubscriberSource | None = request.app.state.revenuecat
    if source is None:
        raise ApiError("BILLING_PROVIDER_UNAVAILABLE")
    try:
        state = source.subscriber(str(user.id))  # no transaction open across the call
    except RevenueCatUnavailable:
        raise ApiError("BILLING_PROVIDER_UNAVAILABLE") from None
    with db.transaction(user.id) as conn:
        derived = entitlements.derive(state, now)
        entitlements.write(conn, user.id, derived, now, with_subscription=False)
        current = entitlements.entitlement_json(conn, user.id)
    forget_cached_status(user.id)
    return {"entitlement": current}


@router.post("/webhooks/revenuecat", response_model=WebhookOut)
async def revenuecat_webhook(
    request: Request,
    authorization: str | None = Header(default=None),
    db: Database = Depends(database),
) -> dict[str, Any]:
    if not webhooks.authorized(authorization, settings.revenuecat_webhook_secret):
        raise ApiError("UNAUTHORIZED")
    try:
        body = await request.json()
    except ValueError:
        raise ApiError("MALFORMED_REQUEST") from None
    await run_in_threadpool(_store, db, body)  # the database call is blocking
    return {"received": True}


def _store(db: Database, body: Any) -> None:
    with db.transaction() as conn:
        webhooks.receive_revenuecat(conn, body, settings.app_env)
