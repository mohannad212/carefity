"""
app/nutrition/label_map.py
==========================

WHY THIS FILE EXISTS
--------------------
The classifier answers with a label (`food101/grilled_salmon`); the meal log needs a food
with nutrition. `nutrition.label_food_map` holds that translation, keyed by label and
cooking method (prd/01 §5.3, prd/03 §4). This module fills it once from the imported USDA
rows (`seed`) and proves after every import that it still works (`check`).

HOW IT WORKS
------------
**Seeding** reuses GP2's hard-won query map (`app/integrations/usda_query_map.py`), now
against our own rows instead of USDA's search API:

1. **Candidates:** foods whose name contains every required word. The dish name is tried
   first ("pad thai"), then GP2's override term ("noodles rice"), then its first word.
   Words match whole, singular or plural, so "egg" finds "eggs" but not "eggplant".
2. **Ranking** (GP2 M5's order, plus FNDDS):
   1. the preparation matches, when one is asked for ("dry heat" counts as grilled);
   2. not raw, unless the dish is eaten raw (a steak photo isn't raw beef);
   3. **composite dishes prefer FNDDS** (F12): USDA builds those from recipes as eaten,
      while SR Legacy's lasagna is a frozen entrée. Everything else prefers lab data;
   4. trigram similarity to the term, then the shorter, more generic name.
3. **Rows:** `'none'` is the label's default food, using the method in its own name
   (`grilled_salmon` defaults to grilled). A method row is kept only when it changes the
   food, so the picker never offers a choice that changes nothing (prd/03 §4). Composite
   dishes get no method rows at all.

**The check** fails when an active label has no default row, or a row points at an
archived food, or a composite dish that should resolve to FNDDS doesn't.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text

from app.integrations.usda_query_map import (
    METHOD_DESCRIPTION_HINTS,
    USDA_QUERY_OVERRIDES,
    base_term,
)

USDA_SOURCES = ["usda_foundation", "usda_sr_legacy", "usda_fndds"]
METHODS = ("raw", "grilled", "fried", "baked", "boiled", "steamed", "roasted", "sauteed")
HINTS: dict[str, tuple[str, ...]] = {
    **METHOD_DESCRIPTION_HINTS,
    "sauteed": ("sauteed", "stir-fried", "stir fried"),
}
NAME_ADJECTIVES = frozenset({"grilled", "fried", "baked", "roasted", "boiled", "steamed", "raw"})

# Mixed dishes: FNDDS first, and no cooking-method picker (a method changes nothing for a
# composite dish, prd/03 §4).
COMPOSITE = frozenset(
    {
        "bibimbap", "breakfast_burrito", "caesar_salad", "caprese_salad", "chicken_curry",
        "chicken_quesadilla", "chicken_wings", "club_sandwich", "croque_madame",
        "eggs_benedict", "fish_and_chips", "fried_rice", "greek_salad",
        "grilled_cheese_sandwich", "hamburger", "hot_and_sour_soup", "hot_dog",
        "huevos_rancheros", "lasagna", "lobster_roll_sandwich", "macaroni_and_cheese",
        "nachos", "pad_thai", "paella", "pho", "pizza", "poutine", "pulled_pork_sandwich",
        "ramen", "ravioli", "risotto", "shrimp_and_grits", "spaghetti_bolognese",
        "spaghetti_carbonara", "spring_rolls", "sushi", "tacos",
    }
)  # fmt: skip
# Composite dishes FNDDS is known to cover; the check fails if one stops resolving there (F12).
FNDDS_EXPECTED = frozenset({"lasagna", "pad_thai", "fried_rice", "macaroni_and_cheese"})
# Dishes eaten raw, where a "raw" description is the right food.
RAW_DISHES = frozenset(
    {
        "beef_carpaccio", "beef_tartare", "caesar_salad", "caprese_salad", "ceviche",
        "greek_salad", "guacamole", "oysters", "sashimi", "seaweed_salad", "tuna_tartare",
    }
)  # fmt: skip
# Defaults reviewed by hand against the import (scripts/label_map_check.py --report), for
# the labels the ranking gets wrong: a dish USDA doesn't have under its own name, or one where
# the best text match is the wrong food ("Fish broth" for sashimi). Pinned by exact name, so a
# release that renames or drops one fails the check instead of silently changing the food.
PINNED: dict[str, tuple[str, str]] = {
    "apple_pie": ("usda_sr_legacy", "Pie, apple, prepared from recipe"),
    "baby_back_ribs": ("usda_fndds", "Pork, ribs"),
    "beet_salad": ("usda_sr_legacy", "Beets, cooked, boiled, drained"),
    "breakfast_burrito": (
        "usda_sr_legacy",
        "Fast foods, breakfast burrito, with egg, cheese, and sausage",
    ),
    "carrot_cake": ("usda_fndds", "Cake or cupcake, carrot"),
    "cheese_plate": ("usda_fndds", "Cheese, NFS"),
    "clam_chowder": ("usda_sr_legacy", "Soup, clam chowder, new england, canned, ready-to-serve"),
    "donuts": (
        "usda_sr_legacy",
        "Doughnuts, yeast-leavened, glazed, enriched (includes honey buns)",
    ),
    "dumplings": ("usda_fndds", "Wonton, dumpling or pot sticker, steamed"),
    "fish_and_chips": (
        "usda_sr_legacy",
        "Restaurant, family style, fish fillet, battered or breaded, fried",
    ),
    "french_fries": ("usda_fndds", "Potato, french fries, from fresh, fried"),
    "french_toast": (
        "usda_sr_legacy",
        "French toast, prepared from recipe, made with low fat (2%) milk",
    ),
    "frozen_yogurt": ("usda_fndds", "Frozen yogurt, NFS"),
    "gnocchi": ("usda_fndds", "Gnocchi, potato"),
    "gyoza": ("usda_fndds", "Wonton, dumpling or pot sticker, fried"),
    "ice_cream": ("usda_fndds", "Ice cream, NFS"),
    "lasagna": ("usda_fndds", "Lasagna with meat"),
    "lobster_bisque": ("usda_fndds", "Soup, bisque"),
    "lobster_roll_sandwich": ("usda_fndds", "Lobster salad"),
    "onion_rings": (
        "usda_foundation",
        "Onion rings, breaded, par fried, frozen, prepared, heated in oven",
    ),
    "pancakes": ("usda_fndds", "Pancakes, plain"),
    "panna_cotta": ("usda_sr_legacy", "Desserts, flan, caramel custard, prepared-from-recipe"),
    "pho": ("usda_fndds", "Soup, pho, with meat"),
    "pizza": ("usda_fndds", "Pizza, cheese, from restaurant or fast food, NS as to type of crust"),
    "pulled_pork_sandwich": ("usda_fndds", "Barbecue pork sandwich, on white bun"),
    "risotto": ("usda_fndds", "Rice, white, cooked, made with butter"),
    "sashimi": ("usda_foundation", "Fish, salmon, Atlantic, farm raised, raw"),
    "scallops": ("usda_fndds", "Scallops, baked or broiled"),
    "spaghetti_bolognese": ("usda_fndds", "Pasta with tomato-based sauce and meat, home recipe"),
    "spaghetti_carbonara": ("usda_fndds", "Macaroni or noodles with cheese and egg"),
    "steak": ("usda_fndds", "Steak, NS as to type of meat, NS as to fat eaten"),
    "takoyaki": ("usda_sr_legacy", "Mollusks, octopus, common, cooked, moist heat"),
}
# The labels that get a cooking-method picker, and where their variants live in USDA (name
# prefixes). A method changes nutrition only when USDA has the same food under several
# preparations (prd/03 §4). Every other label, a composite dish or a dish defined by its
# preparation, gets no picker, so the app never offers a choice that changes nothing.
METHOD_FOODS: dict[str, tuple[str, ...]] = {
    "baby_back_ribs": ("pork, fresh, spareribs", "pork, fresh, backribs", "pork, ribs"),
    "dumplings": ("wonton, dumpling or pot sticker",),
    "edamame": ("soybeans, green", "edamame"),
    "filet_mignon": ("beef, tenderloin",),
    "french_fries": ("potato, french fries",),
    "fried_calamari": ("calamari", "mollusks, squid"),
    "grilled_salmon": ("fish, salmon", "salmon,"),
    "gyoza": ("wonton, dumpling or pot sticker",),
    "mussels": ("mussels", "mollusks, mussel"),
    "oysters": ("oysters,", "mollusks, oyster"),
    "pork_chop": ("pork, chop", "pork, fresh, loin, center rib (chops)", "pork chop"),
    "prime_rib": ("beef, rib, whole",),
    "scallops": ("scallops,", "mollusks, scallop"),
}
# Food-101 spellings USDA doesn't use, for the dish-name search.
DISH_SPELLING = {"omelette": "omelet", "donuts": "doughnut", "cup_cakes": "cupcake"}

CANDIDATE_SQL = """
    SELECT id, name, source, quality, word_similarity(:term, search_name) AS similarity
      FROM nutrition.food
     WHERE source = ANY(:sources) AND archived_at IS NULL AND {words}
     ORDER BY similarity DESC, char_length(name)
     LIMIT 200
    """


@dataclass(frozen=True)
class Candidate:
    id: Any
    name: str
    source: str
    quality: str
    similarity: float


def find(conn: Connection, words: list[str]) -> list[Candidate]:
    """Foods whose search name has every word at a word start."""
    words = [w for w in words if w]
    if not words:
        return []
    clauses = " AND ".join(f"search_name ~ :w{i}" for i in range(len(words)))
    params: dict[str, Any] = {f"w{i}": word_pattern(w) for i, w in enumerate(words)}
    params.update(term=" ".join(words), sources=USDA_SOURCES)
    rows = conn.execute(text(CANDIDATE_SQL.format(words=clauses)), params)
    return [Candidate(*row) for row in rows]


def word_pattern(word: str) -> str:
    """A whole word, singular or plural: 'tacos' and 'taco' both match 'Taco, beef'."""
    stem = word[:-1] if word.endswith("s") and not word.endswith("ss") and len(word) > 3 else word
    return rf"\m{re.escape(stem)}(s|es)?\M"


def find_exact(conn: Connection, source: str, name: str) -> list[Candidate]:
    query = text("""SELECT id, name, source, quality, 1.0 FROM nutrition.food
                     WHERE source = :source AND name = :name AND archived_at IS NULL""")
    return [Candidate(*row) for row in conn.execute(query, {"source": source, "name": name})]


def find_prefixed(conn: Connection, prefixes: tuple[str, ...]) -> list[Candidate]:
    """USDA foods whose name starts with one of `prefixes` (lower case)."""
    query = text("""SELECT id, name, source, quality, 1.0 FROM nutrition.food
                     WHERE source = ANY(:sources) AND archived_at IS NULL
                       AND lower(name) LIKE ANY(:patterns)""")
    patterns = [p.replace("%", r"\%") + "%" for p in prefixes]
    rows = conn.execute(query, {"sources": USDA_SOURCES, "patterns": patterns})
    return [Candidate(*row) for row in rows]


def _words(term: str) -> list[str]:
    return list(dict.fromkeys(term.lower().replace("_", " ").split()))


def dish_words(label: str) -> list[str]:
    """The dish's own name, without a cooking adjective: 'grilled_salmon' -> ['salmon']."""
    name = DISH_SPELLING.get(label, label)
    kept = [w for w in _words(name) if w not in NAME_ADJECTIVES and w not in {"and", "with"}]
    return kept or _words(name)


