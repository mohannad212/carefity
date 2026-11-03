"""
app/recognition/resolve.py
==========================

WHY THIS FILE EXISTS
--------------------
A recognition ends in a food from our catalogue, never a number from a model (R2, D15).
Classifier labels resolve through the curated `label_food_map` (prd/03 §4); the fallback's
names resolve through a local search over USDA rows (§5.4), and each answer is cached as an
`llm/<slug>` label so the next user with the same dish skips the search (R6).

HOW IT WORKS
------------
- **Model labels:** Q22 for the chosen cooking method, else the label's default; the picker
  offers only the methods that have their own row.
- **Fallback items:**
  1. `llm/<slug of display_name>` with the item's preparation: if the map has it, done;
  2. otherwise search each term over USDA foods only, keep candidates with
     `word_similarity` ≥ 0.45, and rank: preparation match first, then lab data over FNDDS,
     then similarity (GP2 M5's order, now local);
  3. cache the label (and its food when one passed) through `nutrition.cache_llm_label`;
     no candidate means `suggested: null` and the app opens search pre-filled with the name.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Row, text

from app.config import settings
from app.db.queries import foods
from app.nutrition.label_map import matches
from app.recognition.schemas import FallbackItem

USDA = ("usda_foundation", "usda_sr_legacy", "usda_fndds")

METHODS = text("SELECT cooking_method FROM nutrition.label_food_map WHERE label_key = :k")
CACHE = text("SELECT nutrition.cache_llm_label(:key, :name, :method, :food_id)")
SEARCH = text("SELECT * FROM nutrition.search_shared_foods(:q, false, 25)")


@dataclass
class Resolved:
    label_key: str
    food: Row[Any] | None
    cooking_method: str
    cooking_methods: list[str]


def cooking_methods(conn: Connection, label_key: str) -> list[str]:
    methods = list(conn.execute(METHODS, {"k": label_key}).scalars())
    return sorted(methods, key=lambda m: (m != "none", m))


def for_label(conn: Connection, label_key: str, cooking_method: str = "none") -> Resolved:
    row = foods.for_label(conn, label_key, cooking_method)
    method = row.cooking_method if row is not None else "none"
    return Resolved(label_key, row, method, cooking_methods(conn, label_key))


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:60] or "food"


def method_of(preparation: str) -> str:
    return "none" if preparation == "mixed" else preparation


def resolve_item(conn: Connection, item: FallbackItem) -> Resolved:
    key = f"llm/{slug(item.display_name)}"
    method = method_of(item.preparation)
    cached = foods.for_label(conn, key, method)
    if cached is not None:
        return Resolved(key, cached, cached.cooking_method, cooking_methods(conn, key))
    best = _search(conn, item, method)
    conn.execute(
        CACHE,
        {"key": key, "name": item.display_name, "method": method,
         "food_id": None if best is None else best.id},
    )  # fmt: skip
    if best is None:
        return Resolved(key, None, method, [])
    found = foods.for_label(conn, key, method)
    return Resolved(key, found, method, cooking_methods(conn, key))


def _search(conn: Connection, item: FallbackItem, method: str) -> Row[Any] | None:
    seen: dict[uuid.UUID, Row[Any]] = {}
    for term in item.search_terms:
        for row in conn.execute(SEARCH, {"q": term.lower().strip()}):
            if row.source in USDA and row.score >= settings.llm_resolve_min_similarity:
                if row.id not in seen or row.score > seen[row.id].score:
                    seen[row.id] = row
    if not seen:
        return None

    def rank(row: Row[Any]) -> tuple[Any, ...]:
        prep = method != "none" and matches(row.name, method)
        return (not prep, row.quality != "lab", -float(row.score), len(row.name))

    return sorted(seen.values(), key=rank)[0]
