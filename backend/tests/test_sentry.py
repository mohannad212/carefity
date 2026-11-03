"""Sentry gets no personal data (PR-3, prd/12): bodies, cookies and auth headers are dropped."""

from app.core import sentry
from app.core.sentry import scrub


def test_scrub_drops_bodies_cookies_and_secrets():
    event = {
        "request": {
            "url": "https://api/v1/auth/login", "method": "POST",
            "data": {"email": "sam@example.com", "password": "hunter2"},
            "cookies": {"session": "x"}, "query_string": "email=sam@example.com",
            "headers": {"Authorization": "Bearer abc", "X-Internal-Auth": "s", "User-Agent": "app"},
        },
        "user": {"id": "u-1", "email": "sam@example.com", "ip_address": "1.2.3.4"},
    }  # fmt: skip
    cleaned = scrub(event)
    text = repr(cleaned)
    for secret in ("hunter2", "sam@example.com", "Bearer abc", "1.2.3.4", "session"):
        assert secret not in text
    assert cleaned["request"]["headers"]["User-Agent"] == "app"
    assert cleaned["user"] == {"id": "u-1"}


def test_without_a_dsn_nothing_starts():
    assert sentry.init("api") is False
