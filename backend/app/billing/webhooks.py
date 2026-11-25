"""
app/billing/webhooks.py
=======================

WHY THIS FILE EXISTS
--------------------
RevenueCat tells us something changed by calling `POST /v1/webhooks/revenuecat` (prd/09 §4.1).
It retries anything that isn't a quick `2xx`, so the endpoint must answer fast and must cope
with the same event arriving more than once. Anyone on the internet can call the URL, so it
must also refuse a request that doesn't carry our secret.

HOW IT WORKS
------------
- **Authentication:** the `Authorization` header must equal `REVENUECAT_WEBHOOK_SECRET` (the
  value configured in RevenueCat's dashboard), compared in constant time. With no secret
  configured every request is refused, so an unconfigured server can't be fed events.
- **The inbox** (prd/01 §9.4): the event is inserted into `billing.provider_event` keyed by
  RevenueCat's event id, `ON CONFLICT DO NOTHING`, and the endpoint answers `200`. A
  re-delivery is dropped by the primary key. The worker's processor does the real work.
- **Ignored events:** `TEST` events, and `SANDBOX` events in production, are recorded already
  processed with `last_error = 'ignored: sandbox/test'`, so they're kept for audit but never
  change anyone's access.
- **A body that isn't a RevenueCat event** is `400 MALFORMED_REQUEST`. That only happens to a
  request we'd never accept anyway; real events always parse.
"""

from __future__ import annotations

import hmac
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, text

from app.billing.entitlements import payload_json
from app.core.problems import ApiError
from app.db.queries import billing as billing_q

PROVIDER = "revenuecat"
IGNORED = "ignored: sandbox/test"

RECORD_IGNORED = text("""
    INSERT INTO billing.provider_event (provider, event_id, event_type, event_at, app_user_id,
                                        payload, processed_at, last_error)
    VALUES (:provider, :event_id, :event_type, :event_at, :app_user_id, CAST(:payload AS jsonb),
            now(), :error)
    ON CONFLICT (provider, event_id) DO NOTHING
    """)


def authorized(header: str | None, secret: str) -> bool:
    """The shared secret, compared in constant time; never true without a configured secret."""
    if not secret or header is None:
        return False
    return hmac.compare_digest(header.encode(), secret.encode())


def as_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def parse_event(body: Any) -> dict[str, Any]:
    event = body.get("event") if isinstance(body, dict) else None
    if not isinstance(event, dict) or not event.get("id") or not event.get("type"):
        raise ApiError("MALFORMED_REQUEST", message="Not a RevenueCat event.")
    try:
        int(event["event_timestamp_ms"])
    except (KeyError, TypeError, ValueError):
        raise ApiError("MALFORMED_REQUEST", message="The event has no timestamp.") from None
    return event


def receive_revenuecat(conn: Connection, body: Any, app_env: str) -> bool:
    """Store one event in the inbox; False when it was already there."""
    event = parse_event(body)
    event_at = datetime.fromtimestamp(int(event["event_timestamp_ms"]) / 1000, tz=UTC)
    event_id, event_type = str(event["id"]), str(event["type"])
    app_user_id = as_uuid(event.get("app_user_id"))
    payload = payload_json(body)
    sandbox = str(event.get("environment") or "").upper() == "SANDBOX"
    if event_type == "TEST" or (sandbox and app_env == "production"):
        params = {
            "provider": PROVIDER,
            "event_id": event_id,
            "event_type": event_type,
            "event_at": event_at,
            "app_user_id": app_user_id,
            "payload": payload,
            "error": IGNORED,
        }
        return conn.execute(RECORD_IGNORED, params).rowcount == 1
    return billing_q.record_provider_event(
        conn, PROVIDER, event_id, event_type, event_at, app_user_id, payload
    )
