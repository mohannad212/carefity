"""
app/db/queries/foods.py
=======================

WHY THIS FILE EXISTS
--------------------
Logging a meal starts with finding the food: by typing (Q20), by scanning a barcode (Q21), by
the photo's label (Q22), or from what the user ate recently (Q23). These run while the user
waits on the Log screen.

HOW IT WORKS
------------
- **Q20, search** (prd/01 §5.1): two cheap queries joined with `UNION ALL`, never one query
  with `OR owner_user_id = :me`. The trigram index is partial (shared, non-branded foods
  only), and an `OR` would stop the planner using it. The user's own foods match by prefix
  through `ix_food__owner`. Branded Open Food Facts rows are searched only when the user
  asks for brands, through their own partial index (prd/03 §8).
- **Q21, barcode:** every code is normalised to a 14-digit GTIN before lookup, so a UPC-A,
  an EAN-13 and a GTIN-14 for the same product find one row.
- **Q22, label to food:** the `label_food_map` primary key, falling back to the label's
  `'none'` cooking method when the chosen method isn't mapped.
- **Q23, recent foods:** `ix_user_food_recent__user_last`.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Connection, Row, text

FOOD_COLUMNS = """id, name, brand, kcal, protein_g, carbs_g, fat_g, fiber_g, is_liquid,
                  default_serving_g, source, quality"""

# Q20 (prd/01 §5.1, §12.2). word_similarity's %> operator is index-backed by gin_trgm_ops.
Q20_SEARCH = text(f"""
    (SELECT {FOOD_COLUMNS}, 1.0::real AS score FROM nutrition.food
      WHERE owner_user_id = :user_id AND archived_at IS NULL
        AND search_name LIKE :prefix || '%'
      ORDER BY search_name
      LIMIT 10)
    UNION ALL
    (SELECT {FOOD_COLUMNS}, word_similarity(:query, search_name) AS score FROM nutrition.food
      WHERE owner_user_id IS NULL AND archived_at IS NULL AND source <> 'off'
        AND :query <% search_name
      ORDER BY score DESC, id
      LIMIT 25)
    """)

Q20_SEARCH_BRANDED = text(f"""
    SELECT {FOOD_COLUMNS}, word_similarity(:query, search_name) AS score FROM nutrition.food
     WHERE source = 'off' AND archived_at IS NULL AND :query <% search_name
     ORDER BY score DESC, id
     LIMIT 25
    """)

Q21_BARCODE = text(f"""
    SELECT {FOOD_COLUMNS} FROM nutrition.food_barcode b JOIN nutrition.food f ON f.id = b.food_id
     WHERE b.gtin = :gtin AND f.archived_at IS NULL
    """)

Q22_LABEL_FOOD = text(f"""
    SELECT m.cooking_method, {", ".join("f." + c.strip() for c in FOOD_COLUMNS.split(","))}
      FROM nutrition.label_food_map m JOIN nutrition.food f ON f.id = m.food_id
     WHERE m.label_key = :label_key AND m.cooking_method IN (:cooking_method, 'none')
     ORDER BY m.cooking_method = :cooking_method DESC
     LIMIT 1
    """)

Q23_RECENT = text(f"""
    SELECT r.last_used_at, r.use_count, r.last_quantity_g,
           {", ".join("f." + c.strip() for c in FOOD_COLUMNS.split(","))}
      FROM nutrition.user_food_recent r JOIN nutrition.food f ON f.id = r.food_id
     WHERE r.user_id = :user_id AND f.archived_at IS NULL
     ORDER BY r.last_used_at DESC
     LIMIT :limit
    """)


class InvalidBarcodeError(ValueError):
    """Not a UPC-A, EAN-8, EAN-13 or GTIN-14, or the check digit is wrong."""


def normalise_gtin(code: str) -> str:
    """Return the 14-digit GTIN for a UPC-A, EAN-8, EAN-13 or GTIN-14, after the check digit."""
    digits = code.strip()
    if not digits.isdigit() or len(digits) not in (8, 12, 13, 14):
        raise InvalidBarcodeError(f"{code!r} is not a GTIN")
    gtin = digits.zfill(14)
    body, check = gtin[:-1], int(gtin[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(body))
    if (10 - total % 10) % 10 != check:
        raise InvalidBarcodeError(f"{code!r} has a wrong check digit")
    return gtin


def search(
    conn: Connection, user_id: uuid.UUID, query: str, branded: bool = False
) -> list[Row[Any]]:
    """Q20: the user's own foods by prefix, then shared foods by trigram similarity.

    With `branded`, the Open Food Facts products are searched instead of generic foods.
    """
    needle = query.strip().lower()
    if branded:
        return list(conn.execute(Q20_SEARCH_BRANDED, {"query": needle}))
    params = {"user_id": user_id, "query": needle, "prefix": _like_escape(needle)}
    return list(conn.execute(Q20_SEARCH, params))


def by_barcode(conn: Connection, code: str) -> Row[Any] | None:
    """Q21: the food behind a scanned barcode. Raises InvalidBarcodeError for a bad code."""
    return conn.execute(Q21_BARCODE, {"gtin": normalise_gtin(code)}).one_or_none()


def for_label(conn: Connection, label_key: str, cooking_method: str = "none") -> Row[Any] | None:
    """Q22: the food a model label means, for the cooking method or else the label's default."""
    params = {"label_key": label_key, "cooking_method": cooking_method}
    return conn.execute(Q22_LABEL_FOOD, params).one_or_none()


def recent(conn: Connection, user_id: uuid.UUID, limit: int = 20) -> list[Row[Any]]:
    """Q23: the user's recently logged foods, most recent first."""
    return list(conn.execute(Q23_RECENT, {"user_id": user_id, "limit": limit}))


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
