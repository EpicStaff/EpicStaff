"""the desk bot API and Telegram connector: channels, the bot queue, a desk's bot, the push outbox

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-21 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONVERSATION = "conversation"
OPEN_SUBJECT_INDEX = "uq_conversation_binding_subject_open"
# The new definition is built under this name, then takes the old one's.
BUILDING_INDEX = "uq_conversation_binding_channel_subject_open"
QUEUED_INDEX = "ix_conversation_queued_since"
QUEUE_CHECK = "ck_conversation_queue_only_open_bot"

DELIVERY_CONVERSATION_KEY = "delivery_conversation_id_fkey"

BINDING = "binding"
TELEGRAM_BOT_ID_INDEX = "uq_binding_telegram_bot_id"
# Set together: a desk is connected to Telegram with every one of these, or none.
TELEGRAM_CONNECTION_COLUMNS = (
    ("telegram_token_encrypted", sa.Text()),
    ("telegram_secret_hash", sa.String(64)),
    ("telegram_bot_id", sa.BigInteger()),
    ("telegram_connected_at", sa.DateTime(timezone=True)),
)
# The desk's new columns: name, type, and the value each existing desk gets in a NOT NULL one
# (None: the column is nullable, and null on them). That default is dropped once the rows have
# it: the service writes every column itself.
BINDING_COLUMNS = (
    ("bot_key_encrypted", sa.Text(), None),
    ("delivery_failing_since", sa.DateTime(timezone=True), None),
    ("delivery_url", sa.String(2048), sa.text("''")),
    ("bot_source_mode", sa.String(16), sa.text("'any'")),
    ("bot_allowed_source_cidrs", postgresql.JSONB(astext_type=sa.Text()), sa.text("'[]'::jsonb")),
    ("delivery_last_error", sa.String(64), sa.text("''")),
    *((name, column_type, None) for name, column_type in TELEGRAM_CONNECTION_COLUMNS),
    ("telegram_bot_username", sa.String(64), sa.text("''")),
    ("telegram_pending_secret_hash", sa.String(64), None),
    ("telegram_pending_secret_encrypted", sa.Text(), None),
)
BINDING_CHECKS = {
    "ck_binding_telegram_all_or_none": "({}) OR ({})".format(
        " AND ".join(f"{name} IS NULL" for name, _ in TELEGRAM_CONNECTION_COLUMNS),
        " AND ".join(f"{name} IS NOT NULL" for name, _ in TELEGRAM_CONNECTION_COLUMNS),
    ),
    "ck_binding_one_bot_connection": (
        "bot_key_encrypted IS NULL OR telegram_token_encrypted IS NULL"
    ),
    "ck_binding_telegram_pending_secret_connected": (
        "(telegram_pending_secret_hash IS NULL AND telegram_pending_secret_encrypted IS NULL) OR "
        "(telegram_pending_secret_hash IS NOT NULL AND telegram_pending_secret_encrypted"
        " IS NOT NULL AND telegram_secret_hash IS NOT NULL)"
    ),
}


def _begin_transaction() -> None:
    """Commit what ran before, releasing its table locks, and give up on a later lock after 5 s."""
    with op.get_context().autocommit_block():
        pass  # Entering the block commits, leaving it begins a transaction.
    op.execute("SET LOCAL lock_timeout = '5s'")


def _rebuild_open_subject_index(columns: list[str]) -> None:
    """Give uq_conversation_binding_subject_open `columns`, never leaving the table without one.

    Built concurrently under another name, then the old index is dropped and the new one takes
    its name. CONCURRENTLY cannot run in a transaction, hence the autocommit block. A rerun
    keeps a building index that is valid: the old one may be gone already, which leaves it the
    table's only unique one. An invalid one, left by a failed build, is dropped and built again.
    """
    with op.get_context().autocommit_block():
        is_built = op.get_bind().scalar(
            sa.text("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:name)"),
            {"name": BUILDING_INDEX},
        )
        if not is_built:
            op.drop_index(
                BUILDING_INDEX,
                table_name=CONVERSATION,
                postgresql_concurrently=True,
                if_exists=True,
            )
            op.create_index(
                BUILDING_INDEX,
                CONVERSATION,
                columns,
                unique=True,
                postgresql_where=sa.text("closed_at IS NULL"),
                postgresql_concurrently=True,
            )
        op.drop_index(
            OPEN_SUBJECT_INDEX,
            table_name=CONVERSATION,
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.execute(f"ALTER INDEX {BUILDING_INDEX} RENAME TO {OPEN_SUBJECT_INDEX}")


def _add_conversation_columns() -> None:
    """Add the channel, the bot queue and the queue's CHECK, not validated yet."""
    op.add_column(
        CONVERSATION,
        sa.Column("channel", sa.String(16), nullable=False, server_default="widget"),
        if_not_exists=True,
    )
    op.add_column(
        CONVERSATION,
        sa.Column("queued_since", sa.DateTime(timezone=True), nullable=True),
        if_not_exists=True,
    )
    op.execute(f"ALTER TABLE {CONVERSATION} DROP CONSTRAINT IF EXISTS {QUEUE_CHECK}")
    op.execute(
        f"ALTER TABLE {CONVERSATION} ADD CONSTRAINT {QUEUE_CHECK}"
        " CHECK (queued_since IS NULL OR (closed_at IS NULL AND mode = 'bot')) NOT VALID"
    )


