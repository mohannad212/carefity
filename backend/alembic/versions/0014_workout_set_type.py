"""A set's type: normal, warm-up, drop or failure (the workout log's set labels).

The session screen labels sets the way lifters do: a warm-up (`W`), a drop set (`D`) and a set
taken to failure (`F`). `is_warmup` already existed and keeps meaning what it meant (warm-ups
stay out of progress and the PREVIOUS column); `set_type` says which kind of set it was, and
the API keeps the two in step, so an older app that only sends `is_warmup` still works.

A constant default makes `ADD COLUMN` a catalogue-only change in Postgres 11+; existing
warm-ups are backfilled, and the CHECK is added `NOT VALID` and validated in its own
transaction (the 0002 pattern), so the table is never locked against reads while it's checked.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014_workout_set_type"
down_revision: str | None = "0013_body_model_tasks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute(
        "ALTER TABLE training.workout_set "
        "ADD COLUMN IF NOT EXISTS set_type text NOT NULL DEFAULT 'normal'"
    )
    op.execute("UPDATE training.workout_set SET set_type = 'warmup' WHERE is_warmup")
    op.execute(
        "ALTER TABLE training.workout_set ADD CONSTRAINT workout_set_set_type_check "
        "CHECK (set_type IN ('normal', 'warmup', 'drop', 'failure')) NOT VALID"
    )
    op.execute("RESET ROLE")
    with op.get_context().autocommit_block():  # validated in its own transaction
        op.execute("SET ROLE app_owner")
        op.execute(
            "ALTER TABLE training.workout_set VALIDATE CONSTRAINT workout_set_set_type_check"
        )
        op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("ALTER TABLE training.workout_set DROP COLUMN IF EXISTS set_type")
    op.execute("RESET ROLE")
