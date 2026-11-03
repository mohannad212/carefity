"""
app/nutrition/importers/off.py
==============================

WHY THIS FILE EXISTS
--------------------
Barcode scanning needs packaged products, which USDA doesn't cover outside the US (F16). Open
Food Facts has them, but its live API allows only 15 product reads per minute per IP, and its
documentation asks anyone needing more than a few hundred to download the data instead. So
the full export is imported weekly (prd/03 §7.1) and barcode lookups read our own copy.

HOW IT WORKS
------------
1. **Streamed:** the export (JSONL, usually gzipped, about 8 GB) is read line by line and never
   loaded whole. `parse` turns one product into a row, or a skip reason:
   - a valid barcode, normalised to GTIN-14 (check digit verified);
   - a name (English first);
   - energy (kcal, or kJ ÷ 4.184), protein, carbohydrate and fat per 100 g, all present;
   - protein + carbohydrate + fat at most 101 g, and the `nutrition.food` limits;
   - energy more than 50% (and 40 kcal) away from 4p + 4c + 9f is skipped; more than 25% (or
     40 kcal) is kept but **flagged**, stored as `quality = 'estimate'` instead of `'label'`.
2. **Write path:** `COPY` into a session-local TEMP table, so the permanent schema (prd/01)
   gains nothing; then merges of 10,000 rows into `nutrition.food` and `food_barcode`.
3. **Archive** products missing from 3 consecutive imports: every imported row carries this
   import's start time as `source_version`, and the import history is the `cron:off_import`
   job rows.
4. **`ANALYZE`** the touched tables, so the planner knows about a million new rows.

The licence is ODbL: product images aren't imported, and barcode results say "Food facts from
Open Food Facts (ODbL)" (prd/03 §7.1).
"""

from __future__ import annotations

import gzip
import io
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from sqlalchemy import Connection, text

from app.core.uuid7 import new_id
from app.db.queries.foods import InvalidBarcodeError, normalise_gtin
from app.nutrition.importers.usda import MAX_KCAL

KJ_PER_KCAL = 4.184
MERGE_BATCH = 10_000
MISSED_IMPORTS_TO_ARCHIVE = 3
ATTRIBUTION = "Food facts from Open Food Facts (ODbL)"
COLUMNS = (
    "id", "gtin", "name", "brand", "kcal", "protein_g", "carbs_g", "fat_g", "fiber_g",
    "sugar_g", "sat_fat_g", "sodium_mg", "food_group", "default_serving_g", "quality",
)  # fmt: skip


@dataclass
class OffResult:
    release: str
    read: int = 0
    imported: int = 0
    flagged: int = 0
    archived: int = 0
    skipped: dict[str, int] = field(default_factory=dict)

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1


class IterStream(io.RawIOBase):
    """A binary stream over an iterator of byte chunks (an HTTP download)."""

    def __init__(self, chunks: Iterable[bytes]) -> None:
        self._chunks = iter(chunks)
        self._buffer = b""

    def readable(self) -> bool:
        return True

    def readinto(self, target: Any) -> int:
        while not self._buffer:
            try:
                self._buffer = next(self._chunks)
            except StopIteration:
                return 0
        size = min(len(target), len(self._buffer))
        target[:size], self._buffer = self._buffer[:size], self._buffer[size:]
        return size


class Skip(Exception):
    """A product that can't be imported, with the reason counted in the result."""


def _number(nutriments: dict[str, Any], key: str) -> float | None:
    value = nutriments.get(key)
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise Skip("bad_number") from None
    if number < 0 or number != number:  # negative or NaN
        raise Skip("bad_number")
    return number


