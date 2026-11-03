"""What POST /recognitions needs (M3 S6).

- `identity.app_user.ai_food_fallback`: the "Use AI to identify unusual foods" setting
  (prd/03 §3.5, §5.6), default on. A constant default, so adding it rewrites nothing.
- `nutrition.cache_llm_label`: when the fallback names a dish, its `llm/<slug>` label and, once
  resolved, its food are saved so the next user with the same dish skips the search (prd/03
  §5.4, R6). The API may not write labels or the label map directly; this owner function can
  only add `llm/*` labels and `mapped_by = 'llm'` rows pointing at shared USDA foods, and never
  changes one that exists.

Revision ID: 0006_recognition
Revises: 0005_job_reads
Create Date: 2026-11-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006_recognition"
down_revision: str | None = "0005_job_reads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SIGNATURE = "nutrition.cache_llm_label(text, text, text, uuid)"


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("""
        ALTER TABLE identity.app_user
          ADD COLUMN IF NOT EXISTS ai_food_fallback boolean NOT NULL DEFAULT true
        """)
    op.execute("""
        CREATE OR REPLACE FUNCTION nutrition.cache_llm_label(
            p_key text, p_display_name text, p_method text, p_food_id uuid)
          RETURNS void LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
          IF p_key !~ '^llm/[a-z0-9_]+$' THEN
            RAISE EXCEPTION 'only llm/* labels can be cached';
          END IF;
          INSERT INTO ml.label (key, taxonomy, display_name)
          VALUES (p_key, 'llm', left(p_display_name, 60))
          ON CONFLICT (key) DO NOTHING;
          IF p_food_id IS NULL THEN
            RETURN;
          END IF;
          IF NOT EXISTS (SELECT 1 FROM nutrition.food
                          WHERE id = p_food_id AND owner_user_id IS NULL
                            AND source IN ('usda_foundation', 'usda_sr_legacy', 'usda_fndds')) THEN
            RAISE EXCEPTION 'an llm label maps only to a shared USDA food';
          END IF;
          INSERT INTO nutrition.label_food_map (label_key, cooking_method, food_id, mapped_by)
          VALUES (p_key, p_method, p_food_id, 'llm')
          ON CONFLICT (label_key, cooking_method) DO NOTHING;
        END $$
        """)
    op.execute(f"REVOKE EXECUTE ON FUNCTION {SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO app_api, app_worker")
    op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute(f"DROP FUNCTION IF EXISTS {SIGNATURE}")
    op.execute("ALTER TABLE identity.app_user DROP COLUMN IF EXISTS ai_food_fallback")
    op.execute("RESET ROLE")
