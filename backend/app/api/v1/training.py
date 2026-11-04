"""
app/api/v1/training.py
======================

WHY THIS FILE EXISTS
--------------------
The training routes (prd/02 §5.10). The workout routes follow in M5 S6.

- **`GET /v1/exercises`** returns every active exercise, with an `ETag`. The app caches the
  catalogue and revalidates with `If-None-Match`, since it changes only when content is
  released (`scripts/seed_exercises.py`). Deactivated exercises are left out; plans that still
  name one get it from the plan itself.
- **`POST /v1/plans/generate`** `{reason}` → `202 {job_id, plan_id}`: a validated **draft**
  (`app/engine/service.py`). The starter plan is ready at once, so the job is already
  `succeeded`. Uses `plan_regen`; the first plan ever is free.
- **`GET /v1/plans/active`** (`ETag`, `If-None-Match`), **`GET /v1/plans/{id}`**: a plan with its
  sessions, exercises and targets.
- **`POST /v1/plans/{id}/activate`**: a draft, or a plan superseded in the last 7 days (undo).
  It supersedes the active plan and writes the plan's calorie target from today.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel
from sqlalchemy import Connection, text

from app.api.v1.auth import Strict
from app.api.v1.deps import CurrentUser, current_user, user_conn
from app.core.problems import ERROR_RESPONSES, ApiError
from app.engine import service

router = APIRouter(prefix="/v1", tags=["training"], responses=ERROR_RESPONSES)

EXERCISES = text("""
    SELECT id, slug, name, pattern, primary_muscle, secondary_muscles, equipment, mechanic,
           level, contraindicated_regions, is_bodyweight, progression_next, regression_prev,
           instructions, media_key, licence
      FROM training.exercise
     WHERE is_active
     ORDER BY slug
    """)


class ExerciseOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    pattern: str
    primary_muscle: str
    secondary_muscles: list[str]
    equipment: list[str]
    mechanic: Literal["compound", "isolation"]
    level: Literal["beginner", "intermediate", "advanced"]
    contraindicated_regions: list[str]
    is_bodyweight: bool
    progression_next: str | None
    regression_prev: str | None
    instructions: list[str]
    media_key: str | None
    licence: str


class ExercisesOut(BaseModel):
    exercises: list[ExerciseOut]


@router.get("/exercises", response_model=ExercisesOut)
def exercises(
    request: Request, response: Response, conn: Connection = Depends(user_conn)
) -> ExercisesOut | Response:
    rows = [
        ExerciseOut(
            id=r.id,
            slug=r.slug,
            name=r.name,
            pattern=r.pattern,
            primary_muscle=r.primary_muscle,
            secondary_muscles=list(r.secondary_muscles),
            equipment=list(r.equipment),
            mechanic=r.mechanic,
            level=r.level,
            contraindicated_regions=list(r.contraindicated_regions),
            is_bodyweight=r.is_bodyweight,
            progression_next=r.progression_next,
            regression_prev=r.regression_prev,
            instructions=r.instructions.split("\n"),
            media_key=r.media_key,
            licence=r.licence,
        )
        for r in conn.execute(EXERCISES)
    ]
    body = json.dumps([r.model_dump(mode="json") for r in rows], sort_keys=True).encode()
    etag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return ExercisesOut(exercises=rows)


# ---- plans ----


class GenerateIn(Strict):
    reason: Literal["onboarding", "user_request", "goal_changed"]


class GenerateOut(BaseModel):
    job_id: uuid.UUID
    plan_id: uuid.UUID


class PlanExerciseOut(BaseModel):
    id: uuid.UUID
    position: int
    exercise_id: uuid.UUID
    slug: str
    name: str
    sets: int
    rep_min: int
    rep_max: int
    target_rir: int | None
    rest_seconds: int | None
    load_kg_suggested: float | None
    notes: list[str]


class PlanSessionOut(BaseModel):
    id: uuid.UUID
    week_no: int
    day_no: int
    scheduled_on: str | None
    title: str
    is_deload: bool
    exercises: list[PlanExerciseOut]


class TemplateRef(BaseModel):
    slug: str
    version: int
    title: str | None


class PlanTargets(BaseModel):
    kcal: int
    protein_g: int
    carbs_g: int
    fat_g: int
    fibre_g: int
    method: str
    goal_used: str
    realistic_target_date: str | None
    notes: list[str]


class PlanWarning(BaseModel):
    code: str
    path: str
    detail: str


class PlanOut(BaseModel):
    id: uuid.UUID
    status: Literal["draft", "active", "superseded", "completed", "abandoned"]
    kind: Literal["starter", "personalised"]
    template: TemplateRef
    starts_on: str
    ends_on: str
    generated_by: str
    engine_version: str
    rationale: str | None
    targets: PlanTargets
    warnings: list[PlanWarning]
    supersedes_id: uuid.UUID | None
    created_at: str
    updated_at: str
    row_version: int
    sessions: list[PlanSessionOut]


@router.post("/plans/generate", status_code=202, response_model=GenerateOut)
def generate_plan(
    body: GenerateIn,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> GenerateOut:
    job_id, plan_id = service.generate_plan(conn, user.id, user.tier, body.reason)
    return GenerateOut(job_id=job_id, plan_id=plan_id)


@router.get("/plans/active", response_model=PlanOut)
def active_plan(
    request: Request,
    response: Response,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> PlanOut | Response:
    plan_id = service.active_plan_id(conn, user.id)
    plan = service.plan_out(conn, user.id, plan_id) if plan_id else None
    if plan is None:
        raise ApiError("NOT_FOUND", details={"resource": "active_plan"})
    out = PlanOut(**plan)
    body = json.dumps(jsonable_encoder(out), sort_keys=True).encode()
    etag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return out


@router.get("/plans/{plan_id}", response_model=PlanOut)
def get_plan(
    plan_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> PlanOut:
    plan = service.plan_out(conn, user.id, plan_id)
    if plan is None:
        raise ApiError("NOT_FOUND", details={"plan_id": str(plan_id)})
    return PlanOut(**plan)


@router.post("/plans/{plan_id}/activate", response_model=PlanOut)
def activate_plan(
    plan_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> PlanOut:
    service.activate_plan(conn, user.id, plan_id)
    plan = service.plan_out(conn, user.id, plan_id)
    assert plan is not None
    return PlanOut(**plan)
