"""The user can keep an InBody sheet past 30 days (M7 S2).

prd/07 B2 and prd/02 §5.11: the uploaded sheet is deleted 30 days after the reading is confirmed,
unless the user sent `keep_source: true` with the confirmation. That choice has to outlive the
request, so it gets a column. The nightly sweep (`scripts/sweep_inbody_sources.py`) clears
`source_object_key` on the rest, and the existing `trg_inbody_gc` trigger queues the file for
deletion.

A constant default makes `ADD COLUMN` a catalogue-only change in Postgres 11+, so the table is
not rewritten.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012_inbody_keep_source"
down_revision: str | None = "0011_coach_batches"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute(
        "ALTER TABLE body.inbody_result "
        "ADD COLUMN IF NOT EXISTS keep_source boolean NOT NULL DEFAULT false"
    )
    op.execute("GRANT SELECT (keep_source) ON body.inbody_result TO app_readonly")
    op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("ALTER TABLE body.inbody_result DROP COLUMN IF EXISTS keep_source")
    op.execute("RESET ROLE")
