"""a Telegram desk's pending webhook secret, for a reconnect whose answer was lost

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-23 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "binding"
HASH_COLUMN = "telegram_pending_secret_hash"
ENCRYPTED_COLUMN = "telegram_pending_secret_encrypted"
PENDING_SECRET_CHECK = "ck_binding_telegram_pending_secret_connected"


def upgrade() -> None:
    """Upgrade schema.

    A reconnect of the same bot keeps the secret it is registering with Telegram until the
    reconnect is stored: `binding.telegram_pending_secret_hash`, its hash, which the webhook
    compares, and `binding.telegram_pending_secret_encrypted`, the secret encrypted, which a
    retried reconnect sends again. Both nullable and null on every existing desk, which no
    reconnect is under way for. A CHECK keeps them set together, on a connected desk only; with
    every row null it passes at once. `binding` holds one row per desk, so the check is built
    in the migration's transaction, under a lock given up after 5 s.
    """
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(TABLE, sa.Column(HASH_COLUMN, sa.String(64), nullable=True), if_not_exists=True)
    op.add_column(TABLE, sa.Column(ENCRYPTED_COLUMN, sa.Text(), nullable=True), if_not_exists=True)
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {PENDING_SECRET_CHECK}")
    op.create_check_constraint(
        PENDING_SECRET_CHECK,
        TABLE,
        f"({HASH_COLUMN} IS NULL AND {ENCRYPTED_COLUMN} IS NULL) OR "
        f"({HASH_COLUMN} IS NOT NULL AND {ENCRYPTED_COLUMN} IS NOT NULL "
        "AND telegram_secret_hash IS NOT NULL)",
    )


def downgrade() -> None:
    """Downgrade schema.

    A pending secret is dropped: the previous release accepts only the desk's stored secret,
    so a bot whose reconnect answer was lost is refused until it is connected again.
    """
    op.drop_constraint(PENDING_SECRET_CHECK, TABLE, type_="check")
    op.drop_column(TABLE, ENCRYPTED_COLUMN)
    op.drop_column(TABLE, HASH_COLUMN)
