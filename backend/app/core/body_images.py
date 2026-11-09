"""
app/core/body_images.py
=======================

WHY THIS FILE EXISTS
--------------------
**No body photo ever reaches a language model** (prd/07 B9, D16, prd/14 PR-6). Two defences:
1. **The import graph:** nothing in `app/body/checkins` can reach an Anthropic client (a
   static test walks the imports).
2. **A mark on the data itself**, checked by every Anthropic client before it sends anything,
   so a body photo routed there by some future code path is refused, not sent.

HOW IT WORKS
------------
- The check-in pipeline marks what it makes: `mark_image()` sets a flag in a Pillow image's
  `info` (which `copy`, `convert`, `resize` and `thumbnail` keep), and `mark_bytes()` wraps the
  encoded JPEG in `BodyImageBytes`, a `bytes` subclass.
- An object key under `u/{user}/checkins/` is a body photo too, whatever holds it.
- `refuse(obj, client)` raises `BodyImageRefused` for any of these; `refuse_in()` walks a
  request's nested lists and dicts. The recognition fallback and the InBody reader call it on
  the image they're given; the coach's request builder calls it on the whole request.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from PIL import Image

MARK = "carefity_body_image"
CHECKIN_KEY = re.compile(r"^u/[^/]+/checkins/")


class BodyImageRefused(RuntimeError):
    """A body photo was about to be sent to a language model (PR-6)."""


class BodyImageBytes(bytes):
    """The encoded bytes of a check-in photo."""


def mark_image(image: Image.Image) -> Image.Image:
    image.info[MARK] = True
    return image


def mark_bytes(data: bytes) -> BodyImageBytes:
    return BodyImageBytes(data)


def is_body_image(obj: Any) -> bool:
    if isinstance(obj, BodyImageBytes):
        return True
    if isinstance(obj, Image.Image):
        return bool(obj.info.get(MARK))
    if isinstance(obj, str):
        return bool(CHECKIN_KEY.match(obj))
    return False


def refuse(obj: Any, client: str) -> None:
    if is_body_image(obj):
        raise BodyImageRefused(f"{client}: a body photo can never be sent to a language model")


def refuse_in(payload: Any, client: str) -> None:
    """`refuse` over every value nested in a request (lists, tuples, dicts)."""
    stack = [payload]
    while stack:
        item = stack.pop()
        refuse(item, client)
        if isinstance(item, Mapping):
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