def parse(product: dict[str, Any]) -> dict[str, Any]:
    """One Open Food Facts product as `nutrition.food` values; raises Skip(reason)."""
    try:
        gtin = normalise_gtin(str(product.get("code", "")))
    except InvalidBarcodeError:
        raise Skip("bad_barcode") from None
    name = " ".join(
        str(product.get("product_name_en") or product.get("product_name") or "").split()
    )
    if not name:
        raise Skip("no_name")
    n = product.get("nutriments") or {}
    if not isinstance(n, dict):
        raise Skip("no_nutrition")
    kcal = _number(n, "energy-kcal_100g")
    if kcal is None:
        kj = _number(n, "energy-kj_100g") or _number(n, "energy_100g")
        kcal = None if kj is None else kj / KJ_PER_KCAL
    protein, carbs, fat = (
        _number(n, k) for k in ("proteins_100g", "carbohydrates_100g", "fat_100g")
    )
    if kcal is None or protein is None or carbs is None or fat is None:
        raise Skip("no_nutrition")
    if protein + carbs + fat > 101:
        raise Skip("macros_over_100")
    expected = 4 * protein + 4 * carbs + 9 * fat
    gap = abs(kcal - expected)
    if gap > max(0.5 * expected, 40):
        raise Skip("energy_mismatch")
    flagged = gap > max(0.25 * expected, 40)
    sodium_g = _number(n, "sodium_100g")
    if sodium_g is None and (salt := _number(n, "salt_100g")) is not None:
        sodium_g = salt / 2.5
    serving = product.get("serving_quantity")
    try:
        serving_g = float(serving) if serving not in (None, "") else None
    except (TypeError, ValueError):
        serving_g = None
    row = {
        "gtin": gtin,
        "name": name[:200],
        "brand": (str(product.get("brands") or "").split(",")[0].strip() or None),
        "kcal": round(kcal, 1),
        "protein_g": round(protein, 1),
        "carbs_g": round(carbs, 1),
        "fat_g": round(fat, 1),
        "fiber_g": _round(_number(n, "fiber_100g")),
        "sugar_g": _round(_number(n, "sugars_100g")),
        "sat_fat_g": _round(_number(n, "saturated-fat_100g")),
        "sodium_mg": None if sodium_g is None else round(sodium_g * 1000, 1),
        "food_group": _category(product.get("categories_tags")),
        "default_serving_g": round(serving_g, 1) if serving_g and 0 < serving_g < 10_000 else None,
        "quality": "estimate" if flagged else "label",
    }
    if not _fits(row):
        raise Skip("out_of_range")
    return row


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def _category(tags: Any) -> str | None:
    if isinstance(tags, list) and tags:
        tag = str(tags[0])
        return tag.split(":", 1)[-1][:100]
    return None


def _fits(r: dict[str, Any]) -> bool:
    optional = [r[k] for k in ("fiber_g", "sugar_g", "sat_fat_g") if r[k] is not None]
    return (
        0 <= r["kcal"] <= MAX_KCAL
        and all(0 <= v <= 100 for v in (r["protein_g"], r["carbs_g"], r["fat_g"], *optional))
        and r["protein_g"] + r["carbs_g"] + r["fat_g"] <= 101
        and (r["sodium_mg"] is None or r["sodium_mg"] <= 40_000)
    )


def open_lines(source: Path | io.RawIOBase | IO[bytes]) -> Iterator[str]:
    """The export's lines, from a path (gzipped or not) or a binary stream; never all at once."""
    raw: Any = source.open("rb") if isinstance(source, Path) else source
    handle: io.BufferedReader = (
        raw if isinstance(raw, io.BufferedReader) else io.BufferedReader(raw)
    )
    with handle:
        stream: Any = gzip.GzipFile(fileobj=handle) if handle.peek(2)[:2] == b"\x1f\x8b" else handle
        for line in io.TextIOWrapper(stream, encoding="utf-8", errors="replace"):
            if line.strip():
                yield line


STAGING = """
    CREATE TEMP TABLE off_staging (
      n bigint GENERATED ALWAYS AS IDENTITY, id uuid, gtin text, name text, brand text,
      kcal numeric, protein_g numeric, carbs_g numeric, fat_g numeric, fiber_g numeric,
      sugar_g numeric, sat_fat_g numeric, sodium_mg numeric, food_group text,
      default_serving_g numeric, quality text
    ) ON COMMIT DROP
    """
DEDUPE = text("""
    DELETE FROM off_staging s USING off_staging t WHERE s.gtin = t.gtin AND s.n < t.n
    """)
