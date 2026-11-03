"""
app/db/queries/billing.py
=========================

WHY THIS FILE EXISTS
--------------------
Free users get 5 coach messages a day and paid users get a fair-use cap; the counters must be
exact even when a user taps send on two phones at once (prd/01 §15.2, FR-C2). The entitlement
row must never be rolled back by a webhook that arrives late (prd/01 §15.4).

HOW IT WORKS
------------
- **Q7, `use_unit`:** one atomic upsert. `ON CONFLICT DO UPDATE ... WHERE used < limit +
  bonus` locks the counter row, so two requests at "4 of 5 used" can't both succeed. No row
  back means the limit is reached (the API answers `429 QUOTA_EXHAUSTED`). Reading,
  deciding, then writing in application code can't make that guarantee.
- **`refund_unit`** gives a unit back when the AI call fails after reserving it, and never
  takes the counter below zero.
- **`grant_ad_bonus`:** first uses one unit of the shared `rewarded_bonus` counter (3 a day
  in total, however the user splits them), then adds one bonus to the chosen feature. It runs
  in the same transaction as the `billing.ad_reward` insert; if the cap is reached nothing
  is granted.
- **`apply_entitlement_event`** changes the entitlement only if the event is not older than
  the last one applied, so an expiry that arrives after a renewal changes nothing.
- **Q29, the webhook inbox:** the endpoint records each event once (the primary key drops a
  re-delivery) and answers at once; the worker claims pending events with `SKIP LOCKED`,
  oldest first, via `ix_provider_event__pending`.
- **Q6, `is_pro`:** every request asks it, so it's one primary-key lookup, cached by the API
  for 30 seconds. The expiry check, with an hour's slack, is a backstop for a missed webhook;
  the nightly reconciliation is the real fix (prd/01 §9.2).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import Connection, text

REWARDED_BONUS = "rewarded_bonus"

# Q6 (prd/01 §9.2, §12.2).
Q6_IS_PRO = text("""
    SELECT tier = 'pro' AND (expires_at IS NULL OR expires_at > now() - interval '1 hour')
      FROM billing.entitlement WHERE user_id = :user_id
    """)

# Q7 (prd/01 §12.2).
USE_UNIT = text("""
    INSERT INTO billing.usage_counter AS c (user_id, feature, period_start, used)
    VALUES (:user_id, :feature, :period, 1)
    ON CONFLICT (user_id, feature, period_start)
    DO UPDATE SET used = c.used + 1, updated_at = now()
     WHERE c.used < :limit + c.bonus
    RETURNING c.used, c.bonus
    """)

REFUND_UNIT = text("""
    UPDATE billing.usage_counter SET used = used - 1, updated_at = now()
     WHERE user_id = :user_id AND feature = :feature AND period_start = :period AND used > 0
    """)

ADD_BONUS = text("""
    INSERT INTO billing.usage_counter AS c (user_id, feature, period_start, bonus)
    VALUES (:user_id, :feature, :period, 1)
    ON CONFLICT (user_id, feature, period_start)
    DO UPDATE SET bonus = c.bonus + 1, updated_at = now()
    RETURNING c.bonus
    """)

APPLY_ENTITLEMENT_EVENT = text("""
    UPDATE billing.entitlement
       SET tier = :tier, status = :status, source = :source, expires_at = :expires_at,
           will_renew = :will_renew, last_event_at = :event_at
     WHERE user_id = :user_id AND (last_event_at IS NULL OR last_event_at <= :event_at)
    """)


@dataclass(frozen=True)
class Usage:
    used: int
    bonus: int


def use_unit(
    conn: Connection, user_id: uuid.UUID, feature: str, period: date, limit: int
) -> Usage | None:
    """Use one unit of `feature` for `period`. None when the limit (plus bonus) is reached.

    A unit's first use always succeeds: the INSERT path doesn't check the limit, so callers
    never pass a `limit` of 0 (a feature with no allowance is refused before calling).
    """
    row = conn.execute(
        USE_UNIT, {"user_id": user_id, "feature": feature, "period": period, "limit": limit}
    ).one_or_none()
    return Usage(*row) if row else None


def refund_unit(conn: Connection, user_id: uuid.UUID, feature: str, period: date) -> bool:
    """Give back one unit; False if there was nothing to give back."""
    params = {"user_id": user_id, "feature": feature, "period": period}
    return conn.execute(REFUND_UNIT, params).rowcount == 1


def grant_ad_bonus(
    conn: Connection, user_id: uuid.UUID, feature: str, period: date, daily_cap: int
) -> int | None:
    """Spend one shared ad slot and add a bonus to `feature`; the new bonus, or None at the cap."""
    if use_unit(conn, user_id, REWARDED_BONUS, period, daily_cap) is None:
        return None
    params = {"user_id": user_id, "feature": feature, "period": period}
    return int(conn.execute(ADD_BONUS, params).scalar_one())


def apply_entitlement_event(
    conn: Connection,
    user_id: uuid.UUID,
    event_at: datetime,
    *,
    tier: str,
    status: str,
    source: str | None,
    expires_at: datetime | None,
    will_renew: bool | None,
) -> bool:
    """Apply a provider event; False if a newer event has already been applied."""
    params = {
        "user_id": user_id,
        "event_at": event_at,
        "tier": tier,
        "status": status,
        "source": source,
        "expires_at": expires_at,
        "will_renew": will_renew,
    }
    return conn.execute(APPLY_ENTITLEMENT_EVENT, params).rowcount == 1


def is_pro(conn: Connection, user_id: uuid.UUID) -> bool:
    """Q6: whether the user has Pro right now; False with no entitlement row yet."""
    return bool(conn.execute(Q6_IS_PRO, {"user_id": user_id}).scalar())


# Q29 (prd/01 §9.4, §12.2).
Q29_RECORD_EVENT = text("""
    INSERT INTO billing.provider_event (provider, event_id, event_type, event_at, app_user_id,
                                        payload)
    VALUES (:provider, :event_id, :event_type, :event_at, :app_user_id, CAST(:payload AS jsonb))
    ON CONFLICT (provider, event_id) DO NOTHING
    """)

Q29_CLAIM_PENDING = text("""
    SELECT provider, event_id, event_type, event_at, app_user_id, payload, attempts
      FROM billing.provider_event
     WHERE processed_at IS NULL
     ORDER BY received_at
     LIMIT :batch
       FOR UPDATE SKIP LOCKED
    """)


def record_provider_event(
    conn: Connection,
    provider: str,
    event_id: str,
    event_type: str,
    event_at: datetime,
    app_user_id: uuid.UUID | None,
    payload_json: str,
) -> bool:
    """Q29: store a verified webhook once; False when it was already received."""
    params = {
        "provider": provider,
        "event_id": event_id,
        "event_type": event_type,
        "event_at": event_at,
        "app_user_id": app_user_id,
        "payload": payload_json,
    }
    return conn.execute(Q29_RECORD_EVENT, params).rowcount == 1


def claim_pending_events(conn: Connection, batch: int) -> list[Any]:
    """Q29: lock up to `batch` unprocessed events, oldest first, for this transaction."""
    return list(conn.execute(Q29_CLAIM_PENDING, {"batch": batch}))
