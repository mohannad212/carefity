"""Let the API read the status of a user's own jobs (M3 S4).

`GET /jobs/{id}` (prd/02 §5.14) returns a job's kind, status and result. The API could only
see `dedupe_key` and `status`; these column grants add what that route reads. It still can't
read payloads or errors, and the route only ever asks for the signed-in user's jobs.

Revision ID: 0005_job_reads
Revises: 0004_search_tie_break
Create Date: 2026-11-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_job_reads"
down_revision: str | None = "0004_search_tie_break"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = "id, kind, user_id, result, created_at"


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute(f"GRANT SELECT ({COLUMNS}) ON ops.job TO app_api")
    op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute(f"REVOKE SELECT ({COLUMNS}) ON ops.job FROM app_api")
    op.execute("RESET ROLE")
