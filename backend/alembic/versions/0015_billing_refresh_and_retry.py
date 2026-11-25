"""Billing (M8 S1): the API's refresh may update the caller's entitlement; events wait to retry.

- **`POST /v1/billing/refresh`** (prd/02 §5.13) fetches the subscriber from RevenueCat right
  after a purchase and updates `billing.entitlement`, so the user is Pro within seconds rather
  than waiting for the webhook. The baseline let only the worker change entitlements, so the
  API gets column-level `UPDATE` on the entitlement's state columns. Row-level security
  (`p_owner`) already limits that to the caller's own row, and the API still can't touch
  `billing.subscription` or read the webhook inbox.
- **`billing.provider_event.next_attempt_at`:** an event whose processing failed (RevenueCat
  down, a user not created yet) waits before its next try instead of being picked up again
  every 5 seconds, so a few stuck events can't hold up the rest. Nullable with no default, so
  `ADD COLUMN` is a catalogue-only change.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0015_billing_refresh_and_retry"
down_revision: str | None = "0014_workout_set_type"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = "tier, status, source, expires_at, will_renew, last_event_at"


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute(
        "ALTER TABLE billing.provider_event ADD COLUMN IF NOT EXISTS next_attempt_at timestamptz"
    )
    op.execute(f"GRANT UPDATE ({COLUMNS}) ON billing.entitlement TO app_api")
    op.execute("GRANT SELECT (next_attempt_at) ON billing.provider_event TO app_readonly")
    op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute(f"REVOKE UPDATE ({COLUMNS}) ON billing.entitlement FROM app_api")
    op.execute("ALTER TABLE billing.provider_event DROP COLUMN IF EXISTS next_attempt_at")
    op.execute("RESET ROLE")
