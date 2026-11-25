"""
app/billing/entitlements.py
===========================

WHY THIS FILE EXISTS
--------------------
"Is this user Pro?" has one answer on the server, `billing.entitlement`, and every gate reads it
(prd/09 §10). This file turns RevenueCat's current view of a subscriber into that row, the same
way for a webhook, a refresh after purchase and (S2) the nightly reconciliation.

HOW IT WORKS
------------
- **`derive(subscriber, now, event)`** is a pure function: prd/09 §4.2's table, in order.
  - no `pro` entitlement ever: free, `none`;
  - not yet expired (or no expiry, a lifetime grant): Pro, `trialing` when the subscription's
    period is a trial, otherwise `active`;
  - expired but inside the store's grace period: Pro, `grace`, with `expires_at` at the end
    of the grace;
  - expired after a refund (`refunded_at`, or a `CANCELLATION` for `CUSTOMER_SUPPORT`): free,
    `refunded`;
  - expired with an open billing issue: free, `billing_retry` (Apple's retry, Google's hold);
  - otherwise free, `expired`.

  `will_renew` is true only with neither an unsubscribe nor a billing issue detected. The
  result always satisfies the table's CHECK: Pro exactly when the status is trialing, active
  or grace.
- **`write(conn, user_id, derived, event_at)`** creates the row if it's missing, then applies
  it with the ordering guard (`last_event_at <= event_at`, prd/01 §15.4), so an old event
  can't overwrite a newer one. The worker also upserts the store subscription into
  `billing.subscription`, keyed by the store's id, so a `TRANSFER` moves the row to its new
  owner. Promotional grants have no store subscription and only change the entitlement.
- **Side effects that are data** are written in the same transaction: the trial-ending
  reminder on day 5 at 10:00 local, and the billing-issue notice at most once every 3 days
  (prd/10 §2). The notification sender (S5) delivers them, under quiet hours and consents.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.core.uuid7 import new_id
from app.db.queries import billing as billing_q

ENTITLEMENT = "pro"
PAID_STATUSES = ("trialing", "active", "grace")
STORE_SOURCES = {"app_store": "app_store", "play_store": "play_store", "promotional": "promo"}
SUBSCRIPTION_PROVIDERS = ("app_store", "play_store")
TRIAL_REMINDER_DAY = 5  # prd/10 §2: "Trial day 5, 10:00 local"
TRIAL_REMINDER_AT = time(10, 0)
BILLING_NOTICE_EVERY = timedelta(days=3)


@dataclass(frozen=True)
class Derived:
    tier: str
    status: str
    source: str | None
    expires_at: datetime | None
    will_renew: bool | None
    subscription: dict[str, Any] | None  # the billing.subscription row, for store purchases


def parse_time(value: Any) -> datetime | None:
    """RevenueCat's ISO-8601 times (`...Z`); None for null or a value that isn't one."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _billing_period(product_id: str) -> str:
    lowered = product_id.lower()
    return "year" if "year" in lowered or "annual" in lowered else "month"


def derive(
    subscriber: dict[str, Any], now: datetime, event: dict[str, Any] | None = None
) -> Derived:
    """prd/09 §4.2 step 3: the entitlement RevenueCat's subscriber state implies right now."""
    entitlement = (subscriber.get("entitlements") or {}).get(ENTITLEMENT)
    if not isinstance(entitlement, dict):
        return Derived("free", "none", None, None, None, None)
    product_id = str(entitlement.get("product_identifier") or "")
    sub = (subscriber.get("subscriptions") or {}).get(product_id)
    sub = sub if isinstance(sub, dict) else {}

    expires = parse_time(entitlement.get("expires_date"))
    has_expiry = entitlement.get("expires_date") is not None
    grace = parse_time(entitlement.get("grace_period_expires_date")) or parse_time(
        sub.get("grace_period_expires_date")
    )
    store = str(sub.get("store") or ("promotional" if product_id.startswith("rc_promo") else ""))
    source = STORE_SOURCES.get(store)
    unsubscribed = sub.get("unsubscribe_detected_at") is not None
    billing_issue = sub.get("billing_issues_detected_at") is not None
    refunded = sub.get("refunded_at") is not None or (
        event is not None
        and event.get("type") == "CANCELLATION"
        and event.get("cancel_reason") == "CUSTOMER_SUPPORT"
    )
    will_renew = not unsubscribed and not billing_issue

    if not has_expiry or (expires is not None and expires > now):
        status = "trialing" if sub.get("period_type") == "trial" else "active"
        tier, expires_at = "pro", expires
    elif grace is not None and grace > now:
        status, tier, expires_at = "grace", "pro", grace
    elif refunded:
        status, tier, expires_at = "refunded", "free", expires
    elif billing_issue:
        status, tier, expires_at = "billing_retry", "free", expires
    else:
        status, tier, expires_at = "expired", "free", expires
    if status == "refunded":
        will_renew = False

    subscription = None
    if store in SUBSCRIPTION_PROVIDERS and product_id:
        started = parse_time(sub.get("original_purchase_date")) or parse_time(
            sub.get("purchase_date")
        )
        provider_id = (
            sub.get("original_transaction_id")
            or sub.get("store_transaction_id")
            or f"{product_id}:{sub.get('original_purchase_date') or ''}"
        )
        subscription = {
            "provider": store,
            "provider_subscription_id": str(provider_id),
            "product_id": product_id,
            "billing_period": _billing_period(product_id),
            "status": status,
            "is_trial": sub.get("period_type") == "trial",
            "started_at": started or now,
            "current_period_end": parse_time(sub.get("expires_date")) or expires,
            "canceled_at": parse_time(sub.get("unsubscribe_detected_at")),
            "ended_at": None if tier == "pro" else expires,
        }
    return Derived(tier, status, source, expires_at, will_renew, subscription)


