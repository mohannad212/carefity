"""Let a food hold up to 910 kcal per 100 g (M3 S1).

USDA lists pure fats (lard, tallow, fish oils) at 902 kcal per 100 g, using 9.02 kcal per
gram of fat. The baseline's 900 ceiling rejected them, and the import would have had to
skip or round real lab values. 910 leaves room for that factor and still catches a value
typed in kJ (prd/01 Resolved questions).

The new constraint is added `NOT VALID`, then validated in its own transaction, so the table
is never locked against reads while existing rows are checked (prd/01 §18).

Revision ID: 0002_food_kcal_limit
Revises: 0001_baseline
Create Date: 2026-11-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_food_kcal_limit"
down_revision: str | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _set_limit(kcal: int) -> None:
    op.execute("SET ROLE app_owner")
    # Replaced by the wider check right below, in the same transaction.
    op.execute("""
        -- squawk-ignore ban-drop-constraint
        ALTER TABLE nutrition.food DROP CONSTRAINT IF EXISTS food_kcal_check
        """)
    op.execute(f"""
        ALTER TABLE nutrition.food ADD CONSTRAINT food_kcal_check
          CHECK (kcal BETWEEN 0 AND {kcal}) NOT VALID
        """)
    op.execute("RESET ROLE")
    with op.get_context().autocommit_block():
        op.execute("SET ROLE app_owner")
        op.execute("ALTER TABLE nutrition.food VALIDATE CONSTRAINT food_kcal_check")
        op.execute("RESET ROLE")


def upgrade() -> None:
    _set_limit(910)


def downgrade() -> None:
    _set_limit(900)
