"""
app/recognition/schemas.py
==========================

The Claude fallback's structured output (prd/03 §5.3). The model answers only through this
schema (`messages.parse`), and never with a number of calories, grams or nutrients: it names
foods and gives USDA-style search terms, and our own database supplies the nutrition (R2).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Preparation = Literal[
    "none", "raw", "grilled", "fried", "baked", "boiled", "steamed", "roasted", "sauteed", "mixed"
]


class FallbackItem(BaseModel):
    display_name: str = Field(max_length=60)
    search_terms: list[str] = Field(min_length=1, max_length=4)
    preparation: Preparation
    region: int | None  # the numbered region it belongs to, or None for the whole plate
    area_share: float = Field(ge=0.0, le=1.0)
    certainty: Literal["high", "medium", "low"]  # shown as a word, never as a number (R4)


class FallbackResult(BaseModel):
    is_food: bool
    items: list[FallbackItem] = Field(max_length=8)
    note: str | None = Field(default=None, max_length=200)
