"""
app/core/sentry.py
==================

WHY THIS FILE EXISTS
--------------------
Errors on staging and production go to Sentry (prd/11 §7), but nothing personal may go with
them (PR-3, prd/12): no request bodies (passwords, meals, photos), no cookies, no auth headers,
no email addresses. Without `SENTRY_DSN` it does nothing, so development and the tests never
send anything.

HOW IT WORKS
------------
`init` turns Sentry on with `send_default_pii=False` and `scrub` as `before_send`, which drops
the request's body, cookies, query string and sensitive headers, and replaces the user with
their id only. The API and the inference service both call it at start-up.
"""

from __future__ import annotations

from typing import Any

from app.config import settings

SENSITIVE_HEADERS = {
    "authorization",
    "cookie",
    "x-reauth-token",
    "x-internal-auth",
    "idempotency-key",
}


def scrub(event: dict[str, Any], _hint: dict[str, Any] | None = None) -> dict[str, Any]:
    request = event.get("request")
    if isinstance(request, dict):
        for field in ("data", "cookies", "query_string", "env"):
            request.pop(field, None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            request["headers"] = {
                k: ("[removed]" if k.lower() in SENSITIVE_HEADERS else v)
                for k, v in headers.items()
            }
    user = event.get("user")
    if isinstance(user, dict):
        event["user"] = {"id": user["id"]} if "id" in user else {}
    return event


def init(component: str) -> bool:
    """Start Sentry for `component` (api, worker, inference); False when there's no DSN."""
    if not settings.sentry_dsn:
        return False
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.app_env,
        server_name=component,
        send_default_pii=False,
        max_request_body_size="never",
        before_send=scrub,  # type: ignore[arg-type]
        traces_sample_rate=settings.sentry_traces_sample_rate,
    )
    return True
