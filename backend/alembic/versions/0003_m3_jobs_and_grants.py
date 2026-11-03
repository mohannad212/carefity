"""Job results, and what the nutrition imports and barcode lookups need (M3 S2).

- `ops.job.result`: what a job produced. Cron runs record their counts there (prd/11 §6), and
  `GET /jobs/{id}` returns it (prd/02 §5.14). Nullable with no default, so adding it rewrites
  nothing.
- `MAINTAIN` on `nutrition.food` and `food_barcode` for `app_worker`: the weekly Open Food
  Facts import runs `ANALYZE` after merging a million rows (prd/03 §7.1). Postgres 17's
  `MAINTAIN` allows that without making the worker an owner.
- `nutrition.save_off_product`: a barcode found by the one live Open Food Facts lookup is saved
  during the request (prd/02 §5.6), but the API may only create its own foods (row-level
  security). This owner-run function can only insert an Open Food Facts product and its
  barcode, the same row the weekly import would write, and never changes an existing one.

Revision ID: 0003_m3_jobs_and_grants
Revises: 0002_food_kcal_limit
Create Date: 2026-11-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_m3_jobs_and_grants"
down_revision: str | None = "0002_food_kcal_limit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("ALTER TABLE ops.job ADD COLUMN IF NOT EXISTS result jsonb")
    op.execute("GRANT MAINTAIN ON nutrition.food, nutrition.food_barcode TO app_worker")
    op.execute("""
        CREATE OR REPLACE FUNCTION nutrition.save_off_product(
            p_id uuid, p_gtin text, p_name text, p_brand text, p_kcal numeric,
            p_protein_g numeric, p_carbs_g numeric, p_fat_g numeric, p_fiber_g numeric,
            p_sugar_g numeric, p_sat_fat_g numeric, p_sodium_mg numeric, p_food_group text,
            p_default_serving_g numeric, p_quality text)
          RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, pg_temp AS $$
        DECLARE saved uuid;
        BEGIN
          IF p_quality NOT IN ('label', 'estimate') THEN
            RAISE EXCEPTION 'an Open Food Facts product is label data or an estimate';
          END IF;
          INSERT INTO nutrition.food (id, source, source_ref, source_version, name, brand,
                                      kcal, protein_g, carbs_g, fat_g, fiber_g, sugar_g,
                                      sat_fat_g, sodium_mg, food_group, default_serving_g,
                                      quality)
          VALUES (p_id, 'off', p_gtin, 'live', p_name, p_brand, p_kcal, p_protein_g,
                  p_carbs_g, p_fat_g, p_fiber_g, p_sugar_g, p_sat_fat_g, p_sodium_mg,
                  p_food_group, p_default_serving_g, p_quality)
          ON CONFLICT (source, source_ref) WHERE source_ref IS NOT NULL DO NOTHING;
          SELECT id INTO saved FROM nutrition.food WHERE source = 'off' AND source_ref = p_gtin;
          INSERT INTO nutrition.food_barcode (gtin, food_id) VALUES (p_gtin, saved)
          ON CONFLICT (gtin) DO NOTHING;
          RETURN saved;
        END $$
        """)
    op.execute("""REVOKE EXECUTE ON FUNCTION nutrition.save_off_product(uuid, text, text, text,
        numeric, numeric, numeric, numeric, numeric, numeric, numeric, numeric, text, numeric,
        text) FROM PUBLIC""")
    op.execute("""GRANT EXECUTE ON FUNCTION nutrition.save_off_product(uuid, text, text, text,
        numeric, numeric, numeric, numeric, numeric, numeric, numeric, numeric, text, numeric,
        text) TO app_api, app_worker""")
    op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("""DROP FUNCTION IF EXISTS nutrition.save_off_product(uuid, text, text, text,
        numeric, numeric, numeric, numeric, numeric, numeric, numeric, numeric, text, numeric,
        text)""")
    op.execute("REVOKE MAINTAIN ON nutrition.food, nutrition.food_barcode FROM app_worker")
    op.execute("ALTER TABLE ops.job DROP COLUMN IF EXISTS result")
    op.execute("RESET ROLE")
