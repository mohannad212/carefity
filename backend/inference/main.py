"""
inference/main.py
=================

WHY THIS FILE EXISTS
--------------------
GP2 ran PyTorch inside the web process, so one slow photo blocked a request thread and every
web worker carried every model in memory (F18). Recognition now runs here, a private service
the API calls over HTTP (prd/11 §4): `uvicorn inference.main:app`.

HOW IT WORKS
------------
- `POST /internal/v1/analyze`, multipart `image` (+ the phone's `capture` JSON, and optional
  `depth`/`confidence`, which the depth tiers of prd/04 use later). Only callers presenting
  `X-Internal-Auth` (a shared secret, compared in constant time) are served, and the service
  is reachable only on the private network.
- **Back-pressure:** at most 3 analyses at a time per instance, and `503` once 10 are already
  waiting, so a burst turns into fast refusals the API can report, not a pile-up of timeouts.
- `torch.set_num_threads(2)`, `torch.inference_mode()` inside the models.
- `/ready` answers `200` only once every serving task is loaded; `/health` once the process
  is up. The registry polls for promotions every 60 seconds (`registry.py`).
"""

from __future__ import annotations

import asyncio
import hmac
import io
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.core import sentry
from app.db.session import Database
from app.storage import from_settings
from inference import body, pipeline
from inference.registry import Registry

logger = logging.getLogger(__name__)
Image.MAX_IMAGE_PIXELS = 40_000_000


class Gate:
    """At most `limit` analyses at once; refuse once `queue` more are already waiting."""

    def __init__(self, limit: int, queue: int) -> None:
        self.semaphore = asyncio.Semaphore(limit)
        self.queue = queue
        self.waiting = 0

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        if self.semaphore.locked() and self.waiting >= self.queue:
            raise HTTPException(503, "busy", headers={"Retry-After": "1"})
        self.waiting += 1
        try:
            await self.semaphore.acquire()
        finally:
            self.waiting -= 1
        try:
            yield
        finally:
            self.semaphore.release()


def create_app(registry: Registry | None = None, poll: bool = True) -> FastAPI:
    sentry.init("inference")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        import torch

        torch.set_num_threads(settings.inference_threads)
        reg = app.state.registry
        try:
            await run_in_threadpool(reg.reload)
        except Exception:
            logger.exception("initial model load failed; /ready stays 503 until a reload works")
        if poll:
            reg.start()
        yield
        reg.stop()

    app = FastAPI(title="Carefity inference", version="1.0.0", lifespan=lifespan)
    app.state.registry = registry or Registry(
        Database.from_url(settings.database_url), from_settings()
    )
    app.state.gate = Gate(settings.inference_concurrency, settings.inference_queue)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    def ready() -> dict[str, Any]:
        reg: Registry = app.state.registry
        if not reg.ready or reg.current is None:
            raise HTTPException(503, "models not loaded")
        return {"status": "ready", "models": reg.current.signature()}

    @app.post("/internal/v1/analyze")
    async def analyze(
        image: UploadFile = File(...),
        capture: str | None = Form(default=None),
        x_internal_auth: str = Header(default=""),
    ) -> dict[str, Any]:
        if not hmac.compare_digest(x_internal_auth.encode(), settings.inference_secret.encode()):
            raise HTTPException(401, "unauthorized")
        reg: Registry = app.state.registry
        models = reg.current  # this request finishes on the set it started with
        if models is None or not reg.ready:
            raise HTTPException(503, "models not loaded", headers={"Retry-After": "5"})
        raw = await image.read()
        try:
            photo = Image.open(io.BytesIO(raw))
            photo.load()
            photo = photo.convert("RGB")
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            raise HTTPException(422, "not an image") from None
        if capture:
            try:
                json.loads(capture)
            except ValueError:
                raise HTTPException(422, "capture is not JSON") from None
        async with app.state.gate.slot():
            result = await run_in_threadpool(pipeline.analyze, models, photo)
        result["depth_source"] = "monocular"  # depth tiers arrive with prd/04's depth work
        return result

    @app.post("/internal/v1/body/analyze")
    async def analyze_body(
        image: UploadFile = File(...),
        view: str = Form(...),
        x_internal_auth: str = Header(default=""),
    ) -> dict[str, Any]:
        """A check-in photo's poses, faces and moderation score (prd/07 §4.3-§4.5)."""
        if not hmac.compare_digest(x_internal_auth.encode(), settings.inference_secret.encode()):
            raise HTTPException(401, "unauthorized")
        if view not in ("front", "side", "back"):
            raise HTTPException(422, "view is front, side or back")
        reg: Registry = app.state.registry
        models = reg.current
        if models is None or not reg.body_ready:
            raise HTTPException(503, "body models not loaded", headers={"Retry-After": "5"})
        raw = await image.read()
        try:
            photo = Image.open(io.BytesIO(raw))
            photo.load()
            photo = photo.convert("RGB")
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            raise HTTPException(422, "not an image") from None
        async with app.state.gate.slot():
            result: dict[str, Any] = await run_in_threadpool(body.analyze, models, photo)
        return result

    return app


app = create_app()  # uvicorn inference.main:app
