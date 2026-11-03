"""
app/nutrition/importers/usda.py
===============================

WHY THIS FILE EXISTS
--------------------
Nutrition never comes from a third-party call at request time (prd/03 R7). USDA FoodData
Central is imported in full instead: Foundation Foods, SR Legacy and **FNDDS**, the
composite-dish database GP2 left out of search (F12). They're public domain (CC0), so the
whole catalogue lives in `nutrition.food` and search and recognition read it locally.

HOW IT WORKS
------------
One dataset at a time, from the official CSV download (prd/03 §6.1):

1. **Foods:** `food.csv` rows of the dataset's own `data_type`. Foundation's download also
   carries its sample rows, which are skipped.
2. **Nutrients:** `food_nutrient.csv` is streamed, keeping only the nutrients we store. FNDDS
   writes nutrient *numbers* (208 for energy) where the other two write nutrient *ids*
   (1008); `nutrient.csv` translates numbers to ids.
3. **Energy** by priority: 1008, then Atwater specific (2048), then Atwater general (2047),
   then 4·protein + 4·carbohydrate + 9·fat with `quality = 'estimate'`.
4. **Skipped and counted, never stored with zeros:** a food missing protein, fat or
   carbohydrate, or with values outside the column limits.
5. **Upsert** on `(source, source_ref = fdc_id)`, so a re-run changes nothing and a new
   release updates rows in place. Their ids stay stable, and `label_food_map` keeps
   pointing at them.

The caller owns the transaction: `scripts/import_usda.py` runs one per dataset and runs the
label-map check before committing, so a release that breaks a label commits nothing.
"""

from __future__ import annotations

import csv
import enum
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from app.core.uuid7 import new_id

PROTEIN, FAT, CARBS, FIBER, SUGAR, SAT_FAT, SODIUM = 1003, 1004, 1005, 1079, 2000, 1258, 1093
ENERGY_KCAL, ATWATER_SPECIFIC, ATWATER_GENERAL = 1008, 2048, 2047
WANTED = {PROTEIN, FAT, CARBS, FIBER, SUGAR, SAT_FAT, SODIUM}
ENERGY_ORDER = (ENERGY_KCAL, ATWATER_SPECIFIC, ATWATER_GENERAL)
WANTED_ALL = WANTED | set(ENERGY_ORDER)
# Nutrient ids start at 1001; anything lower is a legacy nutrient number (FNDDS).
FIRST_NUTRIENT_ID = 1000
# Pure fats are 902 kcal per 100 g in USDA (migration 0002).
MAX_KCAL = 910


class Dataset(enum.Enum):
    FOUNDATION = ("usda_foundation", "foundation_food", "lab")
    SR_LEGACY = ("usda_sr_legacy", "sr_legacy_food", "lab")
    FNDDS = ("usda_fndds", "survey_fndds_food", "estimate")

    def __init__(self, source: str, data_type: str, quality: str) -> None:
        self.source = source
        self.data_type = data_type
        self.quality = quality

    @classmethod
    def detect(cls, folder: Path) -> Dataset:
        """The dataset a download folder holds, from its own marker file."""
        for dataset, marker in (
            (cls.FOUNDATION, "foundation_food.csv"),
            (cls.SR_LEGACY, "sr_legacy_food.csv"),
            (cls.FNDDS, "survey_fndds_food.csv"),
        ):
            if (folder / marker).exists():
                return dataset
        raise ValueError(f"{folder} is not a FoodData Central CSV download")


@dataclass
class ImportResult:
    dataset: str
    release: str
    imported: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    estimated_energy: int = 0

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1


@dataclass
class FoodRow:
    fdc_id: str
    name: str
    food_group: str | None
    nutrients: dict[int, float] = field(default_factory=dict)
    serving_g: float | None = None


