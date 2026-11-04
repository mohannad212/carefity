"""
app/core/errors.py
=====================

WHY THIS FILE EXISTS
---------------------
The inference service's own exceptions (`backend/inference/`). The API's errors are `ApiError`
codes in `app/core/problems.py` (prd/02 §3).

GP2's error envelope (`{"error": {...}}`), its handlers and its auth, image and USDA exception
types retired with GP2's `/api/v1` routes at M5's close-out (M5 S10). What's left is what the
inference code still raises.
"""

from typing import Any


class AppError(Exception):
    """Base class for the inference service's intentional errors."""

    status_code: int = 400
    code: str = "APP_ERROR"
    message: str = "An error occurred."

    def __init__(self, message: str | None = None, details: dict[str, Any] | None = None):
        self.message = message or self.message
        self.details = details
        super().__init__(self.message)


class NoFoodDetectedError(AppError):
    """The classifier's output is too diffuse for the subject to be food.

    Nothing failed: the photo simply isn't of a food, and the only useful answer is "retake it".
    """

    status_code = 400
    code = "NO_FOOD_DETECTED"
    message = "No food detected in this photo. Point the camera at a meal and retake."


class InferenceFailedError(AppError):
    status_code = 500
    code = "INFERENCE_FAILED"
    message = "The model failed to process this image."
