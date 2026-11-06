"""
app/api/v1/onboarding.py
========================

WHY THIS FILE EXISTS
--------------------
The routes for getting started after sign-up (prd/02 §5.4, prd/05 §9; M6 S6):

- **`GET /v1/onboarding`**: where the person is: the draft so far, what's still missing, the
  messages used out of 30, the screenings done and whether onboarding is complete. The app uses
  it to resume the chat or to pre-fill "Skip to the form".
- **`POST /v1/onboarding/messages`** (SSE or JSON, its own `Idempotency-Key`): the onboarding
  chat. The same loop as the coach's (`coach.run_message`) on the `ONBOARDING` channel: its own
  prompt and tool, epoch 0, the `onboarding_message` allowance, and a `profile_draft` event
  `{profile, missing}` each time the draft changes.
- **`POST /v1/onboarding/complete`**: the confirmed summary. `409 CONFIRMATION_REQUIRED`
  (`confirm_field: "screenings"`) until both questionnaires are in; then everything is written in
  one transaction and the first plan is asked for (`coach/onboarding.complete`).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Header, Request
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy import Connection

from app.api.v1.auth import Strict
from app.api.v1.coach import CoachMessageIn, CoachReplyOut, run_message
from app.api.v1.deps import CurrentUser, current_user, database, user_conn
from app.api.v1.profile import FoodExclusionIn, InjuryIn, ProfileIn
from app.coach import onboarding, service
from app.coach.tools.base import Toolbox
from app.config import settings
from app.core.problems import ERROR_RESPONSES, ApiError
from app.core.uuid7 import InvalidClientIdError, check_client_id
from app.db.session import Database

router = APIRouter(prefix="/v1", tags=["onboarding"], responses=ERROR_RESPONSES)


class OnboardingStatusOut(BaseModel):
    completed: bool
    draft: dict[str, Any]
    missing: list[str]
    user_messages: int
    max_user_messages: int
    screenings_done: list[str]


@router.get("/onboarding", response_model=OnboardingStatusOut)
def get_status(
    user: CurrentUser = Depends(current_user), conn: Connection = Depends(user_conn)
) -> OnboardingStatusOut:
    return OnboardingStatusOut(**onboarding.status(conn, user.id))


@router.post(
    "/onboarding/messages",
    response_model=CoachReplyOut,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
def send_message(
    body: CoachMessageIn,
    request: Request,
    user: CurrentUser = Depends(current_user),
    db: Database = Depends(database),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    accept: Annotated[str | None, Header()] = None,
) -> Any:
    toolbox: Toolbox = request.app.state.onboarding_tools
    return run_message(
        body, request, user, db, idempotency_key, accept, service.ONBOARDING, toolbox
    )


class OnboardingInjuryIn(InjuryIn):
    id: uuid.UUID  # made on the phone (uuid7), like every other client id
    source: Literal["onboarding"] = "onboarding"


class OnboardingExclusionIn(FoodExclusionIn):
    id: uuid.UUID


class FirstWeightIn(Strict):
    id: uuid.UUID
    weight_kg: float = Field(ge=25, le=350)
    measured_at: AwareDatetime
    timezone: str = Field(min_length=1, max_length=64)

    @field_validator("timezone")
    @classmethod
    def _iana(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("not an IANA time zone") from None
        return value


class OnboardingCompleteIn(Strict):
    profile: ProfileIn
    injuries: list[OnboardingInjuryIn] = Field(default=[], max_length=20)
    food_exclusions: list[OnboardingExclusionIn] = Field(default=[], max_length=50)
    weight: FirstWeightIn


class TargetsOut(BaseModel):
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float


class OnboardingCompleteOut(BaseModel):
    plan_job_id: uuid.UUID | None
    plan_id: uuid.UUID | None
    plan_problem: dict[str, Any] | None
    restrictions: list[str]
    targets: TargetsOut


@router.post("/onboarding/complete", status_code=201, response_model=OnboardingCompleteOut)
def complete(
    body: OnboardingCompleteIn,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> OnboardingCompleteOut:
    ids = [body.weight.id, *(i.id for i in body.injuries), *(e.id for e in body.food_exclusions)]
    for client_id in ids:
        try:
            check_client_id(client_id)
        except InvalidClientIdError:
            raise ApiError("INVALID_CLIENT_ID", details={"id": str(client_id)}) from None
    profile = body.profile.model_dump(exclude={"row_version"})
    out = onboarding.complete(
        conn,
        user.id,
        user.tier,
        profile=profile,
        injuries=[i.model_dump(exclude={"source", "resolved_on"}) for i in body.injuries],
        food_exclusions=[e.model_dump() for e in body.food_exclusions],
        weight=body.weight.model_dump(),
        now=datetime.now(UTC),
        app_env=settings.app_env,
    )
    return OnboardingCompleteOut(**out)
