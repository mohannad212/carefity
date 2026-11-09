"""
app/body/inbody/extract.py
==========================

WHY THIS FILE EXISTS
--------------------
Reading an InBody sheet (prd/07 §2.2, B1): Claude Sonnet 5.5 with structured output, so the
answer is always the `InBodyExtraction` shape, and the numbers are copied as printed for the
validator to check. Behind the `InBodyModel` protocol, so tests and the evaluation script use
a stub and nothing in CI needs a key.

HOW IT WORKS
------------
- **The request:** `messages.parse` with `output_format=InBodyExtraction`, `effort: medium`, the
  server-side refusal fallback on (`05` C13), no SDK retries (the job retries), a 60 s timeout.
  The system prompt (`prompts/inbody_extract_v1.md`) is static and cached. An image goes as an
  image block (the upload was already re-encoded to a 2,048 px long edge with no EXIF); a PDF
  goes as a `document` block.
- **The result** carries the outcome (`ok`, `refusal`, `error`, `timeout`) and the usage, so
  the job can meter it in `ops.ai_usage_event` whatever happened.
"""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import ValidationError

from app.body.inbody.schema import InBodyExtraction
from app.coach.llm import Usage
from app.config import settings
from app.core import body_images

PROMPT_VERSION = "inbody_extract_v1"
SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md").read_text()
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 4000

Kind = Literal["image", "pdf"]
Outcome = Literal["ok", "refusal", "error", "timeout"]


@dataclass
class ExtractCall:
    outcome: Outcome
    extraction: InBodyExtraction | None
    model: str
    usage: Usage
    latency_ms: int


class InBodyModel(Protocol):
    model: str

    def extract(self, kind: Kind, data: bytes) -> ExtractCall: ...


def content_block(kind: Kind, data: bytes) -> dict[str, Any]:
    encoded = base64.standard_b64encode(data).decode()
    if kind == "pdf":
        return {
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": encoded},
        }
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/jpeg", "data": encoded},
    }


class ClaudeInBodyModel:
    def __init__(self, client: Any = None, model: str | None = None) -> None:
        if client is None:
            import anthropic

            client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
        self.client = client
        self.model = model or settings.inbody_llm_model

    def extract(self, kind: Kind, data: bytes) -> ExtractCall:
        import anthropic

        body_images.refuse(data, "InBody reader")  # PR-6, before anything is sent
        started = time.perf_counter()

        def done(outcome: Outcome, usage: Usage | None = None, parsed: Any = None) -> ExtractCall:
            ms = int((time.perf_counter() - started) * 1000)
            return ExtractCall(outcome, parsed, self.model, usage or Usage(), ms)

        try:
            response = self.client.with_options(
                timeout=settings.inbody_llm_timeout_s, max_retries=0
            ).beta.messages.parse(
                model=self.model,
                max_tokens=MAX_TOKENS,
                output_config={"effort": settings.inbody_llm_effort},
                output_format=InBodyExtraction,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                system=[
                    {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
                ],
                messages=[
                    {
                        "role": "user",
                        "content": [
                            content_block(kind, data),
                            {"type": "text", "text": "Read this result sheet."},
                        ],
                    }
                ],
            )
        except anthropic.APITimeoutError:
            return done("timeout")
        except (anthropic.APIStatusError, anthropic.APIConnectionError):
            return done("error")
        except (ValidationError, ValueError):  # the answer didn't match the schema
            return done("error")
        usage = Usage.of(response.usage)
        if response.stop_reason == "refusal":
            return done("refusal", usage)
        parsed = response.parsed_output
        return done("ok" if parsed is not None else "error", usage, parsed)
