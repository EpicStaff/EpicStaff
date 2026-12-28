"""a run paused at a Human approval node

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-20 12:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "conversation"
COLUMNS = ("run_paused_at", "run_pause_expires_at", "run_notice_sequence")


def upgrade() -> None:
    """Upgrade schema.

    Django's "session paused" notice tells the chat that a run waits for a person in EpicStaff:
    `run_paused_at` and `run_pause_expires_at` hold the pause, `run_notice_sequence` the last
    notice applied to the run holding the slot (null before any), so a stale one is ignored.

    The conversation table takes writes while a new container migrates next to the old one, so
    the columns are added in one catalog change that gives up after a short lock wait. All three
    are nullable with no default: the previous release's container inserts conversations without
    them. A rerun finds them (IF NOT EXISTS).

    No CHECK yet, as in 0003: the previous release's container releases a run without clearing
    its pause. The next release should clear pauses on rows that are not running, then add
    `run_paused_at IS NULL OR run_state = 'running'` as NOT VALID followed by VALIDATE CONSTRAINT.
    """
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        f"ALTER TABLE {TABLE}"
        " ADD COLUMN IF NOT EXISTS run_paused_at timestamptz,"
        " ADD COLUMN IF NOT EXISTS run_pause_expires_at timestamptz,"
        " ADD COLUMN IF NOT EXISTS run_notice_sequence integer"
    )


def downgrade() -> None:
    """Downgrade schema: one catalog change, giving up after a short lock wait like the upgrade."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        f"ALTER TABLE {TABLE} " + ", ".join(f"DROP COLUMN IF EXISTS {column}" for column in COLUMNS)
    )