def name_method(label: str) -> str | None:
    """The label's own cooking method: from its name, or raw for dishes eaten raw."""
    if label in RAW_DISHES:
        return "raw"
    return next((w for w in label.split("_") if w in NAME_ADJECTIVES), None)


def candidates(conn: Connection, label: str) -> tuple[list[Candidate], list[str]]:
    """The candidate pool for a label and the words that found it: the dish name, GP2's
    override term, then the override's first word."""
    term = _words(base_term(label))
    for words in (dish_words(label), term, term[:1]):
        if found := find(conn, words):
            return found, words
    return [], []


def matches(name: str, method: str | None) -> bool:
    """Whether a USDA name describes `method`, by whole words ("raw" isn't in "strawberry")."""
    lowered = name.lower()
    hints = HINTS.get(method or "", ())
    return any(re.search(rf"\b{re.escape(h)}\b", lowered) for h in hints)


# An all-caps brand ("DENNY'S, french fries") or a restaurant or baby-food row.
BRAND = re.compile(r"^[A-Z][A-Z'&.\- ]{2,}(,| [A-Z]{2})")
NOT_GENERIC = ("fast foods", "babyfood", "restaurant", "school lunch", "infant formula")


def _branded(name: str) -> bool:
    """Never a generic default: a brand, a restaurant item or baby food."""
    return bool(BRAND.match(name)) or name.lower().startswith(NOT_GENERIC)


