"""What the weekly review's undo needs (M5 S8).

`POST /v1/coach/weekly-reviews/{week_start}/undo` runs as app_api and records in the review
that its changes were taken back. The API could only read `coach.weekly_review` (the job, as
app_worker, writes it); it may now update the `changes` column only, never the metrics or
the text (prd/01 §16.1).

Revision ID: 0007_weekly_review_undo
Revises: 0006_recognition
Create Date: 2026-11-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_weekly_review_undo"
down_revision: str | None = "0006_recognition"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("GRANT UPDATE (changes) ON coach.weekly_review TO app_api")
    op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("REVOKE UPDATE (changes) ON coach.weekly_review FROM app_api")
    op.execute("RESET ROLE")
