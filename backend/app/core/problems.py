"""
app/core/problems.py
====================

WHY THIS FILE EXISTS
--------------------
Every error the `/v1` API returns has one shape (prd/02 §3.1), so the app can handle all of
them with one interceptor:

    {"error": {"code": "...", "message": "...", "details": {...}, "request_id": "..."}}

`code` is stable forever (the app switches on it), `message` is for humans and may change,
`details` has a fixed shape per code, and `request_id` is what the user quotes to support.
GP2's routes under `/api/v1` keep their own envelope (`app/core/errors.py`) until they're
replaced.

HOW IT WORKS
------------
- `ApiError` carries a catalogue code; the HTTP status comes from the catalogue (§3.2), so a
  code can never be sent with the wrong status.
- `install_problem_handlers` maps everything that can go wrong under `/v1` onto the envelope:
  `ApiError`, request validation (`VALIDATION_ERROR` with `details.fields`), a malformed body
  (`MALFORMED_REQUEST`), Starlette's 404 and 405, and any unexpected exception
  (`INTERNAL_ERROR`, logged with its traceback, never shown to the client).
"""

from __future__ import annotations

import json
import logging
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

# prd/02 §3.2: code -> HTTP status. Adding a code is additive; changing one is breaking (§9.1).
CATALOGUE: dict[str, int] = {
    "VALIDATION_ERROR": 422,
    "MALFORMED_REQUEST": 400,
    "UNAUTHORIZED": 401,
    "TOKEN_EXPIRED": 401,
    "FORBIDDEN": 403,
    "NOT_FOUND": 404,
    "METHOD_NOT_ALLOWED": 405,
    "VERSION_CONFLICT": 409,
    "PAYLOAD_TOO_LARGE": 413,
    "UNSUPPORTED_MEDIA_TYPE": 415,
    "UPGRADE_REQUIRED": 426,
    "RATE_LIMITED": 429,
    "INTERNAL_ERROR": 500,
    "SERVICE_UNAVAILABLE": 503,
    # Auth
    "INVALID_CREDENTIALS": 401,
    "TOO_MANY_ATTEMPTS": 429,
    "EMAIL_TAKEN": 409,
    "WEAK_PASSWORD": 422,
    "AGE_RESTRICTED": 403,
    "REFRESH_TOKEN_INVALID": 401,
    "REFRESH_TOKEN_REUSED": 401,
    "OAUTH_TOKEN_INVALID": 401,
    "ACCOUNT_LINK_REQUIRED": 409,
    "REAUTH_REQUIRED": 403,
    "ACCOUNT_DELETION_PENDING": 410,
    # Idempotency and ids
    "IDEMPOTENCY_KEY_REQUIRED": 400,
    "IDEMPOTENCY_KEY_REUSED": 422,
    "IDEMPOTENCY_IN_PROGRESS": 409,
    "INVALID_CLIENT_ID": 422,
    # Plans, consent, limits
    "PRO_REQUIRED": 403,
    "QUOTA_EXHAUSTED": 429,
    "CONSENT_REQUIRED": 403,
    "CONFIRMATION_REQUIRED": 409,
    # Recognition and nutrition
    "IMAGE_TOO_LARGE": 413,
    "IMAGE_BAD_FORMAT": 415,
    "IMAGE_TOO_SMALL": 422,
    "IMAGE_TOO_BLURRY": 422,
    "IMAGE_POOR_LIGHTING": 422,
    "NO_FOOD_DETECTED": 422,
    "INFERENCE_UNAVAILABLE": 503,
    "FOOD_NOT_FOUND": 404,
    "NUTRITION_SOURCE_UNAVAILABLE": 503,
    # Plans and body
    "PROFILE_REQUIRED": 409,
    "PLAN_NOT_ACTIVATABLE": 409,
    "PLAN_VALIDATION_FAILED": 422,
    "UNDO_NOT_AVAILABLE": 409,
    # Coach (M6)
    "COACH_BUSY": 409,
    "COACH_UNAVAILABLE": 503,
    "COACHING_PAUSED": 403,
    "MESSAGE_TOO_LONG": 422,
    "PROPOSAL_NOT_PENDING": 409,
    "ONBOARDING_COMPLETE": 409,
    "INBODY_ALREADY_CONFIRMED": 409,
    # Body check-ins (M7)
    "PHOTO_REJECTED": 422,
    "CHECKIN_INCOMPLETE": 409,
    "CHECKIN_NOT_CAPTURING": 409,
    # Billing (M8)
    "BILLING_PROVIDER_UNAVAILABLE": 503,
}

