"""
app/recognition/inference_client.py
===================================

The API's side of the split (F18, prd/11 §4): one internal HTTP call to the inference service,
`POST /internal/v1/analyze` with the shared secret. Anything other than a `200` (the service is
down, busy, timed out or not ready) is `InferenceUnavailable`, which the route answers with
`503 INFERENCE_UNAVAILABLE` so the app offers manual search or a barcode instead.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.config import settings


class InferenceUnavailable(Exception):
    """The inference service couldn't analyse the photo right now."""


class InferenceClient:
    def __init__(self, http: httpx.Client, base_url: str | None = None) -> None:
        self.http = http
        self.base_url = (base_url or settings.inference_url).rstrip("/")

    def analyze(self, image: bytes, capture_json: str | None = None) -> dict[str, Any]:
        files: dict[str, Any] = {"image": ("photo.jpg", image, "image/jpeg")}
        data = {"capture": capture_json} if capture_json else None
        try:
            response = self.http.post(
                f"{self.base_url}/internal/v1/analyze",
                files=files,
                data=data,
                headers={"X-Internal-Auth": settings.inference_secret},
                timeout=settings.inference_timeout_s,
            )
        except httpx.HTTPError as exc:
            raise InferenceUnavailable(str(exc)) from exc
        if response.status_code != 200:
            raise InferenceUnavailable(f"HTTP {response.status_code}")
        body: dict[str, Any] = response.json()
        return body
