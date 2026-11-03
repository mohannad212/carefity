"""
app/nutrition/off_live.py
=========================

WHY THIS FILE EXISTS
--------------------
A barcode that isn't in the weekly import yet (a product launched this week) gets **one**
live Open Food Facts lookup (prd/02 §5.6, prd/03 §7.2). Their API allows 15 product reads per
minute per IP, so every Carefity instance shares one global budget of 10 a minute.

HOW IT WORKS
------------
- `take_budget` counts the attempt in `ops.rate_limit` (bucket `off_live:global`, one-minute
  windows) and says whether it's within budget. It runs in its own short transaction: the
  HTTP call never happens inside one (prd/01 §15.3).
- `OffClient.product` asks the product API with a 3-second timeout and returns the product, or
  None when it isn't known. A network failure raises `OffUnavailable`.
- `save` stores a found product exactly as the weekly import would (`importers.off.parse`), so
  a live result and an imported one can't differ, and the next scan reads our database.
- `enqueue_retry` asks the worker to look again later (`off_barcode_retry`), at most one
  queued retry per barcode.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import Connection, text

from app.config import settings
from app.core.uuid7 import new_id
from app.db.queries.ops import hit_rate_limit
from app.nutrition.importers.off import Skip, parse

BUCKET = "off_live:global"
FIELDS = "code,product_name,product_name_en,brands,nutriments,categories_tags,serving_quantity"


class OffUnavailable(Exception):
    """Open Food Facts didn't answer in time, or answered with an error."""


class OffClient:
    def __init__(self, http: httpx.Client, base_url: str | None = None) -> None:
        self.http = http
        self.base_url = (base_url or settings.off_base_url).rstrip("/")

    def product(self, gtin: str) -> dict[str, Any] | None:
        """The product for a barcode, or None when Open Food Facts doesn't know it."""
        url = f"{self.base_url}/api/v2/product/{off_code(gtin)}.json"
        try:
            response = self.http.get(
                url,
                params={"fields": FIELDS},
                headers={"User-Agent": settings.off_user_agent},
                timeout=settings.off_live_timeout_s,
            )
        except httpx.HTTPError as exc:
            raise OffUnavailable(str(exc)) from exc
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise OffUnavailable(f"HTTP {response.status_code}")
        body = response.json()
        product = body.get("product") if body.get("status") == 1 else None
        return product if isinstance(product, dict) else None


def off_code(gtin: str) -> str:
    """The code Open Food Facts files a GTIN-14 under: EAN-8 or EAN-13 (UPC-A with its 0)."""
    if gtin.startswith("000000"):
        return gtin[-8:]
    return gtin[1:] if gtin.startswith("0") else gtin


def take_budget(conn: Connection, now: datetime | None = None) -> bool:
    """Count one live lookup; True while this minute's global budget has room."""
    hits = hit_rate_limit(conn, BUCKET, now or datetime.now(UTC), timedelta(minutes=1))
    return hits <= settings.off_live_per_min


# An owner function (migration 0003): the API can't create shared foods itself.
SAVE = text("""
    SELECT nutrition.save_off_product(
      :id, :gtin, :name, :brand, CAST(:kcal AS numeric), CAST(:protein_g AS numeric),
      CAST(:carbs_g AS numeric), CAST(:fat_g AS numeric), CAST(:fiber_g AS numeric),
      CAST(:sugar_g AS numeric), CAST(:sat_fat_g AS numeric), CAST(:sodium_mg AS numeric),
      CAST(:food_group AS text), CAST(:default_serving_g AS numeric), :quality)
    """)


def save(conn: Connection, gtin: str, product: dict[str, Any]) -> bool:
    """Store a live result like an imported one; False when it isn't usable (no nutrition)."""
    try:
        row = parse({**product, "code": gtin})
    except Skip:
        return False
    conn.execute(SAVE, {"id": new_id(), **row})
    return True


ENQUEUE_RETRY = text("""
    INSERT INTO ops.job (id, kind, payload, dedupe_key, run_at)
    VALUES (:id, 'off_barcode_retry', CAST(:payload AS jsonb), :dedupe,
            now() + make_interval(secs => :delay))
    ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued','running')
    DO NOTHING
    """)


def enqueue_retry(conn: Connection, gtin: str) -> None:
    conn.execute(
        ENQUEUE_RETRY,
        {
            "id": new_id(),
            "payload": json.dumps({"gtin": gtin}),
            "dedupe": f"off_barcode_retry:{gtin}",
            "delay": settings.off_retry_after_s,
        },
    )
