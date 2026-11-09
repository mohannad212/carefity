"""
app/recognition/fallback_llm.py
===============================

WHY THIS FILE EXISTS
--------------------
When our classifier isn't sure, Claude names the food (prd/03 §5): the fix for scrambled eggs
coming back as carrot cake (F10). It returns search terms, never nutrition (R2); the user always
confirms (R3); its certainty is never treated as a probability (R4).

HOW IT WORKS
------------
- **Request** (§5.1): the official `anthropic` SDK's `messages.parse` with the `FallbackResult`
  model; `claude-haiku-5-5` (`RECOG_LLM_MODEL`) at `effort: low`; `max_tokens` 1024; no
  sampling parameters; **6 s total, no retry** (`max_retries=0`). The static system prompt
  (`prompts/fallback_system_v1.md`, versioned) carries `cache_control: ephemeral`, so it stays
  warm across every user.
- **Input** (§5.2): the photo downscaled to a 1024 px long edge, JPEG quality 80, with the
  eligible regions outlined (3 px) and numbered 1–6, plus each region's top-3 hints and the mode.
- **Outcomes:** `ok`; `timeout` or `error` (the SDK's typed errors); `refusal` (Haiku 5.5 has no
  server-side fallback for refusals). Every call's tokens, cost and latency are returned for
  `ops.ai_usage_event`.
- **After parsing** (§5.3): shares within a region are scaled to add up to 1, and an item naming
  a region that doesn't exist is attached to the whole plate.
"""

from __future__ import annotations

import base64
import io
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageDraw

from app.config import settings
from app.core import body_images
from app.recognition.schemas import FallbackItem, FallbackResult

PROMPT_VERSION = "fallback_system_v1"
SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md").read_text()
LONG_EDGE = 1024
STROKE = 3
COLOURS = ["#ff2d55", "#00c7be", "#ffcc00", "#5856d6", "#ff9500", "#34c759"]

Outcome = Literal["ok", "timeout", "error", "refusal"]


@dataclass
class Hint:
    number: int  # 1-6 as drawn on the photo
    bbox: tuple[float, float, float, float]  # x, y, w, h as fractions
    top3: list[tuple[str, float]]


@dataclass
class Call:
    outcome: Outcome
    result: FallbackResult | None
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    latency_ms: int = 0

    @property
    def cost_micro_usd(self) -> int:
        """USD per million tokens × tokens = micro-USD."""
        return round(
            self.input_tokens * settings.llm_price_input
            + self.output_tokens * settings.llm_price_output
            + self.cache_read_tokens * settings.llm_price_cache_read
            + self.cache_write_tokens * settings.llm_price_cache_write
        )


def annotate(image: Image.Image, hints: list[Hint]) -> bytes:
    """The photo for the fallback: 1024 px long edge, eligible regions outlined and numbered."""
    scale = LONG_EDGE / max(image.size)
    small = (
        image.resize((round(image.width * scale), round(image.height * scale)))
        if scale < 1
        else image.copy()
    )
    draw = ImageDraw.Draw(small)
    for hint in hints:
        x, y, w, h = hint.bbox
        box = (x * small.width, y * small.height, (x + w) * small.width, (y + h) * small.height)
        colour = COLOURS[(hint.number - 1) % len(COLOURS)]
        draw.rectangle(box, outline=colour, width=STROKE)
        label = (box[0] + STROKE, box[1] + STROKE, box[0] + 26, box[1] + 26)
        draw.rectangle(label, fill=colour)
        draw.text((label[0] + 6, label[1] + 4), str(hint.number), fill="white")
    out = io.BytesIO()
    small.convert("RGB").save(out, "JPEG", quality=80)
    return out.getvalue()


def instructions(hints: list[Hint], mode: str) -> str:
    lines = [f"Mode: {mode}."]
    for hint in hints:
        guesses = ", ".join(
            f"{label.split('/')[-1].replace('_', ' ')} {p:.2f}" for label, p in hint.top3
        )
        lines.append(f"Region {hint.number}: the other model's guesses: {guesses}.")
    if mode == "whole_plate":
        lines.append("Describe every food on the plate; set region to null for each item.")
    return "\n".join(lines)


def tidy(result: FallbackResult, numbers: set[int]) -> FallbackResult:
    """§5.3: items in a region that doesn't exist go to the whole plate; shares add up to 1."""
    items = [
        (
            item
            if item.region in numbers or item.region is None
            else item.model_copy(update={"region": None})
        )
        for item in result.items
    ]
    groups: dict[int | None, list[FallbackItem]] = {}
    for item in items:
        groups.setdefault(item.region, []).append(item)
    tidied: list[FallbackItem] = []
    for group in groups.values():
        total = sum(i.area_share for i in group)
        for i in group:
            share = i.area_share / total if total > 0 else 1 / len(group)
            tidied.append(i.model_copy(update={"area_share": round(share, 4)}))
    return result.model_copy(update={"items": tidied})


class FallbackClient:
    """Calls Claude for one photo. `client` is an `anthropic.Anthropic` (or a test double)."""

    def __init__(self, client: Any, model: str | None = None) -> None:
        self.client = client
        self.model = model or settings.recog_llm_model

    @classmethod
    def from_settings(cls) -> FallbackClient | None:
        if not settings.anthropic_api_key:
            return None
        import anthropic

        return cls(anthropic.Anthropic(api_key=settings.anthropic_api_key))

    def identify(self, image: Image.Image, hints: list[Hint], mode: str) -> Call:
        import anthropic

        body_images.refuse(image, "recognition fallback")  # PR-6, before anything is sent

        photo = base64.standard_b64encode(annotate(image, hints)).decode()
        started = time.perf_counter()
        try:
            response = self.client.with_options(
                timeout=settings.recog_llm_timeout_s, max_retries=0
            ).messages.parse(
                model=self.model,
                max_tokens=1024,
                output_config={"effort": "low"},
                output_format=FallbackResult,
                system=[
                    {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
                ],
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": "image/jpeg",
                                    "data": photo,
                                },
                            },
                            {"type": "text", "text": instructions(hints, mode)},
                        ],
                    }
                ],
            )
        except anthropic.APITimeoutError:
            return Call("timeout", None, self.model, latency_ms=_ms(started))
        except (anthropic.APIStatusError, anthropic.APIConnectionError):
            return Call("error", None, self.model, latency_ms=_ms(started))
        usage = response.usage
        call = Call(
            "ok",
            None,
            self.model,
            input_tokens=usage.input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
            cache_write_tokens=usage.cache_creation_input_tokens or 0,
            latency_ms=_ms(started),
        )
        if response.stop_reason == "refusal":
            call.outcome = "refusal"
            return call
        parsed = response.parsed_output
        if parsed is None:
            call.outcome = "error"
            return call
        call.result = tidy(parsed, {h.number for h in hints})
        return call


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
