"""
app/billing/revenuecat.py
=========================

WHY THIS FILE EXISTS
--------------------
RevenueCat is the one place that knows what each user has bought, across both stores (prd/09
G1). A webhook only says "something changed"; the server then asks RevenueCat for the
subscriber's current state and derives the entitlement from that (G3), so an event that
arrives late, twice or not at all can't leave a user with the wrong access.

HOW IT WORKS
------------
- `SubscriberSource` is the interface the processor, `/billing/refresh` and (S2) the nightly
  reconciliation use. `RevenueCatClient` is the real one: `GET /v1/subscribers/{app_user_id}`
  with the secret key, a 3-second timeout, and up to 5 attempts with exponential backoff
  (0.2 s doubling) on a timeout, a connection error, `429` or a `5xx` (09 §4.2 step 2).
- Anything else that isn't `200` (a `401` from a wrong key, a `404`) and running out of
  attempts both raise `RevenueCatUnavailable`, which callers turn into "try again later":
  the event stays pending, or `/billing/refresh` answers `503 BILLING_PROVIDER_UNAVAILABLE`.
- `from_settings()` is None without `REVENUECAT_API_KEY`, so a development machine with no
  RevenueCat project makes no calls at all.
- The secret key is never logged and never leaves the server (09 §11).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

ATTEMPTS = 5
FIRST_BACKOFF_S = 0.2
RETRY_STATUSES = {429, 500, 502, 503, 504}


class RevenueCatUnavailable(Exception):
    """RevenueCat couldn't answer; the caller retries later."""


class SubscriberSource(Protocol):
    def subscriber(self, app_user_id: str) -> dict[str, Any]:
        """The `subscriber` object for `app_user_id`; raises `RevenueCatUnavailable`."""
        ...


class RevenueCatClient:
    def __init__(
        self,
        http: httpx.Client,
        api_key: str,
        base_url: str = "https://api.revenuecat.com",
        timeout_s: float = 3.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = http
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_s
        self._sleep = sleep

    def subscriber(self, app_user_id: str) -> dict[str, Any]:
        url = f"{self._base_url}/v1/subscribers/{quote(app_user_id, safe='')}"
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        backoff = FIRST_BACKOFF_S
        for attempt in range(1, ATTEMPTS + 1):
            try:
                response = self._http.get(url, headers=headers, timeout=self._timeout)
            except httpx.HTTPError as exc:
                reason = type(exc).__name__
            else:
                if response.status_code == 200:
                    body = response.json()
                    subscriber = body.get("subscriber") if isinstance(body, dict) else None
                    if not isinstance(subscriber, dict):
                        raise RevenueCatUnavailable("no subscriber object in the answer")
                    return subscriber
                if response.status_code not in RETRY_STATUSES:
                    raise RevenueCatUnavailable(f"HTTP {response.status_code}")
                reason = f"HTTP {response.status_code}"
            logger.warning("revenuecat attempt %d/%d failed: %s", attempt, ATTEMPTS, reason)
            if attempt < ATTEMPTS:
                self._sleep(backoff)
                backoff *= 2
        raise RevenueCatUnavailable(f"gave up after {ATTEMPTS} attempts ({reason})")


def from_settings() -> RevenueCatClient | None:
    if not settings.revenuecat_api_key:
        return None
    return RevenueCatClient(
        httpx.Client(),
        settings.revenuecat_api_key,
        settings.revenuecat_api_url,
        settings.revenuecat_timeout_s,
    )