def rank(label: str, pool: list[Candidate], method: str | None) -> list[Candidate]:
    composite = label in COMPOSITE
    first = dish_words(label)[0]
    head = first[:-1] if first.endswith("s") and len(first) > 3 else first

    def key(c: Candidate) -> tuple[Any, ...]:
        lowered = c.name.lower()
        raw = matches(lowered, "raw") and method != "raw" and label not in RAW_DISHES
        preferred = c.source == "usda_fndds" if composite else c.quality == "lab"
        return (
            not matches(c.name, method),
            _branded(c.name),
            raw,
            not lowered.startswith(head),  # "Pancakes, plain" before "Potato pancakes"
            not preferred,
            ", nfs" not in lowered,  # FNDDS's generic "not further specified" row
            -c.similarity,
            len(c.name),
        )

    return sorted(pool, key=key)


def plan_rows(conn: Connection, label: str) -> dict[str, Candidate]:
    """The (cooking_method -> food) rows a label should have."""
    pool, words = candidates(conn, label)
    own = name_method(label)
    if label in PINNED:
        source, name = PINNED[label]
        pinned = [c for c in find_exact(conn, source, name)]
        if not pinned:
            return {}
        default = pinned[0]
    elif pool:
        default = rank(label, pool, own)[0]
    else:
        return {}
    rows = {"none": default}
    if label not in METHOD_FOODS:
        return rows
    method_pool = find_prefixed(conn, METHOD_FOODS[label])
    for method in METHODS:
        fitting = [c for c in method_pool if matches(c.name, method)]
        if not fitting:
            continue
        best = rank(label, fitting, method)[0]
        if best.id != default.id or method == own:
            rows[method] = best
    return rows