def _add_binding_columns() -> None:
    """Add a desk's bot API and Telegram settings, with their CHECKs and unique index."""
    for name, column_type, existing_value in BINDING_COLUMNS:
        op.add_column(
            BINDING,
            sa.Column(
                name, column_type, nullable=existing_value is None, server_default=existing_value
            ),
            if_not_exists=True,
        )
        if existing_value is not None:
            op.alter_column(BINDING, name, server_default=None)
    for name, condition in BINDING_CHECKS.items():
        op.execute(f"ALTER TABLE {BINDING} DROP CONSTRAINT IF EXISTS {name}")
        op.create_check_constraint(name, BINDING, condition)
    op.create_index(
        TELEGRAM_BOT_ID_INDEX,
        BINDING,
        ["telegram_bot_id"],
        unique=True,
        postgresql_where=sa.text("telegram_bot_id IS NOT NULL"),
        if_not_exists=True,
    )


def _create_delivery_tables() -> None:
    """Create the push outbox, without its conversation key, and the per-desk circuit breaker."""
    op.create_table(
        "delivery",
        sa.Column("seq", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("binding_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("leased_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("parts_sent", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["binding_id"], ["binding.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("seq"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_delivery_conversation_id_seq",
        "delivery",
        ["conversation_id", "seq"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "ix_delivery_binding_id_next_attempt_at",
        "delivery",
        ["binding_id", "next_attempt_at", "seq"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "ix_delivery_leased_until",
        "delivery",
        ["leased_until", "binding_id"],
        unique=False,
        postgresql_where=sa.text("leased_until IS NOT NULL"),
        if_not_exists=True,
    )
    op.create_table(
        "delivery_backoff",
        sa.Column("binding_id", sa.Uuid(), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["binding_id"], ["binding.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("binding_id"),
        if_not_exists=True,
    )


def _add_delivery_conversation_key() -> None:
    """Add the outbox's foreign key to `conversation`, which locks that table.

    `conversation` is locked before `delivery`, the order in which deleting a desk or a
    conversation reaches them; the other way round could deadlock with such a delete.
    """
    op.execute(f"LOCK TABLE {CONVERSATION} IN ACCESS EXCLUSIVE MODE")
    op.execute(f"ALTER TABLE delivery DROP CONSTRAINT IF EXISTS {DELIVERY_CONVERSATION_KEY}")
    op.create_foreign_key(
        DELIVERY_CONVERSATION_KEY,
        "delivery",
        CONVERSATION,
        ["conversation_id"],
        ["id"],
        ondelete="CASCADE",
    )


def upgrade() -> None:
    """Upgrade schema.

    A customer's own bot can now talk to a desk (channel `bot`) next to the widget (channel
    `widget`), and its user ids live in `subject` like a signed visitor's `sub`. One open
    conversation per desk, channel and subject: the same id on both channels names two people.

    `conversation.channel` keeps a database default, `widget`, unlike every other column there:
    it is what each existing row is, and what a container still running the previous release
    writes while a new one migrates next to it. Adding a column with a constant default is a
    catalog change, so the table is not rewritten; it still waits for a short lock, given up
    after 5 s rather than queueing every conversation write behind it. `queued_since` (the bot
    queue) is null on every existing row.

    A CHECK keeps the queue to open conversations with the bot. It is added NOT VALID, which
    takes the same short lock and reads no row, and validated after the commit, which reads
    the table without blocking its writes. Every row passes: only this release sets
    `queued_since`. A conversation this release queued and a previous-release container then
    closes or hands off during the upgrade fails that one write, since the previous release
    does not clear the queue; the window is the upgrade's, and the same action succeeds once
    the new release serves it.

    The open-subject unique index gains `channel` between its two columns. The table takes
    writes during the upgrade, so the new index is built concurrently and only then replaces
    the old one (see `_rebuild_open_subject_index`). The reconcile loop's look for a stuck bot
    queue gets a partial index on `queued_since`, which few rows ever have set.

    The desk's NOT NULL columns have no database default. They are added with one, so existing
    desks get theirs (no delivery URL, every sender allowed, no failure, no Telegram username),
    and the default is dropped at once. A desk a previous-release container creates during the
    upgrade fails; desks are created by hand and rarely, so that is accepted. The nullable ones
    are null on every existing desk: no bot key and no Telegram bot.

    A desk's Telegram connection is the bot's token (encrypted), the hash of the webhook secret,
    the bot's id and the connection time; a CHECK keeps them all set or all null. A second one
    keeps a desk to one bot connection: a bot key or a Telegram bot, never both. A reconnect of
    the same bot keeps the secret it is registering with Telegram until the reconnect is stored:
    its hash, which the webhook compares, and the secret encrypted, which a retried reconnect
    sends again. A third CHECK keeps those two set together, on a connected desk only. A unique
    partial index keeps one desk per bot id. Every existing desk passes, and `binding` holds one
    row per desk, so the checks and the index are built with the columns, in one transaction
    under the same 5 s limit on waiting for a lock.

    `delivery` is the outbox of pushes to the desks' bots; `seq` (bigserial) is the push order.
    Its rows go with their conversation or desk. Only a conversation's first pending row has a
    `next_attempt_at`, so the delivery loop's per-desk read of the due rows (binding_id, then
    next_attempt_at) never reaches a row queued behind a failing bot. A row a worker is pushing
    has `leased_until` set; the claims count those rows, through a partial index holding only
    them, to share the pushes in flight between desks and orgs. `parts_sent` counts the parts of
    a multi-part push already delivered. `delivery_backoff` holds the pushes of a desk whose bot
    keeps failing (a circuit breaker), one row per such desk.

    No transaction here locks both `conversation` and `binding`: the previous release's
    container locks them in either order (a new conversation: the desk, then the conversation; a
    run that finds its flow broken: the conversation, then the desk), so holding one while
    waiting for the other could deadlock with it. A foreign key locks the table it points at,
    hence the outbox's key to `conversation` in a transaction of its own.

    A run can stop after any of these commits, so each step skips what is already there (IF NOT
    EXISTS): a rerun resumes. A constraint has no IF NOT EXISTS: a rerun drops it and adds it
    again.
    """
    _begin_transaction()
    _add_conversation_columns()
    _begin_transaction()
    _add_binding_columns()
    _create_delivery_tables()
    _begin_transaction()
    _add_delivery_conversation_key()
    _rebuild_open_subject_index(["binding_id", "channel", "subject"])
    with op.get_context().autocommit_block():
        op.execute(f"ALTER TABLE {CONVERSATION} VALIDATE CONSTRAINT {QUEUE_CHECK}")
        op.drop_index(
            QUEUED_INDEX, table_name=CONVERSATION, postgresql_concurrently=True, if_exists=True
        )
        op.create_index(
            QUEUED_INDEX,
            CONVERSATION,
            ["queued_since", "id"],
            unique=False,
            postgresql_where=sa.text("queued_since IS NOT NULL"),
            postgresql_concurrently=True,
        )


def downgrade() -> None:
    """Downgrade schema.

    Stop the chat service first: the DELETE commits before `channel` is dropped, so a bot
    conversation created in between would stay, as a widget one.

    Bot conversations, Telegram ones included, are deleted first, with their messages and
    pushes: the previous release has no channel, so it would take a bot user's id for a signed
    widget visitor's `sub`, and a visitor with that id would resume the bot user's conversation.
    Without the channel the old open-subject index could not be built over them either.

    A desk stays, without its bot key or Telegram connection. Telegram is not told: it keeps
    calling the desk's webhook, which the previous release does not serve.
    """
    _begin_transaction()
    op.execute("DELETE FROM conversation WHERE channel = 'bot'")
    _rebuild_open_subject_index(["binding_id", "subject"])
    _begin_transaction()
    op.drop_index(QUEUED_INDEX, table_name=CONVERSATION)
    op.drop_constraint(QUEUE_CHECK, CONVERSATION, type_="check")
    op.drop_table("delivery_backoff")
    op.drop_table("delivery")
    op.drop_index(TELEGRAM_BOT_ID_INDEX, table_name=BINDING)
    for name in BINDING_CHECKS:
        op.drop_constraint(name, BINDING, type_="check")
    for name, _, _ in BINDING_COLUMNS:
        op.drop_column(BINDING, name)
    op.drop_column(CONVERSATION, "queued_since")
    op.drop_column(CONVERSATION, "channel")