DEFAULT_MESSAGES: dict[str, str] = {
    "VALIDATION_ERROR": "Some fields need attention.",
    "MALFORMED_REQUEST": "The request body could not be read.",
    "UNAUTHORIZED": "Please sign in again.",
    "TOKEN_EXPIRED": "Your session needs refreshing.",
    "FORBIDDEN": "You can't do that.",
    "NOT_FOUND": "Not found.",
    "METHOD_NOT_ALLOWED": "That method isn't supported here.",
    "INTERNAL_ERROR": "Something went wrong on our side.",
    "SERVICE_UNAVAILABLE": "The service is temporarily unavailable.",
    "UPGRADE_REQUIRED": "Please update the app to continue.",
    "RATE_LIMITED": "Too many requests. Please slow down.",
    "IMAGE_TOO_LARGE": "The photo is too large.",
    "IMAGE_BAD_FORMAT": "Only JPEG and PNG photos are supported.",
    "IMAGE_TOO_SMALL": "The photo is too small.",
    "IMAGE_TOO_BLURRY": "The photo is too blurry. Hold the phone steady and try again.",
    "IMAGE_POOR_LIGHTING": "The photo is too dark or too bright. Try better light.",
    "NO_FOOD_DETECTED": "We couldn't see any food in this photo.",
    "INFERENCE_UNAVAILABLE": "Photo recognition is temporarily unavailable.",
    "FOOD_NOT_FOUND": "We couldn't find that food.",
    "PROFILE_REQUIRED": "We need a few details about you before building your plan.",
    "PLAN_NOT_ACTIVATABLE": "This plan can't be switched on any more.",
    "PLAN_VALIDATION_FAILED": "This plan doesn't pass our safety checks.",
    "UNDO_NOT_AVAILABLE": "These changes can't be undone any more.",
    "PHOTO_REJECTED": "This photo can't be used. Follow the hint and take it again.",
    "CHECKIN_INCOMPLETE": "This check-in still needs its other photos.",
    "CHECKIN_NOT_CAPTURING": "This check-in is finished; start a new one to add photos.",
    "BILLING_PROVIDER_UNAVAILABLE": "We couldn't check your subscription. It will update shortly.",
    "COACH_BUSY": "Your coach is still answering your last message.",
    "COACH_UNAVAILABLE": "Your coach is temporarily unavailable.",
    "COACHING_PAUSED": "Coaching is paused for now.",
    "MESSAGE_TOO_LONG": "That message is too long.",
    "PROPOSAL_NOT_PENDING": "This suggestion can't be accepted any more.",
    "ONBOARDING_COMPLETE": "You've already finished setting up. Your coach is in the Coach tab.",
    "INBODY_ALREADY_CONFIRMED": "This reading is already confirmed. Delete it to upload it again.",
    "NUTRITION_SOURCE_UNAVAILABLE": "Nutrition data is temporarily unavailable.",
}


class ProblemDetail(BaseModel):
    code: str
    message: str
    details: dict[str, Any]
    request_id: str | None


class Problem(BaseModel):
    """The error envelope, declared on every /v1 route so the app's types include it."""

    error: ProblemDetail


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    "4XX": {"model": Problem, "description": "An error with a stable code (prd/02 §3.2)"},
    "5XX": {"model": Problem, "description": "A server or dependency error"},
}


class ApiError(Exception):
    """An error with a catalogue code; raise it from any `/v1` handler or dependency."""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        if code not in CATALOGUE:
            raise ValueError(f"unknown error code {code!r}")
        super().__init__(code)
        self.code = code
        self.status = CATALOGUE[code]
        self.message = message or DEFAULT_MESSAGES.get(code, code.replace("_", " ").capitalize())
        self.details = details or {}
        self.headers = headers or {}


def current_request_id() -> str | None:
    value = structlog.contextvars.get_contextvars().get("request_id")
    return str(value) if value is not None else None


def problem_response(error: ApiError) -> JSONResponse:
    body = {
        "error": {
            "code": error.code,
            "message": error.message,
            "details": error.details,
            "request_id": current_request_id(),
        }
    }
    return JSONResponse(status_code=error.status, content=body, headers=error.headers)


def _field_name(location: tuple[Any, ...]) -> str:
    parts = [str(p) for p in location if p not in ("body", "query", "path", "header")]
    return ".".join(parts) or "body"


def install_problem_handlers(app: FastAPI) -> None:
    """Every error, on every path, gets the envelope (GP2's own shape retired in M5 S10)."""

    async def on_api_error(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ApiError)
        return problem_response(exc)

    async def on_validation(request: Request, exc: Exception) -> Any:
        assert isinstance(exc, RequestValidationError)
        errors = exc.errors()
        if any(e.get("type") == "json_invalid" for e in errors):
            return problem_response(ApiError("MALFORMED_REQUEST"))
        fields = [
            {"field": _field_name(tuple(e.get("loc", ()))), "issue": e.get("msg", "")}
            for e in errors
        ]
        return problem_response(ApiError("VALIDATION_ERROR", details={"fields": fields}))

    async def on_http(request: Request, exc: Exception) -> Any:
        assert isinstance(exc, StarletteHTTPException)
        code = {
            404: "NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
            401: "UNAUTHORIZED",
            403: "FORBIDDEN",
            413: "PAYLOAD_TOO_LARGE",
            415: "UNSUPPORTED_MEDIA_TYPE",
        }.get(exc.status_code, "INTERNAL_ERROR")
        return problem_response(ApiError(code))

    async def on_unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error on %s", request.url.path)
        return problem_response(ApiError("INTERNAL_ERROR"))

    app.add_exception_handler(ApiError, on_api_error)
    app.add_exception_handler(RequestValidationError, on_validation)
    app.add_exception_handler(StarletteHTTPException, on_http)
    app.add_exception_handler(Exception, on_unexpected)


def problem_json(code: str, **details: Any) -> bytes:
    """The envelope as bytes, for middleware that answers before routing."""
    error = ApiError(code, details=details or None)
    return json.dumps(
        {
            "error": {
                "code": error.code,
                "message": error.message,
                "details": error.details,
                "request_id": current_request_id(),
            }
        }
    ).encode()