INSERT_ROW = text("""
    INSERT INTO nutrition.label_food_map (label_key, cooking_method, food_id, mapped_by)
    VALUES (:label_key, :method, :food_id, 'curated')
    ON CONFLICT (label_key, cooking_method) DO NOTHING
    """)


def seed(conn: Connection, taxonomy: str = "food101") -> dict[str, dict[str, Candidate]]:
    """Map every active label of `taxonomy` that has no rows yet. Existing rows are kept."""
    labels = conn.execute(
        text("""SELECT key FROM ml.label l WHERE taxonomy = :t AND is_active
                  AND NOT EXISTS (SELECT 1 FROM nutrition.label_food_map m
                                   WHERE m.label_key = l.key)
                ORDER BY key"""),
        {"t": taxonomy},
    ).scalars()
    planned: dict[str, dict[str, Candidate]] = {}
    for key in list(labels):
        rows = plan_rows(conn, key.split("/", 1)[1])
        planned[key] = rows
        for method, food in rows.items():
            conn.execute(INSERT_ROW, {"label_key": key, "method": method, "food_id": food.id})
    return planned


CHECK_SQL = text("""
    SELECT l.key,
           bool_or(m.cooking_method = 'none') AS has_default,
           count(*) FILTER (WHERE f.archived_at IS NOT NULL) AS archived,
           max(f.source) FILTER (WHERE m.cooking_method = 'none') AS default_source
      FROM ml.label l
      LEFT JOIN nutrition.label_food_map m ON m.label_key = l.key
      LEFT JOIN nutrition.food f ON f.id = m.food_id
     WHERE l.is_active
     GROUP BY l.key
     ORDER BY l.key
    """)


def mapped_labels(conn: Connection) -> set[str]:
    """The labels that have at least one row now."""
    query = text("SELECT DISTINCT label_key FROM nutrition.label_food_map")
    return set(conn.execute(query).scalars())


def check(conn: Connection, labels: set[str] | None = None) -> list[str]:
    """Every problem with the map, as readable lines; empty means every label resolves.

    With `labels`, only those are checked: an import checks the labels that resolved before
    it, so a first import (before anything is seeded) can still commit.
    """
    problems = []
    for row in conn.execute(CHECK_SQL):
        if labels is not None and row.key not in labels:
            continue
        name = row.key.split("/", 1)[1]
        if not row.has_default:
            problems.append(f"{row.key}: no default food")
        if row.archived:
            problems.append(f"{row.key}: {row.archived} row(s) point at an archived food")
        if name in FNDDS_EXPECTED and row.key.startswith("food101/"):
            if row.default_source != "usda_fndds":
                problems.append(f"{row.key}: expected an FNDDS dish, got {row.default_source}")
    return problems


REPORT_SQL = text("""
    SELECT m.label_key, m.cooking_method, f.name, f.source, f.kcal
      FROM nutrition.label_food_map m JOIN nutrition.food f ON f.id = m.food_id
     ORDER BY m.label_key, m.cooking_method <> 'none', m.cooking_method
    """)


def report(conn: Connection) -> list[str]:
    """One line per row, for review: label, method, the food it resolves to."""
    return [
        f"{r.label_key:42} {r.cooking_method:8} {r.source:16} {float(r.kcal):6.1f}  {r.name}"
        for r in conn.execute(REPORT_SQL)
    ]


__all__ = ["USDA_QUERY_OVERRIDES", "check", "mapped_labels", "report", "seed"]
