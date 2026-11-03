"""
app/nutrition/catalogue.py
==========================

WHY THIS FILE EXISTS
--------------------
The food catalogue's behaviour in one place: how search ranks (prd/03 §8), how a portion
becomes nutrients, and how custom foods and recipes are created and edited (prd/02 §5.6,
FR-N8). The meal write path (S4) uses the same `nutrients_for` as the preview, so the live
numbers under the portion slider and the numbers saved in the log can't differ.

HOW IT WORKS
------------
- **Search:** the query is normalised (lower case, accents removed, whitespace collapsed,
  2–60 characters). Q20 finds the user's own foods by prefix and shared foods by trigram
  similarity; branded Open Food Facts rows join only when the query names a known brand or the
  user asks for brands. Each result is then scored:

      word_similarity + 0.30·(in the user's recent foods) + 0.10·(lab data)
                      − 0.15·(FNDDS, when a lab food with the same head is also listed)

  "The same head" is the part of the name before the first comma: "Rice, white, cooked" from
  FNDDS and "Rice, white, long-grain, cooked" from SR Legacy describe the same food, and the
  lab measurement wins.
- **Order:** names whose head is the query or its plural come first ("Apples, raw" for
  "apple", which `word_similarity` scores below "Apple juice" only because of the plural);
  then the score; then names that start with the query, generic rows over baby food and
  restaurant items, and shorter names, since every name containing the query ties at 1.0.
- **Brands** are the distinct `brand` values of imported products, normalised the same way and
  cached in memory for an hour. A query names a brand when one of its 1–3 word runs is one.
- **Nutrients for a portion:** per-100 g values × grams / 100, rounded to 0.1.
- **Recipes:** the per-100 g values are the quantity-weighted average of the ingredients'
  values, computed when the recipe is saved and stored on its `food` row, so logging a recipe
  costs the same as logging any food (prd/01 §5.7).
"""

from __future__ import annotations

import time
import unicodedata
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Row, text

from app.db.queries import foods

MIN_QUERY, MAX_QUERY = 2, 60
RECENT_BONUS, LAB_BONUS, FNDDS_PENALTY = 0.30, 0.10, 0.15
BRAND_CACHE_SECONDS = 3600.0
NUTRIENTS = ("kcal", "protein_g", "carbs_g", "fat_g", "fiber_g")
PER_100G = ("kcal", "protein_g", "carbs_g", "fat_g", "fiber_g", "sugar_g", "sat_fat_g", "sodium_mg")


class InvalidQuery(ValueError):
    """A search query outside 2–60 characters after normalising."""


