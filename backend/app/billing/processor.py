"""
app/billing/processor.py
========================

WHY THIS FILE EXISTS
--------------------
The webhook endpoint only stores events (`app/billing/webhooks.py`). This is the worker step
that turns each stored event into the right `billing.entitlement` (prd/09 §4.2), every 5
seconds, oldest first.

HOW IT WORKS
------------
For each pending RevenueCat event:
1. **Resolve the users.** `app_user_id`, then `original_app_user_id` and `aliases`, must be a
   user we know (our UUID, G1). A `TRANSFER` names two sides, `transferred_from` and
   `transferred_to`, and both are recomputed. With nobody known the event is kept, since it
   may have arrived before the account, and given up after 7 days.
2. **Fetch each user's current state from RevenueCat** with no transaction open (prd/01
   §15.3): no row lock or pooled connection is held across a network call. If RevenueCat is
   down the event stays pending with `attempts + 1` and waits before its next try (5 s
   doubling, capped at an hour, in `next_attempt_at`), so a few stuck events never hold up
   the rest. After 20 attempts it's given up; the nightly reconciliation (S2) repairs the
   user. An unknown user waits the same way but isn't given up for 7 days.
3. **Write, in one transaction:** lock the event again (`FOR UPDATE SKIP LOCKED`, still
   unprocessed; another worker may have finished it meanwhile, which is fine), derive and
   write each user's entitlement with the ordering guard, schedule the event's notifications,
   and set `processed_at`.

Two workers can fetch the same user at once. The fetched state is authoritative and the write
is guarded, so whichever commits, the answer is the same.

The in-process entitlement cache lives in the API processes, so the worker can't clear it;
an upgrade reaches the API within its 30-second cache (prd/02 §14), or at once through
`/billing/refresh`, which the app calls after every purchase.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text

from app.billing import entitlements
from app.billing.revenuecat import RevenueCatUnavailable, SubscriberSource
from app.billing.webhooks import PROVIDER, as_uuid
from app.db.session import WORKER_ROLE, Database

logger = logging.getLogger(__name__)

BATCH = 50
MAX_ATTEMPTS = 20
UNKNOWN_USER_KEEP = timedelta(days=7)

PENDING = text("""
    SELECT event_id FROM billing.provider_event
     WHERE provider = :provider AND processed_at IS NULL
       AND (next_attempt_at IS NULL OR next_attempt_at <= :now)
     ORDER BY received_at
     LIMIT :batch
    """)

LOCK_EVENT = text("""
    SELECT event_id, event_type, event_at, received_at, app_user_id, payload, attempts
      FROM billing.provider_event
     WHERE provider = :provider AND event_id = :event_id AND processed_at IS NULL
       FOR UPDATE SKIP LOCKED
    """)

READ_EVENT = text("""
    SELECT event_id, event_type, event_at, received_at, app_user_id, payload, attempts
      FROM billing.provider_event WHERE provider = :provider AND event_id = :event_id
    """)

DONE = text("""
    UPDATE billing.provider_event SET processed_at = :now, last_error = :error
     WHERE provider = :provider AND event_id = :event_id
    """)

# `give_up` false (an unknown user) keeps retrying past MAX_ATTEMPTS until the 7 days pass.
FAILED = text("""
    UPDATE billing.provider_event
       SET attempts = LEAST(attempts + 1, 32000), last_error = left(:error, 500),
           next_attempt_at = :now + LEAST(interval '5 seconds' * power(2, LEAST(attempts, 10)),
                                          interval '1 hour'),
           processed_at = CASE WHEN :give_up AND attempts + 1 >= :max THEN :now END
     WHERE provider = :provider AND event_id = :event_id AND processed_at IS NULL
    """)

KNOWN_USERS = text("SELECT id FROM identity.app_user WHERE id = ANY(:ids)")


@dataclass
class Outcome:
    processed: int = 0
    retried: int = 0
    skipped: int = 0


def _candidates(row: Any) -> list[uuid.UUID]:
    """Who this event is about, most specific first, without duplicates."""
    event = (row.payload or {}).get("event") or {}
    if row.event_type == "TRANSFER":
        raw = list(event.get("transferred_from") or []) + list(event.get("transferred_to") or [])
    else:
        raw = [
            row.app_user_id,
            event.get("app_user_id"),
            event.get("original_app_user_id"),
            *(event.get("aliases") or []),
        ]
    seen: list[uuid.UUID] = []
    for value in raw:
        parsed = as_uuid(value)
        if parsed is not None and parsed not in seen:
            seen.append(parsed)
    return seen


def _users(db: Database, row: Any) -> list[uuid.UUID]:
    candidates = _candidates(row)
    if not candidates:
        return []
    with db.transaction(role=WORKER_ROLE) as conn:
        known = {r.id for r in conn.execute(KNOWN_USERS, {"ids": candidates})}
    if row.event_type == "TRANSFER":
        return [u for u in candidates if u in known]
    # One account per event: the first id we know.
    return next(([u] for u in candidates if u in known), [])


def _fail(db: Database, event_id: str, error: str, now: datetime, give_up: bool = True) -> None:
    with db.transaction(role=WORKER_ROLE) as conn:
        conn.execute(
            FAILED,
            {
                "provider": PROVIDER,
                "event_id": event_id,
                "error": error,
                "max": MAX_ATTEMPTS,
                "now": now,
                "give_up": give_up,
            },
        )


def _side_effects(conn: Any, user_id: uuid.UUID, row: Any, now: datetime) -> None:
    event = (row.payload or {}).get("event") or {}
    if row.event_type == "INITIAL_PURCHASE" and event.get("period_type") == "TRIAL":
        purchased_ms = event.get("purchased_at_ms")
        start = (
            datetime.fromtimestamp(int(purchased_ms) / 1000, tz=UTC)
            if purchased_ms is not None
            else row.event_at
        )
        entitlements.schedule_trial_reminder(conn, user_id, start)
    elif row.event_type == "BILLING_ISSUE":
        entitlements.schedule_billing_notice(conn, user_id, now)


def process_one(
    db: Database, source: SubscriberSource, event_id: str, now: datetime | None = None
) -> str:
    """Process one event: 'processed', 'retry', 'unknown_user' or 'skipped' (already done)."""
    now = now or datetime.now(UTC)
    with db.transaction(role=WORKER_ROLE) as conn:
        row = conn.execute(READ_EVENT, {"provider": PROVIDER, "event_id": event_id}).one()
    users = _users(db, row)
    if not users:
        if row.received_at < now - UNKNOWN_USER_KEEP:
            with db.transaction(role=WORKER_ROLE) as conn:
                conn.execute(
                    DONE,
                    {
                        "provider": PROVIDER,
                        "event_id": event_id,
                        "error": "unknown_user",
                        "now": now,
                    },
                )
        else:
            _fail(db, event_id, "unknown_user", now, give_up=False)
        return "unknown_user"

    states: dict[uuid.UUID, dict[str, Any]] = {}
    for user_id in users:
        try:
            states[user_id] = source.subscriber(str(user_id))
        except RevenueCatUnavailable as exc:
            logger.warning("revenuecat event %s: %s", event_id, exc)
            _fail(db, event_id, f"revenuecat: {exc}", now)
            return "retry"

    event = (row.payload or {}).get("event") or {}
    with db.transaction(role=WORKER_ROLE) as conn:
        locked = conn.execute(LOCK_EVENT, {"provider": PROVIDER, "event_id": event_id}).first()
        if locked is None:
            return "skipped"
        for user_id, state in states.items():
            derived = entitlements.derive(state, now, event)
            entitlements.write(conn, user_id, derived, row.event_at)
            _side_effects(conn, user_id, row, now)
        conn.execute(DONE, {"provider": PROVIDER, "event_id": event_id, "error": None, "now": now})
    logger.info(
        "revenuecat event %s (%s) applied to %d user(s)", event_id, row.event_type, len(states)
    )
    return "processed"


def process_pending(
    db: Database, source: SubscriberSource | None, now: datetime | None = None, batch: int = BATCH
) -> Outcome:
    """One pass over the pending RevenueCat events, oldest first."""
    outcome = Outcome()
    if source is None:  # no REVENUECAT_API_KEY: leave everything pending
        return outcome
    with db.transaction(role=WORKER_ROLE) as conn:
        params = {"provider": PROVIDER, "batch": batch, "now": now or datetime.now(UTC)}
        ids = [r.event_id for r in conn.execute(PENDING, params)]
    for event_id in ids:
        result = process_one(db, source, event_id, now)
        if result == "processed":
            outcome.processed += 1
        elif result == "skipped":
            outcome.skipped += 1
        else:
            outcome.retried += 1
    return outcome
