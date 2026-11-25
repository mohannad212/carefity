"""
tests/billing/fixtures.py
=========================

WHY THIS FILE EXISTS
--------------------
prd/09 §12.1 asks for RevenueCat payloads for every event type, replayed through the inbox and
the processor against a stubbed REST client. There is no RevenueCat project yet (the store
accounts, O3/O4, aren't open), so these are **hand-built from RevenueCat's documented shapes**:
the webhook `event` object and the `GET /v1/subscribers/{id}` `subscriber` object, with only
the fields the server reads. When the sandbox exists, recorded payloads replace them (an M8
handoff) and these tests must pass unchanged.
"""

from __future__ import annotations

import itertools
from datetime import datetime, timedelta
from typing import Any

from app.billing.revenuecat import RevenueCatUnavailable

_ids = itertools.count(1)


def iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def subscriber(
    *,
    product: str = "pro_monthly",
    store: str = "app_store",
    expires: datetime | None,
    period_type: str = "normal",
    grace: datetime | None = None,
    unsubscribed: datetime | None = None,
    billing_issue: datetime | None = None,
    refunded: datetime | None = None,
    purchased: datetime | None = None,
    lifetime: bool = False,
    transaction: str = "1000000001",
) -> dict[str, Any]:
    """A subscriber with the `pro` entitlement pointing at one subscription."""
    purchased = purchased or ((expires or datetime(2026, 1, 1)) - timedelta(days=30))
    entitlement = {
        "expires_date": None if lifetime else iso(expires),
        "grace_period_expires_date": iso(grace),
        "product_identifier": product,
        "purchase_date": iso(purchased),
    }
    subscription = {
        "expires_date": None if lifetime else iso(expires),
        "purchase_date": iso(purchased),
        "original_purchase_date": iso(purchased),
        "period_type": period_type,
        "store": store,
        "is_sandbox": True,
        "unsubscribe_detected_at": iso(unsubscribed),
        "billing_issues_detected_at": iso(billing_issue),
        "grace_period_expires_date": iso(grace),
        "refunded_at": iso(refunded),
        "original_transaction_id": transaction,
    }
    return {
        "entitlements": {"pro": entitlement},
        "subscriptions": {product: subscription},
        "non_subscriptions": {},
    }


def never_subscribed() -> dict[str, Any]:
    return {"entitlements": {}, "subscriptions": {}, "non_subscriptions": {}}


def event(
    event_type: str,
    user_id: Any,
    at: datetime,
    *,
    event_id: str | None = None,
    environment: str = "SANDBOX",
    **fields: Any,
) -> dict[str, Any]:
    """A webhook body: `{"api_version": "1.0", "event": {...}}`."""
    body: dict[str, Any] = {
        "id": event_id or f"evt-{next(_ids):06d}",
        "type": event_type,
        "event_timestamp_ms": int(at.timestamp() * 1000),
        "app_user_id": None if user_id is None else str(user_id),
        "original_app_user_id": None if user_id is None else str(user_id),
        "aliases": [] if user_id is None else [str(user_id)],
        "environment": environment,
        "product_id": "pro_monthly",
        "store": "APP_STORE",
        "period_type": "NORMAL",
    }
    body.update(fields)
    return {"api_version": "1.0", "event": body}


class StubRevenueCat:
    """The REST client's stand-in: a subscriber per user id, or 'down'."""

    def __init__(self) -> None:
        self.states: dict[str, dict[str, Any]] = {}
        self.down = False
        self.calls: list[str] = []

    def subscriber(self, app_user_id: str) -> dict[str, Any]:
        self.calls.append(app_user_id)
        if self.down:
            raise RevenueCatUnavailable("stub is down")
        return self.states.get(app_user_id, never_subscribed())
