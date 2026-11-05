"""The coach's daily cost cap reads the user's own AI spend (M6 S2).

prd/05 §13.3 caps each user's AI cost per day ($0.03 free, $1.00 Pro), computed from
`ops.ai_usage_event`. The API may only insert there: the table has no row-level security (it
outlives deleted accounts, so it has no policy column to check), and a plain SELECT would show
every user's rows. `ops.my_ai_cost_since(since)` returns just the sum for the user the request
runs as (`app.user_id`), and is the only read the API gets (prd/01 §16.1).

Revision ID: 0008_coach_cost_cap
Revises: 0007_weekly_review_undo
Create Date: 2026-11-05
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008_coach_cost_cap"
down_revision: str | None = "0007_weekly_review_undo"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("""
        CREATE FUNCTION ops.my_ai_cost_since(since timestamptz)
          RETURNS bigint
          LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          SELECT coalesce(sum(cost_micro_usd), 0)::bigint FROM ops.ai_usage_event
           WHERE user_id = nullif(current_setting('app.user_id', true), '')::uuid
             AND created_at >= since
        $$
        """)
    op.execute("REVOKE ALL ON FUNCTION ops.my_ai_cost_since(timestamptz) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION ops.my_ai_cost_since(timestamptz) TO app_api")
    op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("DROP FUNCTION ops.my_ai_cost_since(timestamptz)")
    op.execute("RESET ROLE")
