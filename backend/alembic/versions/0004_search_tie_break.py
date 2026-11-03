"""Rank exact food names first and break search ties by name, not id (M3 S3).

`word_similarity` scores every name containing the whole query as 1.0, so a search for "rice"
had hundreds of ties, and `nutrition.search_shared_foods` kept whichever 25 had the lowest
ids: "Flour, rice, brown" instead of "Rice, white, cooked". Now a name whose head (before the
first comma) is the query, or its plural, comes first ("Apples, raw" for "apple", which scores
below "Apple juice" only because of the plural); then the score; then names that start with
the query; then shorter, more generic names (prd/03 §8). The filter, and so the trigram index
scan (DB-12), is unchanged.

Revision ID: 0004_search_tie_break
Revises: 0003_m3_jobs_and_grants
Create Date: 2026-11-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_search_tie_break"
down_revision: str | None = "0003_m3_jobs_and_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTION = """
CREATE OR REPLACE FUNCTION nutrition.search_shared_foods(p_query text, p_branded boolean,
                                                         p_limit integer)
  RETURNS TABLE (id uuid, name text, brand text, kcal numeric, protein_g numeric,
                 carbs_g numeric, fat_g numeric, fiber_g numeric, is_liquid boolean,
                 default_serving_g numeric, source text, quality text, score real)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT * FROM (
    SELECT f.id, f.name, f.brand, f.kcal, f.protein_g, f.carbs_g, f.fat_g, f.fiber_g,
           f.is_liquid, f.default_serving_g, f.source, f.quality,
           public.word_similarity(p_query, f.search_name)
      FROM nutrition.food f
     WHERE NOT p_branded AND f.owner_user_id IS NULL AND f.archived_at IS NULL
       AND f.source <> 'off' AND p_query OPERATOR(public.<%) f.search_name
     ORDER BY {order} f.id
     LIMIT p_limit) generic
  UNION ALL
  SELECT * FROM (
    SELECT f.id, f.name, f.brand, f.kcal, f.protein_g, f.carbs_g, f.fat_g, f.fiber_g,
           f.is_liquid, f.default_serving_g, f.source, f.quality,
           public.word_similarity(p_query, f.search_name)
      FROM nutrition.food f
     WHERE p_branded AND f.source = 'off' AND f.archived_at IS NULL
       AND p_query OPERATOR(public.<%) f.search_name
     ORDER BY {order} f.id
     LIMIT p_limit) branded
$$
"""
HEAD_IS_QUERY = "split_part(f.search_name, ',', 1) IN (p_query, p_query || 's', p_query || 'es')"
ORDER = f"""({HEAD_IS_QUERY}) DESC, 13 DESC, (f.search_name LIKE p_query || '%') DESC,
    char_length(f.name),"""


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute(FUNCTION.format(order=ORDER))
    op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute(FUNCTION.format(order="13 DESC,"))
    op.execute("RESET ROLE")