ENSURE_ROW = text("""
    INSERT INTO billing.entitlement (user_id) VALUES (:u) ON CONFLICT (user_id) DO NOTHING
    """)

UPSERT_SUBSCRIPTION = text("""
    INSERT INTO billing.subscription (user_id, id, provider, provider_subscription_id,
                                      product_id, billing_period, status, is_trial, started_at,
                                      current_period_end, canceled_at, ended_at)
    VALUES (:user_id, :id, :provider, :provider_subscription_id, :product_id, :billing_period,
            :status, :is_trial, :started_at, :current_period_end, :canceled_at, :ended_at)
    ON CONFLICT (provider, provider_subscription_id) DO UPDATE
       SET user_id = EXCLUDED.user_id, product_id = EXCLUDED.product_id,
           billing_period = EXCLUDED.billing_period, status = EXCLUDED.status,
           is_trial = EXCLUDED.is_trial, current_period_end = EXCLUDED.current_period_end,
           canceled_at = EXCLUDED.canceled_at, ended_at = EXCLUDED.ended_at
    """)


def write(
    conn: Connection,
    user_id: uuid.UUID,
    derived: Derived,
    event_at: datetime,
    with_subscription: bool = True,
) -> bool:
    """Apply `derived` with the ordering guard; False when a newer event was already applied.

    `with_subscription=False` is the API's refresh: it may change only the caller's own
    entitlement, and the webhook that follows (worker) upserts the subscription.
    """
    conn.execute(ENSURE_ROW, {"u": user_id})
    applied = billing_q.apply_entitlement_event(
        conn,
        user_id,
        event_at,
        tier=derived.tier,
        status=derived.status,
        source=derived.source,
        expires_at=derived.expires_at,
        will_renew=derived.will_renew,
    )
    if with_subscription and derived.subscription is not None:
        conn.execute(
            UPSERT_SUBSCRIPTION, {"user_id": user_id, "id": new_id(), **derived.subscription}
        )
    return applied


def entitlement_json(conn: Connection, user_id: uuid.UUID) -> dict[str, Any]:
    """The `entitlement` object of `GET /v1/me` (prd/02 §5.2)."""
    row = conn.execute(
        text("""SELECT tier, status, source, expires_at, will_renew
                  FROM billing.entitlement WHERE user_id = :u"""),
        {"u": user_id},
    ).one_or_none()
    if row is None:
        return {
            "tier": "free",
            "status": "none",
            "source": None,
            "expires_at": None,
            "will_renew": None,
        }
    return {
        "tier": row.tier,
        "status": row.status,
        "source": row.source,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "will_renew": row.will_renew,
    }


# ---- Side effects that are data (prd/09 §4.2 step 5, prd/10 §2) ----

USER_ZONE = text("SELECT timezone FROM identity.app_user WHERE id = :u")
HAS_NOTIFICATION = text("""
    SELECT 1 FROM ops.notification
     WHERE user_id = :u AND template_key = :k AND scheduled_for > :since LIMIT 1
    """)
INSERT_NOTIFICATION = text("""
    INSERT INTO ops.notification (user_id, id, category, template_key, scheduled_for, local_date)
    VALUES (:u, :id, :category, :k, :at, :local_date)
    """)


def _schedule(
    conn: Connection, user_id: uuid.UUID, category: str, key: str, at: datetime, zone: ZoneInfo
) -> None:
    conn.execute(
        INSERT_NOTIFICATION,
        {
            "u": user_id,
            "id": new_id(),
            "category": category,
            "k": key,
            "at": at,
            "local_date": at.astimezone(zone).date(),
        },
    )


def schedule_trial_reminder(conn: Connection, user_id: uuid.UUID, trial_start: datetime) -> bool:
    """`trial_ending` on trial day 5 at 10:00 local; once per trial. False if already there."""
    zone = ZoneInfo(conn.execute(USER_ZONE, {"u": user_id}).scalar_one())
    day = trial_start.astimezone(zone).date() + timedelta(days=TRIAL_REMINDER_DAY - 1)
    at = datetime.combine(day, TRIAL_REMINDER_AT, zone).astimezone(UTC)
    since = trial_start - timedelta(days=1)
    if conn.execute(HAS_NOTIFICATION, {"u": user_id, "k": "trial_ending", "since": since}).first():
        return False
    _schedule(conn, user_id, "trial", "trial_ending", at, zone)
    return True


def schedule_billing_notice(conn: Connection, user_id: uuid.UUID, now: datetime) -> bool:
    """`billing_issue` now, at most once every 3 days (prd/10 §2). False when too soon."""
    since = now - BILLING_NOTICE_EVERY
    if conn.execute(HAS_NOTIFICATION, {"u": user_id, "k": "billing_issue", "since": since}).first():
        return False
    zone = ZoneInfo(conn.execute(USER_ZONE, {"u": user_id}).scalar_one())
    _schedule(conn, user_id, "billing", "billing_issue", now, zone)
    return True


def payload_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, separators=(",", ":"), default=str)