class CatalogueError(ValueError):
    """A request the catalogue can't apply; `code` is the API error code."""

    def __init__(self, code: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = details or {}


def normalise(query: str) -> str:
    """Lower case, accents removed, whitespace collapsed: the shape of `search_name`."""
    decomposed = unicodedata.normalize("NFKD", query.lower())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(plain.split())


def _brand_key(value: str) -> str:
    """'Uncle Ben's' -> 'uncle bens', 'Coca-Cola' -> 'coca cola'."""
    plain = normalise(value).replace("'", "").replace("\u2019", "")
    return " ".join("".join(c if c.isalnum() else " " for c in plain).split())


class BrandIndex:
    """The brands of imported products, to tell "coca cola" from "cola"."""

    def __init__(self) -> None:
        self._brands: frozenset[str] = frozenset()
        self._loaded_at = -BRAND_CACHE_SECONDS

    def brands(self, conn: Connection) -> frozenset[str]:
        if time.monotonic() - self._loaded_at > BRAND_CACHE_SECONDS:
            rows = conn.execute(text("""SELECT DISTINCT brand FROM nutrition.food
                                         WHERE source = 'off' AND brand IS NOT NULL
                                           AND archived_at IS NULL"""))
            self._brands = frozenset(k for (b,) in rows if (k := _brand_key(b)))
            self._loaded_at = time.monotonic()
        return self._brands

    def forget(self) -> None:
        self._loaded_at = -BRAND_CACHE_SECONDS

    def names_a_brand(self, conn: Connection, query: str) -> bool:
        words = _brand_key(query).split()
        brands = self.brands(conn)
        runs = (" ".join(words[i : i + n]) for n in (1, 2, 3) for i in range(len(words) - n + 1))
        return any(run in brands for run in runs)


BRANDS = BrandIndex()


@dataclass(frozen=True)
class Scored:
    row: Row[Any]
    score: float
    recent: bool


def search(
    conn: Connection, user_id: uuid.UUID, query: str, branded: bool = False, limit: int = 25
) -> list[Scored]:
    """FR-N7: the user's foods and shared foods, ranked by prd/03 §8."""
    needle = normalise(query)
    if not MIN_QUERY <= len(needle) <= MAX_QUERY:
        raise InvalidQuery(query)
    rows = list(foods.search(conn, user_id, needle))  # 10 own + 25 shared, best first
    if branded or BRANDS.names_a_brand(conn, needle):
        rows += foods.search(conn, user_id, needle, branded=True)
    recent = {r.id for r in foods.recent(conn, user_id, limit=100)}
    lab_heads = {_head(r.name) for r in rows if r.quality == "lab"}
    seen: set[uuid.UUID] = set()
    scored = []
    for r in rows:
        if r.id in seen:
            continue
        seen.add(r.id)
        score = float(r.score)
        score += RECENT_BONUS * (r.id in recent)
        score += LAB_BONUS * (r.quality == "lab")
        score -= FNDDS_PENALTY * (r.source == "usda_fndds" and _head(r.name) in lab_heads)
        scored.append(Scored(r, round(score, 4), r.id in recent))
    heads = {needle, needle + "s", needle + "es"}

    def order(s: Scored) -> tuple[Any, ...]:
        name = normalise(s.row.name)
        return (
            _head(s.row.name) not in heads,  # "Apples, raw" before "Apple juice" for "apple"
            -s.score,
            not name.startswith(needle),
            _not_generic(name),
            len(name),
            str(s.row.id),
        )

    scored.sort(key=order)
    return scored[:limit]


def _not_generic(name: str) -> bool:
    """Baby food, restaurant and fast-food rows sort after generic foods on a tie."""
    return name.startswith(("babyfood", "fast foods", "restaurant", "school lunch"))


def _head(name: str) -> str:
    return normalise(name.split(",")[0])


# ---- portions ----


def nutrients_for(per_100g: Any, quantity_g: float) -> dict[str, float | None]:
    """The nutrients in `quantity_g` of a food whose per-100 g values are on `per_100g`."""
    out: dict[str, float | None] = {}
    for key in NUTRIENTS:
        value = getattr(per_100g, key)
        out[key] = None if value is None else round(float(value) * quantity_g / 100, 1)
    return out


def totals(items: Iterable[dict[str, float | None]]) -> dict[str, float]:
    sums = dict.fromkeys(NUTRIENTS, 0.0)
    for item in items:
        for key in NUTRIENTS:
            sums[key] += item[key] or 0.0
    return {k: round(v, 1) for k, v in sums.items()}


VISIBLE_FOODS = text("""
    SELECT id, name, brand, kcal, protein_g, carbs_g, fat_g, fiber_g, sugar_g, sat_fat_g,
           sodium_mg, is_liquid, default_serving_g, source, quality, owner_user_id, archived_at
      FROM nutrition.food WHERE id = ANY(:ids)
    """)


def visible_foods(conn: Connection, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Row[Any]]:
    """The foods the signed-in user can see (shared, or their own), by id."""
    wanted = list(set(ids))
    return {r.id: r for r in conn.execute(VISIBLE_FOODS, {"ids": wanted})} if wanted else {}


def food(conn: Connection, food_id: uuid.UUID) -> Row[Any] | None:
    return visible_foods(conn, [food_id]).get(food_id)


# ---- custom foods and recipes (FR-N8) ----


@dataclass
class Ingredient:
    food_id: uuid.UUID
    quantity_g: float


def recipe_per_100g(
    ingredients: Sequence[Ingredient], found: dict[uuid.UUID, Row[Any]]
) -> dict[str, float | None]:
    """The quantity-weighted average of the ingredients' per-100 g values."""
    total_g = sum(i.quantity_g for i in ingredients)
    out: dict[str, float | None] = {}
    for key in PER_100G:
        values = [getattr(found[i.food_id], key) for i in ingredients]
        if key in ("kcal", "protein_g", "carbs_g", "fat_g"):
            values = [v or 0 for v in values]
        elif any(v is None for v in values):
            out[key] = None  # unknown for one ingredient: unknown for the recipe
            continue
        weighted = sum(float(v) * i.quantity_g for v, i in zip(values, ingredients, strict=True))
        out[key] = round(weighted / total_g, 1)
    return out


INSERT_FOOD = text("""
    INSERT INTO nutrition.food (id, source, owner_user_id, name, brand, kcal, protein_g,
                                carbs_g, fat_g, fiber_g, sugar_g, sat_fat_g, sodium_mg,
                                is_liquid, default_serving_g, quality)
    VALUES (:id, :source, :owner, :name, :brand, :kcal, :protein_g, :carbs_g, :fat_g, :fiber_g,
            :sugar_g, :sat_fat_g, :sodium_mg, :is_liquid, :default_serving_g, 'user')
    ON CONFLICT (id) DO NOTHING
    """)
UPDATE_FOOD = text("""
    UPDATE nutrition.food SET name = :name, brand = :brand, kcal = :kcal,
           protein_g = :protein_g, carbs_g = :carbs_g, fat_g = :fat_g, fiber_g = :fiber_g,
           sugar_g = :sugar_g, sat_fat_g = :sat_fat_g, sodium_mg = :sodium_mg,
           is_liquid = :is_liquid, default_serving_g = :default_serving_g, updated_at = now()
     WHERE id = :id AND owner_user_id = :owner
    """)
DELETE_INGREDIENTS = text("DELETE FROM nutrition.recipe_ingredient WHERE recipe_food_id = :id")
INSERT_INGREDIENT = text("""
    INSERT INTO nutrition.recipe_ingredient (recipe_food_id, position, food_id, quantity_g)
    VALUES (:recipe, :position, :food_id, :quantity_g)
    """)
INGREDIENTS = text("""
    SELECT food_id, quantity_g FROM nutrition.recipe_ingredient
     WHERE recipe_food_id = :id ORDER BY position
    """)


def _check_values(values: dict[str, Any]) -> None:
    macros = sum(values[k] or 0 for k in ("protein_g", "carbs_g", "fat_g"))
    if macros > 101:
        raise CatalogueError(
            "VALIDATION_ERROR",
            {
                "fields": [
                    {"field": "per_100g", "issue": "100 g can't hold more than 100 g of macros"}
                ]
            },
        )


def _ingredient_foods(
    conn: Connection, recipe_id: uuid.UUID, ingredients: Sequence[Ingredient]
) -> dict[uuid.UUID, Row[Any]]:
    found = visible_foods(conn, [i.food_id for i in ingredients])
    missing = [str(i.food_id) for i in ingredients if i.food_id not in found]
    if missing or any(i.food_id == recipe_id for i in ingredients):
        raise CatalogueError("FOOD_NOT_FOUND", {"food_ids": missing or [str(recipe_id)]})
    return found


def save_food(
    conn: Connection,
    user_id: uuid.UUID,
    food_id: uuid.UUID,
    fields: dict[str, Any],
    ingredients: Sequence[Ingredient] | None,
    create: bool,
) -> Row[Any]:
    """Create (`create`) or edit one of the user's custom foods or recipes.

    `fields` carries name, brand, is_liquid, default_serving_g, and for a custom food its
    per-100 g values. A recipe's values come from its ingredients instead.
    """
    existing = food(conn, food_id)
    if create and existing is not None:
        if existing.owner_user_id != user_id:
            raise CatalogueError("FOOD_NOT_FOUND", {"food_id": str(food_id)})
        return existing  # the phone retried a create with the same id
    if not create and (existing is None or existing.owner_user_id != user_id):
        raise CatalogueError("FOOD_NOT_FOUND", {"food_id": str(food_id)})
    is_recipe = ingredients is not None if existing is None else existing.source == "recipe"
    if is_recipe:
        if ingredients is None:  # an edit that leaves the ingredients alone
            rows = conn.execute(INGREDIENTS, {"id": food_id})
            ingredients = [Ingredient(r.food_id, float(r.quantity_g)) for r in rows]
        values = recipe_per_100g(ingredients, _ingredient_foods(conn, food_id, ingredients))
    else:
        values = {k: fields.get(k) for k in PER_100G}
        _check_values(values)
    row = {
        "id": food_id,
        "owner": user_id,
        "source": "recipe" if is_recipe else "custom",
        "name": fields["name"],
        "brand": fields.get("brand"),
        "is_liquid": bool(fields.get("is_liquid", False)),
        "default_serving_g": fields.get("default_serving_g"),
        **values,
    }
    conn.execute(INSERT_FOOD if create else UPDATE_FOOD, row)
    if is_recipe:
        conn.execute(DELETE_INGREDIENTS, {"id": food_id})
        for position, ingredient in enumerate(ingredients or []):
            conn.execute(
                INSERT_INGREDIENT,
                {
                    "recipe": food_id,
                    "position": position,
                    "food_id": ingredient.food_id,
                    "quantity_g": ingredient.quantity_g,
                },
            )
    saved = food(conn, food_id)
    assert saved is not None
    return saved


def ingredients_of(conn: Connection, recipe_id: uuid.UUID) -> list[Row[Any]]:
    return list(conn.execute(INGREDIENTS, {"id": recipe_id}))


ARCHIVE = text("""
    UPDATE nutrition.food SET archived_at = coalesce(archived_at, now()), updated_at = now()
     WHERE id = :id AND owner_user_id = :owner
    """)


def archive_food(conn: Connection, user_id: uuid.UUID, food_id: uuid.UUID) -> None:
    """Archive one of the user's own foods; it's never deleted, since meals may use it."""
    if conn.execute(ARCHIVE, {"id": food_id, "owner": user_id}).rowcount == 0:
        raise CatalogueError("FOOD_NOT_FOUND", {"food_id": str(food_id)})
