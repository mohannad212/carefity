"""
tests/billing/test_entitlements_unit.py
=======================================

prd/09 §4.2's state table, §12.2's property (the derived state always satisfies the
entitlement CHECK, and grace never comes with free), the webhook's secret check and event
parsing, and the RevenueCat client's retries (§4.2 step 2). No database.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.billing.entitlements import PAID_STATUSES, derive, parse_time
from app.billing.revenuecat import ATTEMPTS, RevenueCatClient, RevenueCatUnavailable
from app.billing.webhooks import authorized, parse_event
from app.core.problems import ApiError
from tests.billing.fixtures import event, never_subscribed, subscriber

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)


# ---- §4.2 step 3, row by row ----


def test_never_subscribed_is_free_none() -> None:
    d = derive(never_subscribed(), NOW)
    assert (d.tier, d.status, d.source, d.expires_at, d.will_renew) == (
        "free", "none", None, None, None)  # fmt: skip
    assert d.subscription is None


def test_a_trial_is_pro_trialing() -> None:
    d = derive(subscriber(expires=NOW + 3 * DAY, period_type="trial"), NOW)
    assert (d.tier, d.status, d.source, d.will_renew) == ("pro", "trialing", "app_store", True)
    assert d.expires_at == NOW + 3 * DAY
    assert d.subscription is not None and d.subscription["is_trial"] is True


def test_a_paid_period_is_pro_active() -> None:
    d = derive(subscriber(expires=NOW + 20 * DAY, store="play_store", product="pro:yearly"), NOW)
    assert (d.tier, d.status, d.source) == ("pro", "active", "play_store")
    assert d.subscription is not None
    assert d.subscription["billing_period"] == "year"
    assert d.subscription["provider"] == "play_store"


def test_unsubscribed_keeps_access_until_expiry_but_wont_renew() -> None:
    d = derive(subscriber(expires=NOW + 5 * DAY, unsubscribed=NOW - DAY), NOW)
    assert (d.tier, d.status, d.will_renew) == ("pro", "active", False)


def test_inside_the_grace_period_is_pro_grace_until_grace_ends() -> None:
    grace = NOW + 10 * DAY
    d = derive(subscriber(expires=NOW - DAY, grace=grace, billing_issue=NOW - DAY), NOW)
    assert (d.tier, d.status, d.expires_at, d.will_renew) == ("pro", "grace", grace, False)


def test_a_billing_issue_after_grace_is_free_billing_retry() -> None:
    d = derive(subscriber(expires=NOW - DAY, billing_issue=NOW - 2 * DAY), NOW)
    assert (d.tier, d.status) == ("free", "billing_retry")


def test_a_refund_is_free_refunded() -> None:
    d = derive(subscriber(expires=NOW - DAY, refunded=NOW - DAY), NOW)
    assert (d.tier, d.status, d.will_renew) == ("free", "refunded", False)


def test_a_customer_support_cancellation_counts_as_a_refund() -> None:
    cancel = event("CANCELLATION", "u", NOW, cancel_reason="CUSTOMER_SUPPORT")["event"]
    d = derive(subscriber(expires=NOW - DAY), NOW, cancel)
    assert (d.tier, d.status) == ("free", "refunded")


def test_otherwise_expired_is_free_expired() -> None:
    d = derive(subscriber(expires=NOW - DAY, unsubscribed=NOW - 10 * DAY), NOW)
    assert (d.tier, d.status) == ("free", "expired")
    assert d.subscription is not None and d.subscription["ended_at"] == NOW - DAY


def test_a_lifetime_promotional_grant_is_pro_with_no_expiry_and_no_subscription_row() -> None:
    d = derive(subscriber(expires=None, lifetime=True, store="promotional",
                          product="rc_promo_pro_lifetime"), NOW)  # fmt: skip
    assert (d.tier, d.status, d.source, d.expires_at) == ("pro", "active", "promo", None)
    assert d.subscription is None


def test_parse_time_accepts_z_and_rejects_rubbish() -> None:
    assert parse_time("2026-11-25T12:00:00Z") == NOW
    assert parse_time(None) is None and parse_time("soon") is None


# ---- §12.2: the property ----

moments = st.one_of(
    st.none(),
    st.integers(min_value=-60, max_value=60).map(lambda d: NOW + timedelta(days=d)),
)


@settings(max_examples=500, deadline=None)
@given(
    expires=moments,
    grace=moments,
    unsubscribed=moments,
    billing_issue=moments,
    refunded=moments,
    period_type=st.sampled_from(["normal", "trial", "intro"]),
    store=st.sampled_from(["app_store", "play_store", "promotional", "stripe"]),
    lifetime=st.booleans(),
    has_entitlement=st.booleans(),
)
def test_the_derived_state_always_satisfies_the_check(
    expires, grace, unsubscribed, billing_issue, refunded, period_type, store, lifetime,
    has_entitlement,
) -> None:  # fmt: skip
    state = (
        subscriber(expires=expires, grace=grace, unsubscribed=unsubscribed,
                   billing_issue=billing_issue, refunded=refunded, period_type=period_type,
                   store=store, lifetime=lifetime)  # fmt: skip
        if has_entitlement
        else never_subscribed()
    )
    d = derive(state, NOW)
    assert (d.tier == "pro") == (d.status in PAID_STATUSES)  # ck_entitlement__pro_iff_paid_status
    assert not (d.status == "grace" and d.tier == "free")
    if d.tier == "pro" and d.expires_at is not None:
        assert d.expires_at > NOW
    if d.status in ("billing_retry", "refunded"):
        assert d.will_renew is False


# ---- The webhook's secret and body ----


def test_the_secret_must_match_exactly_and_must_be_configured() -> None:
    assert authorized("s3cret-value", "s3cret-value")
    assert not authorized("s3cret-valuE", "s3cret-value")
    assert not authorized(None, "s3cret-value")
    assert not authorized("", "")  # no secret configured refuses everything
    assert not authorized("anything", "")


@pytest.mark.parametrize(
    "body",
    [None, [], {}, {"event": {}}, {"event": {"id": "x", "type": "RENEWAL"}},
     {"event": {"id": "x", "type": "RENEWAL", "event_timestamp_ms": "soon"}}],
)  # fmt: skip
def test_a_body_that_isnt_an_event_is_malformed(body) -> None:
    with pytest.raises(ApiError) as caught:
        parse_event(body)
    assert caught.value.code == "MALFORMED_REQUEST"


# ---- The REST client: 5 attempts with backoff on what's worth retrying ----


def _client(handler, sleeps: list[float]) -> RevenueCatClient:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return RevenueCatClient(http, "sk_test", "https://rc.test", 3.0, sleep=sleeps.append)


def test_the_client_sends_the_secret_key_and_returns_the_subscriber() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"subscriber": never_subscribed()})

    assert _client(handler, []).subscriber("a b/c") == never_subscribed()
    assert seen[0].headers["Authorization"] == "Bearer sk_test"
    assert seen[0].url.raw_path == b"/v1/subscribers/a%20b%2Fc"


def test_the_client_retries_server_errors_and_timeouts_then_succeeds() -> None:
    answers = iter([httpx.ConnectTimeout("slow"), httpx.Response(503), httpx.Response(429)])

    def handler(request: httpx.Request) -> httpx.Response:
        nxt = next(answers, None)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt or httpx.Response(200, json={"subscriber": never_subscribed()})

    sleeps: list[float] = []
    assert _client(handler, sleeps).subscriber("u") == never_subscribed()
    assert sleeps == [0.2, 0.4, 0.8]


def test_the_client_gives_up_after_five_attempts() -> None:
    sleeps: list[float] = []
    with pytest.raises(RevenueCatUnavailable):
        _client(lambda r: httpx.Response(500), sleeps).subscriber("u")
    assert len(sleeps) == ATTEMPTS - 1


def test_the_client_does_not_retry_a_wrong_key() -> None:
    sleeps: list[float] = []
    with pytest.raises(RevenueCatUnavailable, match="401"):
        _client(lambda r: httpx.Response(401), sleeps).subscriber("u")
    assert sleeps == []


# ---- The expiry backstop on every request (prd/01 §9.2, Q6) ----


def test_pro_lapses_an_hour_after_expiry_even_if_the_webhook_never_came() -> None:
    from app.api.v1.deps import _tier

    now = datetime.now(UTC)
    assert _tier("pro", None) == "pro"  # a lifetime grant
    assert _tier("pro", now - timedelta(minutes=50)) == "pro"  # inside the hour's slack
    assert _tier("pro", now - timedelta(hours=2)) == "free"
    assert _tier("free", now + DAY) == "free"
    assert _tier(None, None) == "free"  # no entitlement row
