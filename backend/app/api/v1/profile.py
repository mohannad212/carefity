"""
app/api/v1/profile.py
=====================

WHY THIS FILE EXISTS
--------------------
What the plan engine needs to know about a person (prd/02 §5.3, §5.11): their coaching
profile, their injuries, and their weight. Until the onboarding chat (M6), the app fills the
profile from a form (M5 decision 3).

- **`GET /v1/me/profile`**, **`PUT /v1/me/profile`**: the `coach.profile` row, replaced whole
  with `row_version` (none to create it). Changing goal, training days, equipment or location
  returns `plan_update_suggested: true`. `safety_restrictions` and `onboarding_completed_at`
  are never written here: screening and onboarding own them.
- **`GET /v1/me/injuries`**, **`PUT /v1/me/injuries/{id}`**, **`DELETE /v1/me/injuries/{id}`**:
  upserts by the phone's id. A write answers with the active plan's exercises the injury now
  affects (`affected_exercises[]`), so the app can explain the change.
- **`PUT /v1/weights/{id}`**, **`GET /v1/weights?from=&to=`**: weigh-ins (brought forward from
  M7, M5 decision 2) and the trend (prd/06 §3.6). A Health-app import carries `external_id`,
  so a retried import adds nothing. At most 400 days per read.
- **`GET /v1/screenings/{instrument}`**, **`POST /v1/me/screenings`** (M6 S6): the PAR-Q+ and
  eating-disorder forms in their exact wording, and the server's scoring (`coach/screening.py`);
  a positive eating-disorder screen restricts the profile in the same transaction.
- **`GET /v1/me/food-exclusions`**, **`PUT/DELETE /v1/me/food-exclusions/{id}`**: foods to
  avoid, upserted by the phone's id; one row per food.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query, Response
from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator
from sqlalchemy import Connection, text

from app.api.v1.auth import Strict
from app.api.v1.deps import CurrentUser, current_user, user_conn
from app.api.v1.params import ClientId
from app.coach import screening
from app.config import settings
from app.core.problems import ERROR_RESPONSES, ApiError
from app.engine.content import EQUIPMENT
from app.engine.core.trend import trend_series
from app.engine.service import active_plan_id

router = APIRouter(prefix="/v1", tags=["profile"], responses=ERROR_RESPONSES)

Goal = Literal["lose_fat", "build_muscle", "recomp", "get_fit", "maintain"]
Experience = Literal["none", "beginner", "intermediate", "advanced"]
Activity = Literal["sedentary", "light", "moderate", "active", "very_active"]
Location = Literal["gym", "home", "both"]
Region = Literal[
    "neck",
    "shoulder",
    "elbow",
    "wrist",
    "upper_back",
    "lower_back",
    "hip",
    "knee",
    "ankle",
    "other",
]
EquipmentName = Literal[
    "bands",
    "dumbbells",
    "kettlebell",
    "bench",
    "pull_up_bar",
    "barbell",
    "rack",
    "machines",
    "cables",
    "bike",
    "rower",
]
assert set(EquipmentName.__args__) == set(EQUIPMENT)  # type: ignore[attr-defined]

PLAN_FIELDS = ("goal", "training_days_per_week", "equipment", "training_location")
MAX_WEIGHT_DAYS = 400


# ---- profile ----


class ProfileIn(Strict):
    row_version: int | None = Field(default=None, ge=1)
    goal: Goal
    target_weight_kg: float | None = Field(default=None, ge=30, le=300)
    target_date: date | None = None
    experience: Experience
    training_days_per_week: int = Field(ge=1, le=7)
    training_weekdays: list[int] | None = None
    session_minutes: int = Field(ge=15, le=180)
    training_location: Location
    equipment: list[EquipmentName] = []
    activity_level: Activity
    diet_pattern: (
        Literal["omnivore", "vegetarian", "vegan", "pescatarian", "halal", "kosher", "other"] | None
    ) = None
    coaching_style: Literal["gentle", "balanced", "direct"] = "balanced"

    @model_validator(mode="after")
    def _weekdays(self) -> ProfileIn:
        if self.training_weekdays is not None:
            days = self.training_weekdays
            if len(set(days)) != len(days) or not all(1 <= d <= 7 for d in days):
                raise ValueError("training_weekdays must be distinct days 1 (Mon) to 7 (Sun)")
            if len(days) != self.training_days_per_week:
                raise ValueError("training_weekdays must list training_days_per_week days")
        if len(set(self.equipment)) != len(self.equipment):
            raise ValueError("equipment has duplicates")
        return self


class ProfileOut(BaseModel):
    goal: Goal
    target_weight_kg: float | None
    target_date: date | None
    experience: Experience
    training_days_per_week: int
    training_weekdays: list[int] | None
    session_minutes: int
    training_location: Location
    equipment: list[str]
    activity_level: Activity
    diet_pattern: str | None
    coaching_style: str
    onboarding_completed: bool
    updated_at: datetime
    row_version: int


class SavedProfileOut(BaseModel):
    profile: ProfileOut
    plan_update_suggested: bool


PROFILE_COLUMNS = """goal, target_weight_kg, target_date, experience, training_days_per_week,
    training_weekdays, session_minutes, training_location, equipment, activity_level,
    diet_pattern, coaching_style, onboarding_completed_at, updated_at, row_version"""
GET_PROFILE = text(f"SELECT {PROFILE_COLUMNS} FROM coach.profile WHERE user_id = :u")
INSERT_PROFILE = text(f"""
    INSERT INTO coach.profile (user_id, goal, target_weight_kg, target_date, experience,
        training_days_per_week, training_weekdays, session_minutes, training_location, equipment,
        activity_level, diet_pattern, coaching_style)
    VALUES (:u, :goal, :target_weight_kg, :target_date, :experience, :training_days_per_week,
        CAST(:training_weekdays AS smallint[]), :session_minutes, :training_location, :equipment,
        :activity_level, :diet_pattern, :coaching_style)
    ON CONFLICT (user_id) DO NOTHING
    RETURNING {PROFILE_COLUMNS}
    """)
UPDATE_PROFILE = text(f"""
    UPDATE coach.profile SET goal = :goal, target_weight_kg = :target_weight_kg,
        target_date = :target_date, experience = :experience,
        training_days_per_week = :training_days_per_week,
        training_weekdays = CAST(:training_weekdays AS smallint[]),
        session_minutes = :session_minutes, training_location = :training_location,
        equipment = :equipment, activity_level = :activity_level, diet_pattern = :diet_pattern,
        coaching_style = :coaching_style, row_version = row_version + 1
     WHERE user_id = :u AND row_version = :row_version
    RETURNING {PROFILE_COLUMNS}
    """)


def _profile_out(row) -> ProfileOut:  # type: ignore[no-untyped-def]
    return ProfileOut(
        goal=row.goal,
        target_weight_kg=float(row.target_weight_kg) if row.target_weight_kg is not None else None,
        target_date=row.target_date,
        experience=row.experience,
        training_days_per_week=row.training_days_per_week,
        training_weekdays=list(row.training_weekdays) if row.training_weekdays else None,
        session_minutes=row.session_minutes,
        training_location=row.training_location,
        equipment=list(row.equipment),
        activity_level=row.activity_level,
        diet_pattern=row.diet_pattern,
        coaching_style=row.coaching_style,
        onboarding_completed=row.onboarding_completed_at is not None,
        updated_at=row.updated_at,
        row_version=row.row_version,
    )


@router.get("/me/profile", response_model=ProfileOut)
def get_profile(
    user: CurrentUser = Depends(current_user), conn: Connection = Depends(user_conn)
) -> ProfileOut:
    row = conn.execute(GET_PROFILE, {"u": user.id}).one_or_none()
    if row is None:
        raise ApiError("NOT_FOUND", details={"resource": "profile"})
    return _profile_out(row)


@router.put("/me/profile", response_model=SavedProfileOut)
def put_profile(
    body: ProfileIn,
    response: Response,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> SavedProfileOut:
    current = conn.execute(GET_PROFILE, {"u": user.id}).one_or_none()
    params = {"u": user.id, **body.model_dump(exclude={"row_version"})}
    if body.row_version is None:
        row = None if current is not None else conn.execute(INSERT_PROFILE, params).one_or_none()
        if row is None:
            raise ApiError("VERSION_CONFLICT", details={"current": _current(current)})
        response.status_code = 201
        return SavedProfileOut(profile=_profile_out(row), plan_update_suggested=False)
    row = conn.execute(UPDATE_PROFILE, {**params, "row_version": body.row_version}).one_or_none()
    if row is None:
        raise ApiError("VERSION_CONFLICT", details={"current": _current(current)})
    assert current is not None
    changed = any(
        (sorted(getattr(current, f)) if f == "equipment" else getattr(current, f))
        != (sorted(params[f]) if f == "equipment" else params[f])
        for f in PLAN_FIELDS
    )
    return SavedProfileOut(profile=_profile_out(row), plan_update_suggested=changed)


def _current(row) -> dict | None:  # type: ignore[no-untyped-def,type-arg]
    return None if row is None else _profile_out(row).model_dump(mode="json")


# ---- injuries ----


class InjuryIn(Strict):
    body_region: Region
    side: Literal["left", "right", "both"] | None = None
    severity: Literal["mild", "moderate", "severe"]
    note: str | None = Field(default=None, max_length=500)
    started_on: date | None = None
    resolved_on: date | None = None
    source: Literal["onboarding", "coach_chat", "settings"] = "settings"

    @model_validator(mode="after")
    def _dates(self) -> InjuryIn:
        if self.started_on and self.resolved_on and self.resolved_on < self.started_on:
            raise ValueError("resolved_on is before started_on")
        return self


class InjuryOut(BaseModel):
    id: uuid.UUID
    body_region: str
    side: str | None
    severity: str
    note: str | None
    started_on: date | None
    resolved_on: date | None
    source: str
    updated_at: datetime


class AffectedExercise(BaseModel):
    plan_exercise_id: uuid.UUID
    exercise_id: uuid.UUID
    slug: str
    name: str
    effect: Literal["excluded", "loads_mild_injury"]


class SavedInjuryOut(BaseModel):
    injury: InjuryOut
    affected_exercises: list[AffectedExercise]


class InjuriesOut(BaseModel):
    injuries: list[InjuryOut]


INJURY_COLUMNS = (
    "id, body_region, side, severity, note, started_on, resolved_on, source, updated_at"
)
UPSERT_INJURY = text(f"""
    INSERT INTO coach.injury (user_id, id, body_region, side, severity, note, started_on,
                              resolved_on, source)
    VALUES (:u, :id, :body_region, :side, :severity, :note, :started_on, :resolved_on, :source)
    ON CONFLICT (user_id, id) DO UPDATE SET body_region = EXCLUDED.body_region,
        side = EXCLUDED.side, severity = EXCLUDED.severity, note = EXCLUDED.note,
        started_on = EXCLUDED.started_on, resolved_on = EXCLUDED.resolved_on,
        source = EXCLUDED.source
    RETURNING {INJURY_COLUMNS}, (xmax = 0) AS created
    """)
AFFECTED = text("""
    SELECT pe.id AS plan_exercise_id, e.id AS exercise_id, e.slug, e.name
      FROM training.plan_exercise pe
      JOIN training.plan_session s ON s.user_id = pe.user_id AND s.id = pe.plan_session_id
      JOIN training.exercise e ON e.id = pe.exercise_id
     WHERE pe.user_id = :u AND s.plan_id = :plan_id AND :region = ANY(e.contraindicated_regions)
       AND (s.scheduled_on IS NULL OR s.scheduled_on >= :today)
     ORDER BY s.scheduled_on, pe.position
    """)


@router.get("/me/injuries", response_model=InjuriesOut)
def list_injuries(
    user: CurrentUser = Depends(current_user), conn: Connection = Depends(user_conn)
) -> InjuriesOut:
    rows = conn.execute(
        text(f"""SELECT {INJURY_COLUMNS} FROM coach.injury WHERE user_id = :u
                 ORDER BY resolved_on IS NOT NULL, created_at"""),
        {"u": user.id},
    )
    return InjuriesOut(injuries=[InjuryOut(**r._mapping) for r in rows])


@router.put("/me/injuries/{id}", response_model=SavedInjuryOut)
def put_injury(
    id: ClientId,  # noqa: A002 - the path's name
    body: InjuryIn,
    response: Response,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> SavedInjuryOut:
    row = conn.execute(UPSERT_INJURY, {"u": user.id, "id": id, **body.model_dump()}).one()
    response.status_code = 201 if row.created else 200
    affected: list[AffectedExercise] = []
    plan_id = active_plan_id(conn, user.id)
    active = body.resolved_on is None or body.resolved_on > date.today()
    if plan_id is not None and active:
        effect: Literal["excluded", "loads_mild_injury"] = (
            "loads_mild_injury" if body.severity == "mild" else "excluded"
        )
        affected = [
            AffectedExercise(**r._mapping, effect=effect)
            for r in conn.execute(
                AFFECTED,
                {
                    "u": user.id,
                    "plan_id": plan_id,
                    "region": body.body_region,
                    "today": date.today(),
                },
            )
        ]
    fields = {k: v for k, v in row._mapping.items() if k != "created"}
    return SavedInjuryOut(injury=InjuryOut(**fields), affected_exercises=affected)


@router.delete("/me/injuries/{injury_id}", status_code=204)
def delete_injury(
    injury_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    deleted = conn.execute(
        text("DELETE FROM coach.injury WHERE user_id = :u AND id = :id"),
        {"u": user.id, "id": injury_id},
    ).rowcount
    if not deleted:
        raise ApiError("NOT_FOUND", details={"injury_id": str(injury_id)})
    return Response(status_code=204)


# ---- weights ----


class WeightIn(Strict):
    measured_at: AwareDatetime
    timezone: str = Field(min_length=1, max_length=64)
    weight_kg: float = Field(ge=25, le=350)
    source: Literal["manual", "healthkit", "health_connect"] = "manual"
    external_id: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("timezone")
    @classmethod
    def _iana(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("not an IANA time zone") from None
        return value


class WeightOut(BaseModel):
    id: uuid.UUID
    measured_at: datetime
    local_date: date
    weight_kg: float
    source: str
    external_id: str | None
    updated_at: datetime


class TrendPoint(BaseModel):
    local_date: date
    trend_weight_kg: float


class WeightsOut(BaseModel):
    entries: list[WeightOut]
    trend: list[TrendPoint]


WEIGHT_COLUMNS = "id, measured_at, local_date, weight_kg, source, external_id, updated_at"
UPSERT_WEIGHT = text(f"""
    INSERT INTO body.weight_entry (user_id, id, measured_at, local_date, weight_kg, source,
                                   external_id)
    VALUES (:u, :id, :measured_at, :local_date, :weight_kg, :source, :external_id)
    ON CONFLICT (user_id, id) DO UPDATE SET measured_at = EXCLUDED.measured_at,
        local_date = EXCLUDED.local_date, weight_kg = EXCLUDED.weight_kg,
        source = EXCLUDED.source, external_id = EXCLUDED.external_id
    RETURNING {WEIGHT_COLUMNS}, (xmax = 0) AS created
    """)
BY_EXTERNAL = text(f"""
    SELECT {WEIGHT_COLUMNS} FROM body.weight_entry
     WHERE user_id = :u AND source = :source AND external_id = :external_id
    """)


def _weight_out(row) -> WeightOut:  # type: ignore[no-untyped-def]
    return WeightOut(
        id=row.id,
        measured_at=row.measured_at,
        local_date=row.local_date,
        weight_kg=float(row.weight_kg),
        source=row.source,
        external_id=row.external_id,
        updated_at=row.updated_at,
    )


@router.put("/weights/{id}", response_model=WeightOut)
def put_weight(
    id: ClientId,  # noqa: A002 - the path's name
    body: WeightIn,
    response: Response,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> WeightOut:
    if body.external_id is not None:
        existing = conn.execute(
            BY_EXTERNAL, {"u": user.id, "source": body.source, "external_id": body.external_id}
        ).one_or_none()
        if existing is not None and existing.id != id:
            return _weight_out(existing)  # a retried import: nothing new
    local = body.measured_at.astimezone(ZoneInfo(body.timezone)).date()
    row = conn.execute(
        UPSERT_WEIGHT,
        {"u": user.id, "id": id, "local_date": local, **body.model_dump(exclude={"timezone"})},
    ).one()
    response.status_code = 201 if row.created else 200
    return _weight_out(row)


@router.get("/weights", response_model=WeightsOut)
def list_weights(
    from_: date | None = Query(default=None, alias="from"),
    to: date | None = None,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> WeightsOut:
    end = to or date.today() + timedelta(days=1)
    start = from_ or end - timedelta(days=90)
    if start > end or (end - start).days > MAX_WEIGHT_DAYS:
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "from", "issue": f"at most {MAX_WEIGHT_DAYS} days"}]},
        )
    rows = list(
        conn.execute(
            text(f"""SELECT {WEIGHT_COLUMNS} FROM body.weight_entry
                     WHERE user_id = :u AND local_date BETWEEN :start AND :end
                     ORDER BY measured_at"""),
            {"u": user.id, "start": start, "end": end},
        )
    )
    entries = [_weight_out(r) for r in rows]
    trend = trend_series([(e.local_date, e.weight_kg) for e in entries])
    return WeightsOut(
        entries=entries,
        trend=[TrendPoint(local_date=d, trend_weight_kg=round(kg, 2)) for d, kg in trend],
    )


# ---- screenings (prd/02 §5.3, 05 §9) ----


class ScreeningIn(Strict):
    instrument: Literal["parq_plus", "ed_screen"]
    instrument_version: str = Field(min_length=1, max_length=40)
    answers: dict[str, Any]


class ScreeningOut(BaseModel):
    result: Literal["clear", "restricted", "refer"]
    flags: list[str]
    restrictions: list[str]
    message: str
    resources_url: str | None


class ScreeningFormOut(BaseModel):
    instrument: str
    instrument_version: str
    title: str
    intro: str
    disclaimer: str
    questions: list[dict[str, str]]
    dev_unreviewed: bool


@router.get("/screenings/{instrument}", response_model=ScreeningFormOut)
def screening_form(
    instrument: Literal["parq_plus", "ed_screen"], user: CurrentUser = Depends(current_user)
) -> ScreeningFormOut:
    """The current version's exact wording, for the app's form (never shown in chat)."""
    form = screening.current(instrument, settings.app_env)
    assert form is not None
    return ScreeningFormOut(**form.public())


@router.post("/me/screenings", status_code=201, response_model=ScreeningOut)
def post_screening(
    body: ScreeningIn,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> ScreeningOut:
    form = screening.load(body.instrument, body.instrument_version, settings.app_env)
    if form is None:
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "instrument_version", "issue": "unknown version"}]},
        )
    scored = screening.record(conn, user.id, form, body.answers)
    return ScreeningOut(
        result=scored.result,  # type: ignore[arg-type]
        flags=list(scored.flags),
        restrictions=list(scored.restrictions),
        message=scored.message,
        resources_url=scored.resources_url,
    )


# ---- food exclusions (prd/02 §5.3) ----


class FoodExclusionIn(Strict):
    kind: Literal["allergy", "intolerance", "religious", "dislike"]
    item: str = Field(min_length=1, max_length=80)

    @field_validator("item")
    @classmethod
    def _item(cls, value: str) -> str:
        value = " ".join(value.split()).lower()
        if not value:
            raise ValueError("item is empty")
        return value


class FoodExclusionOut(BaseModel):
    id: uuid.UUID
    kind: str
    item: str
    created_at: datetime


class FoodExclusionsOut(BaseModel):
    food_exclusions: list[FoodExclusionOut]


UPSERT_EXCLUSION = text("""
    INSERT INTO coach.food_exclusion (user_id, id, kind, item) VALUES (:u, :id, :kind, :item)
    ON CONFLICT (user_id, id) DO UPDATE SET kind = EXCLUDED.kind, item = EXCLUDED.item
    RETURNING id, kind, item, created_at, (xmax = 0) AS created
    """)
SAME_EXCLUSION = text("""
    SELECT id FROM coach.food_exclusion
     WHERE user_id = :u AND kind = :kind AND item = :item AND id <> :id
    """)


@router.get("/me/food-exclusions", response_model=FoodExclusionsOut)
def list_food_exclusions(
    user: CurrentUser = Depends(current_user), conn: Connection = Depends(user_conn)
) -> FoodExclusionsOut:
    rows = conn.execute(
        text("""SELECT id, kind, item, created_at FROM coach.food_exclusion
                 WHERE user_id = :u ORDER BY created_at"""),
        {"u": user.id},
    )
    return FoodExclusionsOut(food_exclusions=[FoodExclusionOut(**r._mapping) for r in rows])


@router.put("/me/food-exclusions/{id}", response_model=FoodExclusionOut)
def put_food_exclusion(
    id: ClientId,  # noqa: A002 - the path's name
    body: FoodExclusionIn,
    response: Response,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> FoodExclusionOut:
    params = {"u": user.id, "id": id, **body.model_dump()}
    other = conn.execute(SAME_EXCLUSION, params).scalar_one_or_none()
    if other is not None:  # the same food under another id: one row per food (the UNIQUE)
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "item", "issue": f"already saved as {other}"}]},
        )
    row = conn.execute(UPSERT_EXCLUSION, params).one()
    response.status_code = 201 if row.created else 200
    return FoodExclusionOut(id=row.id, kind=row.kind, item=row.item, created_at=row.created_at)


@router.delete("/me/food-exclusions/{exclusion_id}", status_code=204)
def delete_food_exclusion(
    exclusion_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    conn: Connection = Depends(user_conn),
) -> Response:
    deleted = conn.execute(
        text("DELETE FROM coach.food_exclusion WHERE user_id = :u AND id = :id"),
        {"u": user.id, "id": exclusion_id},
    ).rowcount
    if not deleted:
        raise ApiError("NOT_FOUND", details={"exclusion_id": str(exclusion_id)})
    return Response(status_code=204)
