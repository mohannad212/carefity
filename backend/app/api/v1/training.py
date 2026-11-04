"""
app/api/v1/training.py
======================

WHY THIS FILE EXISTS
--------------------
The training routes (prd/02 §5.10). M5 S2 adds the exercise catalogue; the plan and workout
routes follow in S5 and S6.

- **`GET /v1/exercises`** returns every active exercise, with an `ETag`. The app caches the
  catalogue and revalidates with `If-None-Match`, since it changes only when content is
  released (`scripts/seed_exercises.py`). Deactivated exercises are left out; plans that still
  name one get it from the plan itself.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy import Connection, text

from app.api.v1.deps import user_conn
from app.core.problems import ERROR_RESPONSES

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
