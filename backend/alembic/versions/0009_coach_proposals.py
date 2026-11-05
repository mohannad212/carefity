"""The coach's proposals, and its check-ins (M6 S3).

**`coach.proposal`.** The coach can't change the plan or the targets (C3): its tools propose a
change, the engine validates it, and the user accepts it in the app. prd/02 §5.9 sketched a
proposal as a draft plan accepted with `POST /plans/{id}/activate`, but M5 made every plan
change in place (S8, S9): a new plan version gives every session a new id, so sessions
already done would stop counting as done. A proposal is therefore its own row: what to change,
a summary for the app, the engine's check, and (once accepted) what it replaced, so it can be
undone for 7 days. Accepting re-runs the engine's check against the plan as it is then.

**`ops.notification` INSERT for app_api.** `schedule_checkin` (Pro) schedules a coach check-in
from the chat. The table has row-level security, so the API can only add the user's own rows;
the worker still sends them and applies the caps (prd/10 N3, N9).

Revision ID: 0009_coach_proposals
Revises: 0008_coach_cost_cap
Create Date: 2026-11-05
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009_coach_proposals"
down_revision: str | None = "0008_coach_cost_cap"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("""
        CREATE TABLE coach.proposal (
          user_id     uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
          id          uuid NOT NULL,
          kind        text NOT NULL CHECK (kind IN ('swap_exercise','adjust_sets',
                        'move_session','deload_week','target_change')),
          plan_id     uuid,
          payload     jsonb NOT NULL,
          summary     text NOT NULL CHECK (char_length(summary) <= 300),
          reason      text CHECK (char_length(reason) <= 300),
          status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted',
                        'declined','expired','undone')),
          previous    jsonb,
          created_at  timestamptz NOT NULL DEFAULT now(),
          expires_at  timestamptz NOT NULL,
          decided_at  timestamptz,
          PRIMARY KEY (user_id, id)
        )
        """)
    op.execute("""
        CREATE INDEX ix_proposal__pending ON coach.proposal (user_id, created_at DESC)
          WHERE status = 'pending'
        """)
    op.execute("ALTER TABLE coach.proposal ENABLE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY p_owner ON coach.proposal
          USING      (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
          WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
        """)
    op.execute("GRANT SELECT, INSERT, UPDATE ON coach.proposal TO app_api, app_worker")
    op.execute("GRANT SELECT ON coach.proposal TO app_readonly")
    op.execute("GRANT INSERT ON ops.notification TO app_api")
    op.execute("RESET ROLE")


def downgrade() -> None:
    op.execute("SET ROLE app_owner")
    op.execute("REVOKE INSERT ON ops.notification FROM app_api")
    op.execute("DROP TABLE coach.proposal")
    op.execute("RESET ROLE")