def _rows(path: Path) -> Iterator[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        yield from csv.DictReader(handle)


def find_root(folder: Path) -> Path:
    """The folder holding `food.csv`: the zip unpacks into a folder of the same name."""
    if (folder / "food.csv").exists():
        return folder
    nested = [p.parent for p in folder.glob("*/food.csv")]
    if len(nested) != 1:
        raise FileNotFoundError(f"no single food.csv under {folder}")
    return nested[0]


def read_dataset(folder: Path) -> tuple[Dataset, dict[str, FoodRow]]:
    """Parse one downloaded dataset into food rows with the nutrients we store."""
    root = find_root(folder)
    dataset = Dataset.detect(root)
    groups = _food_groups(root, dataset)
    foods: dict[str, FoodRow] = {}
    for row in _rows(root / "food.csv"):
        if row["data_type"] != dataset.data_type:
            continue
        name = " ".join(row["description"].split())[:200]
        foods[row["fdc_id"]] = FoodRow(row["fdc_id"], name, groups.get(row["food_category_id"]))

    # Only whole numbers: "205.2" (carbohydrate by summation) must not overwrite 205.
    by_number = {
        int(r["nutrient_nbr"]): int(r["id"])
        for r in _rows(root / "nutrient.csv")
        if r.get("nutrient_nbr", "").isdigit()
    }
    for row in _rows(root / "food_nutrient.csv"):
        food = foods.get(row["fdc_id"])
        if food is None or not row["amount"]:
            continue
        nutrient = int(row["nutrient_id"])
        if nutrient < FIRST_NUTRIENT_ID:
            nutrient = by_number.get(nutrient, -1)
        if nutrient in WANTED_ALL:
            food.nutrients[nutrient] = float(row["amount"])

    portions = root / "food_portion.csv"
    if portions.exists():
        first: dict[str, tuple[int, float]] = {}
        for row in _rows(portions):
            food = foods.get(row["fdc_id"])
            if food is None or not row["gram_weight"]:
                continue
            seq, grams = int(row["seq_num"] or 9999), float(row["gram_weight"])
            if 0 < grams < 10_000 and (row["fdc_id"] not in first or seq < first[row["fdc_id"]][0]):
                first[row["fdc_id"]] = (seq, grams)
        for fdc_id, (_, grams) in first.items():
            foods[fdc_id].serving_g = round(grams, 1)
    return dataset, foods


def _food_groups(root: Path, dataset: Dataset) -> dict[str, str]:
    if dataset is Dataset.FNDDS:
        path = root / "wweia_food_category.csv"
        if not path.exists():
            return {}
        return {r["wweia_food_category"]: r["wweia_food_category_description"] for r in _rows(path)}
    path = root / "food_category.csv"
    return {r["id"]: r["description"] for r in _rows(path)} if path.exists() else {}


def to_record(
    food: FoodRow, dataset: Dataset, release: str, result: ImportResult
) -> dict[str, Any] | None:
    """The `nutrition.food` values for one USDA food, or None (counted) when unusable."""
    n = food.nutrients
    if any(k not in n for k in (PROTEIN, FAT, CARBS)):
        result.skip("missing_macros")
        return None
    # "By difference" can come out a hair below zero (raw chicken: -0.47 g); that's 0.
    carbs_raw = 0.0 if -1 < n[CARBS] < 0 else n[CARBS]
    protein, fat, carbs = round(n[PROTEIN], 1), round(n[FAT], 1), round(carbs_raw, 1)
    quality = dataset.quality
    kcal = next((n[k] for k in ENERGY_ORDER if k in n), None)
    if kcal is None:
        kcal = 4 * protein + 4 * carbs + 9 * fat
        quality = "estimate"
        result.estimated_energy += 1
    record = {
        "source": dataset.source,
        "source_ref": food.fdc_id,
        "source_version": release,
        "name": food.name,
        "kcal": round(kcal, 1),
        "protein_g": protein,
        "carbs_g": carbs,
        "fat_g": fat,
        "fiber_g": _maybe(n.get(FIBER)),
        "sugar_g": _maybe(n.get(SUGAR)),
        "sat_fat_g": _maybe(n.get(SAT_FAT)),
        "sodium_mg": _maybe(n.get(SODIUM)),
        "food_group": food.food_group,
        "default_serving_g": food.serving_g,
        "quality": quality,
    }
    if not _fits(record):
        result.skip("out_of_range")
        return None
    return record


def _maybe(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def _fits(r: dict[str, Any]) -> bool:
    """The `nutrition.food` CHECK constraints, so one bad row can't abort the dataset."""
    macros = (r["protein_g"], r["carbs_g"], r["fat_g"])
    optional = [r[k] for k in ("fiber_g", "sugar_g", "sat_fat_g") if r[k] is not None]
    return (
        0 <= r["kcal"] <= MAX_KCAL
        and all(0 <= v <= 100 for v in (*macros, *optional))
        and sum(macros) <= 101
        and (r["sodium_mg"] is None or 0 <= r["sodium_mg"] <= 40_000)
        and len(r["name"]) >= 1
    )


UPSERT = text("""
    INSERT INTO nutrition.food (id, source, source_ref, source_version, name, kcal, protein_g,
                                carbs_g, fat_g, fiber_g, sugar_g, sat_fat_g, sodium_mg,
                                food_group, default_serving_g, quality)
    VALUES (:id, :source, :source_ref, :source_version, :name, :kcal, :protein_g, :carbs_g,
            :fat_g, :fiber_g, :sugar_g, :sat_fat_g, :sodium_mg, :food_group,
            :default_serving_g, :quality)
    ON CONFLICT (source, source_ref) WHERE source_ref IS NOT NULL DO UPDATE SET
      source_version = EXCLUDED.source_version, name = EXCLUDED.name, kcal = EXCLUDED.kcal,
      protein_g = EXCLUDED.protein_g, carbs_g = EXCLUDED.carbs_g, fat_g = EXCLUDED.fat_g,
      fiber_g = EXCLUDED.fiber_g, sugar_g = EXCLUDED.sugar_g, sat_fat_g = EXCLUDED.sat_fat_g,
      sodium_mg = EXCLUDED.sodium_mg, food_group = EXCLUDED.food_group,
      default_serving_g = EXCLUDED.default_serving_g, quality = EXCLUDED.quality,
      archived_at = NULL, updated_at = now()
    """)
BATCH = 1000


def import_dataset(conn: Connection, folder: Path, release: str) -> ImportResult:
    """Upsert one downloaded dataset into `nutrition.food`. The caller commits."""
    dataset, foods = read_dataset(folder)
    result = ImportResult(dataset=dataset.source, release=release)
    batch: list[dict[str, Any]] = []
    for food in foods.values():
        record = to_record(food, dataset, release, result)
        if record is None:
            continue
        batch.append({"id": new_id(), **record})
        if len(batch) == BATCH:
            conn.execute(UPSERT, batch)
            batch.clear()
        result.imported += 1
    if batch:
        conn.execute(UPSERT, batch)
    return result
