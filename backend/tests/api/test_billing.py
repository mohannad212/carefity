"""
tests/api/test_billing.py
=========================

M8 S1 on Postgres (prd/09 §4, §12.1; prd/02 §5.13): RevenueCat events go through the real
webhook route and inbox, then the real processor with a stubbed REST client, and must end in
prd/09 §4.2's state. Includes duplicate and out-of-order delivery, a transfer, a refund, an
unknown user, RevenueCat being down, the notifications the events schedule, and
`POST /v1/billing/refresh`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.billing import processor
from app.config import settings
from app.db.session import WORKER_ROLE, Database
from tests.api.test_auth import _auth, _register
from tests.billing.fixtures import StubRevenueCat, event, subscriber

SECRET = "whsec-test-0123456789abcdef"
DAY = timedelta(days=1)


@pytest.fixture
def billing(app, client, api_database, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(settings, "revenuecat_webhook_secret", SECRET)
    stub = StubRevenueCat()
    app.state.revenuecat = stub
    worker = Database(api_database.engine, WORKER_ROLE)
    return client, stub, worker


def _user(client, email: str = "pro@example.com") -> tuple[uuid.UUID, dict]:  # type: ignore[no-untyped-def]
    session = _register(client, email).json()
    return uuid.UUID(session["user_id"]), _auth(session["access_token"])


def _post(client, body, secret: str | None = SECRET):  # type: ignore[no-untyped-def]
    headers = {} if secret is None else {"Authorization": secret}
    return client.post("/v1/webhooks/revenuecat", json=body, headers=headers)


def _entitlement(worker: Database, user_id: uuid.UUID):  # type: ignore[no-untyped-def]
    with worker.transaction() as conn:
        return conn.execute(
            text("""SELECT tier, status, source, expires_at, will_renew, last_event_at
                      FROM billing.entitlement WHERE user_id = :u"""),
            {"u": user_id},
        ).one()


def _events(worker: Database):  # type: ignore[no-untyped-def]
    with worker.transaction() as conn:
        return conn.execute(
            text("""SELECT event_id, event_type, processed_at, attempts, last_error,
                           next_attempt_at FROM billing.provider_event ORDER BY received_at""")
        ).all()


def _notifications(worker: Database, user_id: uuid.UUID, key: str):  # type: ignore[no-untyped-def]
    with worker.transaction() as conn:
        return conn.execute(
            text("""SELECT category, scheduled_for, local_date, status FROM ops.notification
                     WHERE user_id = :u AND template_key = :k ORDER BY scheduled_for"""),
            {"u": user_id, "k": key},
        ).all()


@pytest.fixture(autouse=True)
def _empty_inbox(api_database):  # type: ignore[no-untyped-def]
    with api_database.engine.begin() as conn:
        conn.execute(text("DELETE FROM billing.provider_event"))
        conn.execute(text("DELETE FROM billing.subscription"))


# ---- The webhook route and the inbox (§4.1) ----


def test_the_webhook_refuses_a_missing_or_wrong_secret(billing) -> None:  # type: ignore[no-untyped-def]
    client, _, worker = billing
    body = event("RENEWAL", uuid.uuid4(), datetime.now(UTC))
    assert _post(client, body, secret=None).status_code == 401
    assert _post(client, body, secret="Bearer guess").status_code == 401
    assert _events(worker) == []


def test_with_no_secret_configured_every_request_is_refused(billing, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, _, worker = billing
    monkeypatch.setattr(settings, "revenuecat_webhook_secret", "")
    assert _post(client, event("RENEWAL", None, datetime.now(UTC)), secret="").status_code == 401
    assert _events(worker) == []


def test_a_redelivered_event_is_stored_once(billing) -> None:  # type: ignore[no-untyped-def]
    client, _, worker = billing
    body = event("RENEWAL", uuid.uuid4(), datetime.now(UTC), event_id="evt-dup")
    first, again = _post(client, body), _post(client, body)
    assert (first.status_code, again.status_code) == (200, 200)
    assert first.json() == {"received": True}
    assert [r.event_id for r in _events(worker)] == ["evt-dup"]


def test_a_body_that_isnt_an_event_is_400(billing) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = billing
    response = client.post(
        "/v1/webhooks/revenuecat", content=b"not json", headers={"Authorization": SECRET}
    )
    assert response.status_code == 400
    assert _post(client, {"event": {"type": "RENEWAL"}}).status_code == 400


def test_test_events_and_production_sandbox_events_are_kept_but_ignored(  # type: ignore[no-untyped-def]
    billing, monkeypatch
) -> None:
    client, stub, worker = billing
    user_id, _ = _user(client)
    now = datetime.now(UTC)
    assert _post(client, event("TEST", user_id, now, event_id="evt-test")).status_code == 200
    monkeypatch.setattr(settings, "app_env", "production")
    assert _post(client, event("RENEWAL", user_id, now, event_id="evt-sbx")).status_code == 200
    rows = {r.event_id: r for r in _events(worker)}
    assert rows["evt-test"].processed_at and rows["evt-test"].last_error == "ignored: sandbox/test"
    assert rows["evt-sbx"].processed_at and rows["evt-sbx"].last_error == "ignored: sandbox/test"
    assert processor.process_pending(worker, stub).processed == 0
    assert stub.calls == []
    assert _entitlement(worker, user_id).tier == "free"


# ---- The processor (§4.2) ----


def test_a_trial_purchase_makes_the_user_pro_and_schedules_the_day_5_reminder(billing) -> None:  # type: ignore[no-untyped-def]
    client, stub, worker = billing
    user_id, _ = _user(client)  # registered in America/Chicago
    start = datetime(2026, 11, 25, 18, 30, tzinfo=UTC)  # 12:30 in Chicago
    stub.states[str(user_id)] = subscriber(
        expires=start + 7 * DAY, period_type="trial", purchased=start, transaction="tx-trial"
    )
    body = event("INITIAL_PURCHASE", user_id, start, period_type="TRIAL",
                 purchased_at_ms=int(start.timestamp() * 1000))  # fmt: skip
    assert _post(client, body).status_code == 200

    outcome = processor.process_pending(worker, stub, now=start + timedelta(seconds=2))
    assert (outcome.processed, outcome.retried) == (1, 0)
    ent = _entitlement(worker, user_id)
    assert (ent.tier, ent.status, ent.source, ent.will_renew) == (
        "pro", "trialing", "app_store", True)  # fmt: skip
    assert ent.expires_at == start + 7 * DAY and ent.last_event_at == start
    with worker.transaction() as conn:
        sub = conn.execute(text("""SELECT user_id, provider, provider_subscription_id, product_id,
                           billing_period, status, is_trial FROM billing.subscription""")).one()
    assert tuple(sub) == (user_id, "app_store", "tx-trial", "pro_monthly", "month", "trialing",
                          True)  # fmt: skip
    # Trial day 5 is 29 November in Chicago; 10:00 CST is 16:00 UTC.
    [reminder] = _notifications(worker, user_id, "trial_ending")
    assert reminder.category == "trial" and reminder.status == "scheduled"
    assert reminder.scheduled_for == datetime(2026, 11, 29, 16, 0, tzinfo=UTC)
    assert str(reminder.local_date) == "2026-11-29"
    assert all(r.processed_at is not None and r.last_error is None for r in _events(worker))


def test_each_lifecycle_event_ends_in_the_state_revenuecat_reports(billing) -> None:  # type: ignore[no-untyped-def]
    client, stub, worker = billing
    user_id, _ = _user(client)
    t = datetime(2026, 11, 1, tzinfo=UTC)
    key = str(user_id)
    steps = [
        ("INITIAL_PURCHASE", subscriber(expires=t + 7 * DAY, period_type="trial", purchased=t),
         ("pro", "trialing", True)),
        ("RENEWAL", subscriber(expires=t + 37 * DAY, purchased=t), ("pro", "active", True)),
        ("CANCELLATION", subscriber(expires=t + 37 * DAY, purchased=t, unsubscribed=t + 8 * DAY),
         ("pro", "active", False)),
        ("UNCANCELLATION", subscriber(expires=t + 37 * DAY, purchased=t), ("pro", "active", True)),
        ("PRODUCT_CHANGE", subscriber(expires=t + 37 * DAY, purchased=t), ("pro", "active", True)),
        ("BILLING_ISSUE", subscriber(expires=t + 37 * DAY, purchased=t, billing_issue=t + 37 * DAY,
                                     grace=t + 53 * DAY), ("pro", "grace", False)),
        ("EXPIRATION", subscriber(expires=t + 37 * DAY, purchased=t, billing_issue=t + 37 * DAY),
         ("free", "billing_retry", False)),
    ]  # fmt: skip
    for i, (kind, state, expected) in enumerate(steps):
        at = t + (i + 1) * DAY if kind != "EXPIRATION" else t + 60 * DAY
        if kind == "BILLING_ISSUE":
            at = t + 38 * DAY
        stub.states[key] = state
        assert _post(client, event(kind, user_id, at)).status_code == 200
        processor.process_pending(worker, stub, now=at + timedelta(seconds=1))
        ent = _entitlement(worker, user_id)
        assert (ent.tier, ent.status, ent.will_renew) == expected, kind
    # The billing issue scheduled one notice; data is never deleted on expiry.
    assert len(_notifications(worker, user_id, "billing_issue")) == 1


def test_an_old_event_never_overwrites_a_newer_one(billing) -> None:  # type: ignore[no-untyped-def]
    client, stub, worker = billing
    user_id, _ = _user(client)
    t = datetime(2026, 11, 1, tzinfo=UTC)
    key = str(user_id)
    # The expiry (newer) arrives and is processed first...
    stub.states[key] = subscriber(expires=t + 30 * DAY, purchased=t)
    _post(client, event("EXPIRATION", user_id, t + 31 * DAY, event_id="evt-new"))
    processor.process_pending(worker, stub, now=t + 31 * DAY)
    assert _entitlement(worker, user_id).status == "expired"
    # ...then a delayed renewal from before it, while RevenueCat briefly answers stale state.
    stub.states[key] = subscriber(expires=t + 60 * DAY, purchased=t)
    _post(client, event("RENEWAL", user_id, t + 29 * DAY, event_id="evt-old"))
    processor.process_pending(worker, stub, now=t + 31 * DAY)
    ent = _entitlement(worker, user_id)
    assert (ent.status, ent.last_event_at) == ("expired", t + 31 * DAY)
    assert all(r.processed_at is not None for r in _events(worker))


def test_a_refund_ends_pro_at_once(billing) -> None:  # type: ignore[no-untyped-def]
    client, stub, worker = billing
    user_id, _ = _user(client)
    t = datetime(2026, 11, 1, tzinfo=UTC)
    stub.states[str(user_id)] = subscriber(expires=t + 30 * DAY, purchased=t)
    _post(client, event("INITIAL_PURCHASE", user_id, t))
    processor.process_pending(worker, stub, now=t)
    assert _entitlement(worker, user_id).tier == "pro"
    stub.states[str(user_id)] = subscriber(expires=t + 2 * DAY, purchased=t, refunded=t + 2 * DAY)
    _post(client, event("CANCELLATION", user_id, t + 2 * DAY, cancel_reason="CUSTOMER_SUPPORT"))
    processor.process_pending(worker, stub, now=t + 2 * DAY + timedelta(minutes=1))
    ent = _entitlement(worker, user_id)
    assert (ent.tier, ent.status, ent.will_renew) == ("free", "refunded", False)


def test_a_transfer_recomputes_both_users_and_moves_the_subscription(billing) -> None:  # type: ignore[no-untyped-def]
    client, stub, worker = billing
    old_id, _ = _user(client, "old@example.com")
    new_id, _ = _user(client, "new@example.com")
    t = datetime(2026, 11, 1, tzinfo=UTC)
    stub.states[str(old_id)] = subscriber(expires=t + 30 * DAY, purchased=t, transaction="tx-1")
    _post(client, event("INITIAL_PURCHASE", old_id, t))
    processor.process_pending(worker, stub, now=t)
    assert _entitlement(worker, old_id).tier == "pro"

    # The same Apple ID restores on the new account: RevenueCat moves the purchase.
    stub.states[str(new_id)] = stub.states.pop(str(old_id))
    transfer = event("TRANSFER", new_id, t + DAY, transferred_from=[str(old_id)],
                     transferred_to=[str(new_id)])  # fmt: skip
    _post(client, transfer)
    processor.process_pending(worker, stub, now=t + DAY)
    assert (_entitlement(worker, old_id).tier, _entitlement(worker, new_id).tier) == ("free", "pro")
    assert sorted(stub.calls[-2:]) == sorted([str(old_id), str(new_id)])
    with worker.transaction() as conn:
        owners = conn.execute(text("SELECT user_id FROM billing.subscription")).scalars().all()
    assert owners == [new_id]


def test_an_unknown_user_waits_with_backoff_then_is_given_up_after_7_days(billing) -> None:  # type: ignore[no-untyped-def]
    client, stub, worker = billing
    stranger = uuid.uuid4()
    _post(client, event("INITIAL_PURCHASE", stranger, datetime.now(UTC), event_id="evt-who"))
    now = datetime.now(UTC)
    assert processor.process_pending(worker, stub, now=now).retried == 1
    [row] = _events(worker)
    assert (row.processed_at, row.attempts, row.last_error) == (None, 1, "unknown_user")
    assert row.next_attempt_at > now
    # Not due yet: the next pass leaves it alone.
    assert processor.process_pending(worker, stub, now=now + timedelta(seconds=1)).retried == 0
    # Retries well past 20 attempts don't give it up early...
    for _ in range(25):
        processor.process_one(worker, stub, "evt-who", now=now + DAY)
    assert _events(worker)[0].processed_at is None
    # ...but after 7 days it is.
    processor.process_one(worker, stub, "evt-who", now=now + 8 * DAY)
    [row] = _events(worker)
    assert row.processed_at is not None and row.last_error == "unknown_user"
    assert stub.calls == []  # never asked RevenueCat about someone we don't know


def test_while_revenuecat_is_down_events_wait_and_are_given_up_after_20_attempts(billing) -> None:  # type: ignore[no-untyped-def]
    client, stub, worker = billing
    user_id, _ = _user(client)
    stub.down = True
    _post(client, event("RENEWAL", user_id, datetime.now(UTC), event_id="evt-down"))
    now = datetime.now(UTC)
    assert processor.process_pending(worker, stub, now=now).retried == 1
    first = _events(worker)[0]
    assert first.attempts == 1 and first.last_error.startswith("revenuecat:")
    assert first.processed_at is None
    for _ in range(processor.MAX_ATTEMPTS - 1):
        processor.process_one(worker, stub, "evt-down", now=now)
    [row] = _events(worker)
    assert row.attempts == processor.MAX_ATTEMPTS and row.processed_at is not None
    assert _entitlement(worker, user_id).tier == "free"


def test_without_a_revenuecat_key_the_processor_leaves_events_pending(billing) -> None:  # type: ignore[no-untyped-def]
    client, _, worker = billing
    user_id, _ = _user(client)
    _post(client, event("RENEWAL", user_id, datetime.now(UTC)))
    assert processor.process_pending(worker, None).processed == 0
    assert _events(worker)[0].processed_at is None


def test_billing_notices_are_at_most_one_every_3_days(billing) -> None:  # type: ignore[no-untyped-def]
    client, stub, worker = billing
    user_id, _ = _user(client)
    t = datetime(2026, 11, 1, tzinfo=UTC)
    stub.states[str(user_id)] = subscriber(expires=t + 30 * DAY, purchased=t, billing_issue=t)
    for offset in (0, 1, 2, 4):
        at = t + offset * DAY
        _post(client, event("BILLING_ISSUE", user_id, at))
        processor.process_pending(worker, stub, now=at)
    sent = _notifications(worker, user_id, "billing_issue")
    assert [r.scheduled_for for r in sent] == [t, t + 4 * DAY]


# ---- POST /v1/billing/refresh (prd/02 §5.13) ----


def test_refresh_makes_a_buyer_pro_at_once(billing) -> None:  # type: ignore[no-untyped-def]
    client, stub, worker = billing
    user_id, headers = _user(client)
    assert client.get("/v1/me", headers=headers).json()["entitlement"]["tier"] == "free"
    now = datetime.now(UTC)
    stub.states[str(user_id)] = subscriber(expires=now + 30 * DAY, purchased=now)

    response = client.post("/v1/billing/refresh", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["entitlement"] | {"expires_at": None} == {
        "tier": "pro", "status": "active", "source": "app_store", "expires_at": None,
        "will_renew": True}  # fmt: skip
    # The cache was cleared: /me (and every Pro gate) sees it straight away.
    assert client.get("/v1/me", headers=headers).json()["entitlement"]["tier"] == "pro"
    # The webhook, not the refresh, writes the store subscription.
    with worker.transaction() as conn:
        assert conn.execute(text("SELECT count(*) FROM billing.subscription")).scalar() == 0


def test_refresh_without_revenuecat_is_503_and_changes_nothing(billing, app) -> None:  # type: ignore[no-untyped-def]
    client, stub, worker = billing
    user_id, headers = _user(client)
    stub.down = True
    response = client.post("/v1/billing/refresh", headers=headers)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "BILLING_PROVIDER_UNAVAILABLE"
    app.state.revenuecat = None  # no key configured
    assert client.post("/v1/billing/refresh", headers=headers).status_code == 503
    assert _entitlement(worker, user_id).tier == "free"


def test_refresh_is_limited_to_10_an_hour(billing) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = billing
    _, headers = _user(client)
    codes = [client.post("/v1/billing/refresh", headers=headers).status_code for _ in range(11)]
    assert codes[:10] == [200] * 10 and codes[10] == 429


def test_refresh_needs_a_signed_in_user(billing) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = billing
    assert client.post("/v1/billing/refresh").status_code == 401
