"""
app/api/v1/recognitions.py
==========================

WHY THIS FILE EXISTS
--------------------
`POST /v1/recognitions` (prd/02 §5.5): a food photo in, the foods on the plate out, each with
candidates, a suggested food, a portion range and whether the user must confirm it. Nothing is
logged as a meal; the app saves the meal afterwards with each item's `recognition_id`.

HOW IT WORKS
------------
Multipart parts: `image` (JPEG or PNG, ≤ 10 MB), `capture` (JSON with at least the phone's
`photo_id`), and the optional `depth` and `depth_confidence`. Depth isn't used yet (prd/04's
depth tiers come later), so a request that sends it gets `depth_source: "monocular"` and
`warnings: ["depth_ignored"]`, never an error. The work is `app/recognition/service.py`.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from pydantic import BaseModel, ConfigDict, ValidationError

from app.api.v1.deps import CurrentUser, current_user, database
from app.core.problems import ERROR_RESPONSES, ApiError
from app.db.session import Database
from app.recognition.inference_client import InferenceUnavailable
from app.recognition.service import RecognitionError, recognise

router = APIRouter(prefix="/v1", tags=["recognition"], responses=ERROR_RESPONSES)


class CaptureIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    photo_id: uuid.UUID


class Candidate(BaseModel):
    label: str
    display_name: str
    confidence: float
    source: str


class Suggested(BaseModel):
    food_id: str
    display_name: str
    cooking_method: str


class LlmSuggestion(BaseModel):
    display_name: str
    food_id: str | None
    source: str
    certainty: str
    search_terms: list[str]


class Portion(BaseModel):
    point_g: float
    min_g: float
    max_g: float
    method: str


class RecognitionItem(BaseModel):
    recognition_id: str
    segment_no: int
    bbox: list[float]
    candidates: list[Candidate]
    llm_suggestion: LlmSuggestion | None
    suggested: Suggested | None
    needs_confirmation: bool
    portion: Portion
    cooking_methods: list[str]


class Fallback(BaseModel):
    used: bool
    skipped_reason: str | None


class Usage(BaseModel):
    feature: str
    used: int
    limit: int | None
    bonus: int


class RecognitionOut(BaseModel):
    photo_id: str
    depth_source: str
    warnings: list[str]
    items: list[RecognitionItem]
    fallback: Fallback
    usage: Usage


@router.post("/recognitions", response_model=RecognitionOut)
async def create_recognition(
    request: Request,
    image: UploadFile = File(...),
    capture: str = Form(...),
    depth: UploadFile | None = File(default=None),
    depth_confidence: UploadFile | None = File(default=None),
    user: CurrentUser = Depends(current_user),
    db: Database = Depends(database),
) -> Any:
    from starlette.concurrency import run_in_threadpool

    try:
        parsed = CaptureIn.model_validate(json.loads(capture))
    except (ValueError, ValidationError):
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "capture", "issue": "JSON with a photo_id"}]},
        ) from None
    raw = await image.read()
    state = request.app.state
    try:
        return await run_in_threadpool(
            recognise, db, state.storage, state.inference, state.fallback, user.id, user.tier,
            raw, {**parsed.model_dump(mode="json")}, depth is not None,
        )  # fmt: skip
    except RecognitionError as error:
        raise ApiError(error.code, details=error.details) from None
    except InferenceUnavailable:
        raise ApiError("INFERENCE_UNAVAILABLE", headers={"Retry-After": "5"}) from None
