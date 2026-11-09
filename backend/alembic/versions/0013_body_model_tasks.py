"""The inference service serves the check-in models (M7 S4b).

prd/07 §4.3-§4.5, B5-B7 and the amended B6: the server pose check (MediaPipe Pose Landmarker),
face detection (MediaPipe Face Detector) and moderation (`Marqo/nsfw-image-detection-384`) are
registered like every model (prd/01 §6.1, FR-X3): a version, its sha256, one `serving` row per
task, promotions and rollbacks. `ml.model_version.task` gains the three task names.

The CHECK is replaced `NOT VALID` and then validated in its own transaction (the 0002 pattern),
so the table is never locked against reads while the existing rows are checked; they all pass,
since the list only grows.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013_body_model_tasks"
down_revision: str | None = "0012_inbody_keep_source"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = (
    "'food_gate','food_classifier','container','segmenter','reference_detector',"
    "'depth_volume','body_measure'"
)
NEW = OLD + ",'body_pose','face_detector','body_moderation'"


def _replace(tasks: str) -> None:
    op.execute("SET ROLE app_owner")
    # Replaced by the wider check right below, in the same transaction (as in 0002).
    op.execute("""
        -- squawk-ignore ban-drop-constraint
        ALTER TABLE ml.model_version DROP CONSTRAINT IF EXISTS model_version_task_check
        """)
    op.execute(
        "ALTER TABLE ml.model_version ADD CONSTRAINT model_version_task_check "
        f"CHECK (task IN ({tasks})) NOT VALID"
    )
    op.execute("RESET ROLE")
    with op.get_context().autocommit_block():  # validated in its own transaction
        op.execute("SET ROLE app_owner")
        op.execute("ALTER TABLE ml.model_version VALIDATE CONSTRAINT model_version_task_check")
        op.execute("RESET ROLE")


def upgrade() -> None:
    _replace(NEW)


def downgrade() -> None:
    _replace(OLD)
