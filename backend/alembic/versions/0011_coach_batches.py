"""The pre-written check-in text and its time (M6 S7).

Pro's daily check-in is written the night before through the Batch API (prd/05 §10, prd/10
N7), so the text has to wait somewhere until the sender (M8) sends it:

- **`ops.notification.title` / `.body`:** the text to send. The nightly run writes the
  template's text at once (`is_ai = false`), and the batch's text replaces it when it arrives
  (`is_ai = true`). A row whose columns are NULL is rendered from its template at send time,
  as before.
- **`ux_notification__coach_checkin`:** one batch-written check-in per user and local day, so
  a re-run or a resubmitted batch can't schedule two (prd/05 §10: written idempotently).
  The chat's own `schedule_checkin` rows use another `template_key` and keep their own
  one-a-day check.
- **`ops.notification_preference.coach_checkin_time`:** the preferred time (prd/10 §2,
  default 08:30 local).

The index is built `CONCURRENTLY` (prd/01 §18): `ops.notification` already holds rows, and a
plain `CREATE INDEX` would block every write to it while it builds. That can't run inside a
transaction, so it gets its own autocommit block, after the columns are committed.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011_coach_batches"
down_revision: str | None = "0010_safety_event_resolve"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("""
        ALTER TABLE ops.notification
            ADD COLUMN IF NOT EXISTS title text, ADD COLUMN IF NOT EXISTS body text
        """)
    op.execute("""
        ALTER TABLE ops.notification_preference
            ADD COLUMN IF NOT EXISTS coach_checkin_time time NOT NULL DEFAULT '08:30'
        """)
    op.execute("RESET ROLE")
    with op.get_context().autocommit_block():
        op.execute("SET ROLE app_owner")
        op.execute("""
            CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS ux_notification__coach_checkin
                ON ops.notification (user_id, local_date) WHERE template_key = 'coach_checkin'
            """)
        op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("ALTER TABLE ops.notification_preference DROP COLUMN coach_checkin_time")
    op.execute("DROP INDEX IF EXISTS ops.ux_notification__coach_checkin")
    op.execute("ALTER TABLE ops.notification DROP COLUMN title, DROP COLUMN body")
    op.execute("RESET ROLE")
