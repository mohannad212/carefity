"""
app/api/v1/training.py
======================

WHY THIS FILE EXISTS
--------------------
The training routes (prd/02 §5.10).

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
- **`PUT /v1/workouts/{id}`** creates or replaces a workout with its sets, like `PUT /meals`
  (`app/training/workouts.py`). Sending `ended_at` completes it: `exercise_progress` is updated
  in the same transaction, and `progress_updates` names any new personal record.
- **`GET /v1/workouts?cursor=`** (Q17), **`GET /v1/workouts/{id}`**, **`DELETE
  /v1/workouts/{id}`** (writes a sync tombstone).
- **`GET /v1/exercises/{id}/history?limit=10`** (Q15): the last working sets, newest first.
  **`GET /v1/exercise-progress`** (Q16): every `exercise_progress` row.
- **`GET /v1/exercise-media/fedb/{id}/{0|1}.jpg`**: an exercise's two demo frames (start and end
  position) from `content/media/exercises/`, named by its `media_key`. Public, like the
  catalogue text: the frames are public-domain (free-exercise-db, Unlicense) and an `<Image>`
  sends no header. The app crossfades the two as a simple loop.
- **`GET /v1/exercise-media/wger/{id}/{0|1}.jpg`**: the same for a `wger/<id>` key, two frames
  cut from a wger.de drawing (CC BY-SA 4.0, credited in `content/media/exercises/wger/`).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator
from sqlalchemy import Connection, text

from app.api.v1.auth import Strict
from app.api.v1.deps import CurrentUser, current_user, user_conn
from app.api.v1.params import ClientId
from app.core.problems import ERROR_RESPONSES, ApiError
from app.db.queries import training as q
from app.engine import service, swap
from app.training import workouts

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


MEDIA_DIR = Path(__file__).resolve().parents[3] / "content" / "media" / "exercises"
_MEDIA_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


@router.get("/exercise-media/{source}/{media_id}/{frame}.jpg", include_in_schema=False)
def exercise_media(
    source: Literal["fedb", "wger"], media_id: str, frame: Literal["0", "1"]
) -> Response:
    """One demo frame. The id is checked against a strict pattern, so it can't leave MEDIA_DIR.
    free-exercise-db frames sit directly in MEDIA_DIR; wger frames in MEDIA_DIR/wger."""
    folder = MEDIA_DIR / "wger" if source == "wger" else MEDIA_DIR
    path = folder / media_id / f"{frame}.jpg"
    if not _MEDIA_ID.match(media_id) or not path.is_file():
        raise ApiError("NOT_FOUND")
    return Response(
        path.read_bytes(),
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=604800"},
    )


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


class SwapIn(Strict):
    plan_exercise_id: uuid.UUID
    reason: Literal["equipment", "pain", "preference"]
    replacement_exercise_id: uuid.UUID | None = None


class SwapOut(BaseModel):
    plan_exercise: PlanExerciseOut


@router.post("/plans/active/swap-exercise", response_model=SwapOut)
def swap_exercise(
    body: SwapIn,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> SwapOut:
    """Pro: swap one exercise in the active plan; `403 PRO_REQUIRED` for free (prd/02 §5.10)."""
    swapped = swap.swap_exercise(
        conn, user.id, user.tier, body.plan_exercise_id, body.reason, body.replacement_exercise_id
    )
    plan = service.plan_out(conn, user.id, swapped.plan_id)
    assert plan is not None
    row = next(
        e for s in plan["sessions"] for e in s["exercises"] if e["id"] == body.plan_exercise_id
    )
    return SwapOut(plan_exercise=PlanExerciseOut(**row))


# ---- workouts ----


class SetIn(Strict):
    id: uuid.UUID
    exercise_id: uuid.UUID
    set_no: int = Field(ge=1, le=50)
    reps: int = Field(ge=0, le=200)
    load_kg: float | None = Field(default=None, ge=0, le=600)
    rir: int | None = Field(default=None, ge=0, le=10)
    is_warmup: bool = False
    # The set's label in the log. Omitted (an older app): "warmup" if `is_warmup`, else
    # "normal". Sent: it decides, and `is_warmup` follows it.
    set_type: Literal["normal", "warmup", "drop", "failure"] | None = None
    completed_at: AwareDatetime

    @model_validator(mode="after")
    def _type(self) -> SetIn:
        if self.set_type is None:
            self.set_type = "warmup" if self.is_warmup else "normal"
        self.is_warmup = self.set_type == "warmup"
        return self


class WorkoutIn(Strict):
    plan_session_id: uuid.UUID | None = None
    started_at: AwareDatetime
    ended_at: AwareDatetime | None = None
    timezone: str = Field(min_length=1, max_length=64)
    perceived_effort: int | None = Field(default=None, ge=1, le=10)
    notes: str | None = Field(default=None, max_length=1000)
    source: Literal["app", "healthkit", "health_connect"] = "app"
    row_version: int | None = Field(default=None, ge=1)
    sets: list[SetIn] = Field(default=[], max_length=200)

    @field_validator("timezone")
    @classmethod
    def _iana(cls, value: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("not an IANA time zone") from None
        return value

    @model_validator(mode="after")
    def _times(self) -> WorkoutIn:
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("ended_at is before started_at")
        if len({s.id for s in self.sets}) != len(self.sets):
            raise ValueError("set ids repeat")
        return self


class SetOut(BaseModel):
    id: uuid.UUID
    exercise_id: uuid.UUID
    set_no: int
    reps: int
    load_kg: float | None
    rir: int | None
    is_warmup: bool
    set_type: Literal["normal", "warmup", "drop", "failure"]
    completed_at: datetime


class WorkoutOut(BaseModel):
    id: uuid.UUID
    plan_session_id: uuid.UUID | None
    started_at: datetime
    ended_at: datetime | None
    local_date: date
    perceived_effort: int | None
    notes: str | None
    source: str
    created_at: datetime
    updated_at: datetime
    row_version: int
    sets: list[SetOut]


class ProgressUpdate(BaseModel):
    exercise_id: uuid.UUID
    new_best_e1rm_kg: float | None


class SavedWorkoutOut(BaseModel):
    workout: WorkoutOut
    progress_updates: list[ProgressUpdate]


class WorkoutPage(BaseModel):
    items: list[WorkoutOut]
    next_cursor: str | None


class HistorySet(BaseModel):
    completed_at: datetime
    reps: int
    load_kg: float | None
    rir: int | None


class HistoryOut(BaseModel):
    exercise_id: uuid.UUID
    sets: list[HistorySet]


class ProgressOut(BaseModel):
    exercise_id: uuid.UUID
    last_performed_at: datetime
    last_top_load_kg: float | None
    last_top_reps: int | None
    best_e1rm_kg: float | None
    sessions_count: int


class ProgressList(BaseModel):
    progress: list[ProgressOut]


def _workout_error(error: workouts.WorkoutError) -> ApiError:
    return ApiError(error.code, details=jsonable_encoder(error.details))


@router.put("/workouts/{id}", response_model=SavedWorkoutOut)
def put_workout(
    id: ClientId,  # noqa: A002 - the path's name
    body: WorkoutIn,
    response: Response,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> SavedWorkoutOut:
    data = workouts.WorkoutIn(
        **body.model_dump(exclude={"sets"}),
        sets=[workouts.SetIn(**s.model_dump()) for s in body.sets],
    )
    try:
        saved = workouts.put_workout(conn, user.id, id, data)
    except workouts.WorkoutError as error:
        raise _workout_error(error) from None
    response.status_code = 201 if saved.created else 200
    return SavedWorkoutOut(
        workout=WorkoutOut(**saved.workout),
        progress_updates=[ProgressUpdate(**u) for u in saved.progress_updates],
    )


@router.get("/workouts/{workout_id}", response_model=WorkoutOut)
def get_workout(
    workout_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> WorkoutOut:
    found = workouts.get_workout(conn, user.id, workout_id)
    if found is None:
        raise ApiError("NOT_FOUND", details={"workout_id": str(workout_id)})
    return WorkoutOut(**found)


@router.delete("/workouts/{workout_id}", status_code=204)
def delete_workout(
    workout_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    if not workouts.delete_workout(conn, user.id, workout_id):
        raise ApiError("NOT_FOUND", details={"workout_id": str(workout_id)})
    return Response(status_code=204)


def _encode(day: date, at: datetime) -> str:
    raw = json.dumps({"d": day.isoformat(), "t": at.isoformat()})
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode(cursor: str) -> tuple[date, datetime]:
    try:
        raw = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        return date.fromisoformat(raw["d"]), datetime.fromisoformat(raw["t"])
    except (ValueError, KeyError, TypeError, binascii.Error):
        raise ApiError(
            "VALIDATION_ERROR", details={"fields": [{"field": "cursor", "issue": "invalid"}]}
        ) from None


@router.get("/workouts", response_model=WorkoutPage)
def list_workouts(
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> WorkoutPage:
    rows = q.workout_history(conn, user.id, limit + 1, _decode(cursor) if cursor else None)
    page, more = rows[:limit], len(rows) > limit
    full = [workouts.get_workout(conn, user.id, r.id) for r in page]
    last = page[-1] if page else None
    return WorkoutPage(
        items=[WorkoutOut(**w) for w in full if w is not None],
        next_cursor=_encode(last.local_date, last.started_at) if more and last else None,
    )


@router.get("/exercises/{exercise_id}/history", response_model=HistoryOut)
def exercise_history(
    exercise_id: uuid.UUID,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> HistoryOut:
    rows = q.last_sets(conn, user.id, exercise_id, limit)
    return HistoryOut(
        exercise_id=exercise_id,
        sets=[
            HistorySet(
                completed_at=r.completed_at,
                reps=r.reps,
                load_kg=float(r.load_kg) if r.load_kg is not None else None,
                rir=r.rir,
            )
            for r in rows
        ],
    )


@router.get("/exercise-progress", response_model=ProgressList)
def exercise_progress(
    user: CurrentUser = Depends(current_user), conn: Connection = Depends(user_conn)
) -> ProgressList:
    rows = conn.execute(
        text("""SELECT exercise_id, last_performed_at, last_top_load_kg, last_top_reps,
                       best_e1rm_kg, sessions_count
                  FROM training.exercise_progress WHERE user_id = :u ORDER BY exercise_id"""),
        {"u": user.id},
    )
    return ProgressList(
        progress=[
            ProgressOut(
                exercise_id=r.exercise_id,
                last_performed_at=r.last_performed_at,
                last_top_load_kg=float(r.last_top_load_kg) if r.last_top_load_kg else None,
                last_top_reps=r.last_top_reps,
                best_e1rm_kg=float(r.best_e1rm_kg) if r.best_e1rm_kg is not None else None,
                sessions_count=r.sessions_count,
            )
            for r in rows
        ]
    )