MERGE_FOODS = text("""
    INSERT INTO nutrition.food (id, source, source_ref, source_version, name, brand, kcal,
                                protein_g, carbs_g, fat_g, fiber_g, sugar_g, sat_fat_g,
                                sodium_mg, food_group, default_serving_g, quality)
    SELECT id, 'off', gtin, :release, name, brand, kcal, protein_g, carbs_g, fat_g, fiber_g,
           sugar_g, sat_fat_g, sodium_mg, food_group, default_serving_g, quality
      FROM off_staging WHERE n > :lo AND n <= :hi
    ON CONFLICT (source, source_ref) WHERE source_ref IS NOT NULL DO UPDATE SET
      source_version = EXCLUDED.source_version, name = EXCLUDED.name, brand = EXCLUDED.brand,
      kcal = EXCLUDED.kcal, protein_g = EXCLUDED.protein_g, carbs_g = EXCLUDED.carbs_g,
      fat_g = EXCLUDED.fat_g, fiber_g = EXCLUDED.fiber_g, sugar_g = EXCLUDED.sugar_g,
      sat_fat_g = EXCLUDED.sat_fat_g, sodium_mg = EXCLUDED.sodium_mg,
      food_group = EXCLUDED.food_group, default_serving_g = EXCLUDED.default_serving_g,
      quality = EXCLUDED.quality, archived_at = NULL, updated_at = now()
    """)
MERGE_BARCODES = text("""
    INSERT INTO nutrition.food_barcode (gtin, food_id)
    SELECT s.gtin, f.id FROM off_staging s
      JOIN nutrition.food f ON f.source = 'off' AND f.source_ref = s.gtin
     WHERE s.n > :lo AND s.n <= :hi
    ON CONFLICT (gtin) DO NOTHING
    """)
PREVIOUS_RELEASES = text("""
    SELECT result->>'release' FROM ops.job
     WHERE kind = 'cron:off_import' AND status = 'succeeded' AND result ? 'release'
     ORDER BY result->>'release' DESC
     LIMIT :n
    """)
ARCHIVE = text("""
    UPDATE nutrition.food SET archived_at = now(), updated_at = now()
     WHERE source = 'off' AND archived_at IS NULL AND source_version < :cutoff
    """)


def import_products(conn: Connection, products: Iterable[str], release: str) -> OffResult:
    """Import an export's lines into `nutrition.food`; the caller commits."""
    result = OffResult(release=release)
    conn.execute(text(STAGING))
    raw = conn.connection.driver_connection
    assert raw is not None
    with raw.cursor() as cursor:
        with cursor.copy(f"COPY off_staging ({', '.join(COLUMNS)}) FROM STDIN") as copy:
            for line in products:
                result.read += 1
                try:
                    row = parse(json.loads(line))
                except Skip as skipped:
                    result.skip(str(skipped))
                    continue
                except ValueError:
                    result.skip("bad_json")
                    continue
                copy.write_row([new_id(), *(row[c] for c in COLUMNS[1:])])
                result.imported += 1
                result.flagged += row["quality"] == "estimate"
    conn.execute(DEDUPE)  # the export can list a code twice; the later line wins
    last = conn.execute(text("SELECT coalesce(max(n), 0) FROM off_staging")).scalar_one()
    for lo in range(0, last, MERGE_BATCH):
        params = {"lo": lo, "hi": lo + MERGE_BATCH, "release": release}
        conn.execute(MERGE_FOODS, params)
        conn.execute(MERGE_BARCODES, params)
    previous = list(conn.execute(PREVIOUS_RELEASES, {"n": MISSED_IMPORTS_TO_ARCHIVE - 1}).scalars())
    if len(previous) == MISSED_IMPORTS_TO_ARCHIVE - 1:
        # Not seen in this import or the two before it: missed three in a row.
        result.archived = conn.execute(ARCHIVE, {"cutoff": min(previous)}).rowcount
    return result


def analyze(conn: Connection) -> None:
    """Refresh the planner's statistics after a bulk change (needs MAINTAIN, migration 0003)."""
    conn.execute(text("ANALYZE nutrition.food"))
    conn.execute(text("ANALYZE nutrition.food_barcode"))


def release_now() -> str:
    """This import's identity: its start time in UTC, which sorts as text."""
    return datetime.now(UTC).isoformat(timespec="seconds")
