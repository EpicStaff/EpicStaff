"""the desk Telegram connector: a desk's Telegram bot, and multi-part pushes

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-22 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "binding"
ALL_OR_NONE_CHECK = "ck_binding_telegram_all_or_none"
ONE_CONNECTION_CHECK = "ck_binding_one_bot_connection"
BOT_ID_INDEX = "uq_binding_telegram_bot_id"
NULLABLE_COLUMNS = (
    ("telegram_token_encrypted", sa.Text()),
    ("telegram_secret_hash", sa.String(64)),
    ("telegram_bot_id", sa.BigInteger()),
    ("telegram_connected_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    """Upgrade schema.

    A desk can now be connected to a Telegram bot. The bot's token (encrypted), the hash of
    the webhook secret, the bot's id and the connection time are nullable and null on every
    existing desk; a CHECK keeps them all set or all null. The username is NOT NULL with no
    database default, like the desk's other text columns: added with `''`, which each existing
    desk gets, and the default dropped at once. A desk a previous-release container creates
    during the upgrade fails; desks are created by hand and rarely, so that is accepted.

    A second CHECK keeps a desk to one bot connection: a bot key or a Telegram bot, never both.
    No existing desk has a Telegram bot, so both checks pass on every row. A unique partial
    index keeps one desk per bot id. `binding` holds one row per desk, so the checks and the
    index are built in the migration's transaction, under a lock given up after 5 s.

    `delivery.parts_sent` counts the parts of a multi-part push already delivered. It keeps
    its database default, 0: what every pending row has, and what a container still running
    the previous release writes while this one migrates. A constant default is a catalog
    change, so the table is not rewritten.
    """
    op.execute("SET LOCAL lock_timeout = '5s'")
    for name, column_type in NULLABLE_COLUMNS:
        op.add_column(TABLE, sa.Column(name, column_type, nullable=True), if_not_exists=True)
    op.add_column(
        TABLE,
        sa.Column(
            "telegram_bot_username", sa.String(64), nullable=False, server_default=sa.text("''")
        ),
        if_not_exists=True,
    )
    op.alter_column(TABLE, "telegram_bot_username", server_default=None)
    columns = [name for name, _ in NULLABLE_COLUMNS]
    all_null = " AND ".join(f"{name} IS NULL" for name in columns)
    all_set = " AND ".join(f"{name} IS NOT NULL" for name in columns)
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {ALL_OR_NONE_CHECK}")
    op.create_check_constraint(ALL_OR_NONE_CHECK, TABLE, f"({all_null}) OR ({all_set})")
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {ONE_CONNECTION_CHECK}")
    op.create_check_constraint(
        ONE_CONNECTION_CHECK,
        TABLE,
        "bot_key_encrypted IS NULL OR telegram_token_encrypted IS NULL",
    )
    op.create_index(
        BOT_ID_INDEX,
        TABLE,
        ["telegram_bot_id"],
        unique=True,
        postgresql_where=sa.text("telegram_bot_id IS NOT NULL"),
        if_not_exists=True,
    )
    op.add_column(
        "delivery",
        sa.Column("parts_sent", sa.Integer(), nullable=False, server_default=sa.text("0")),
        if_not_exists=True,
    )


def downgrade() -> None:
    """Downgrade schema.

    A Telegram desk loses its bot and becomes a desk without pushes; its conversations stay
    as bot-channel conversations. Pending pushes of a Telegram desk would be signed with no
    key by the previous release, which drops them as it would for a desk without one.
    """
    op.drop_column("delivery", "parts_sent")
    op.drop_index(BOT_ID_INDEX, table_name=TABLE)
    op.drop_constraint(ONE_CONNECTION_CHECK, TABLE, type_="check")
    op.drop_constraint(ALL_OR_NONE_CHECK, TABLE, type_="check")
    for name, _ in NULLABLE_COLUMNS:
        op.drop_column(TABLE, name)
    op.drop_column(TABLE, "telegram_bot_username")
