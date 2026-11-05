"""The app can lift its own coaching pause (M6 S4).

A suspected minor's message pauses coaching (prd/05 §8.1, template E): `coach.safety_event`
gets an open `coaching_paused` row, and `POST /v1/coach/messages` answers `403
COACHING_PAUSED` while one is open. When the user re-confirms an adult birth date
(`POST /v1/coach/age-confirmation`), the API closes that row by setting `resolved_at`.

Until now the API could only insert safety events. This grants it UPDATE on `resolved_at` alone:
row-level security (`p_owner`) still limits it to the user's own rows, and no other column can
change, so an event's category, action and detector stay as recorded for the weekly safety
review (prd/12 §8).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_safety_event_resolve"
down_revision: str | None = "0009_coach_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("GRANT UPDATE (resolved_at) ON coach.safety_event TO app_api")
    op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("REVOKE UPDATE (resolved_at) ON coach.safety_event FROM app_api")
    op.execute("RESET ROLE")
