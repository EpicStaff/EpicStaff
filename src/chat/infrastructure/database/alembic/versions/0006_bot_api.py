"""the desk bot API: channels, the bot queue, the desk's bot settings and the push outbox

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

TABLE = "conversation"
OPEN_SUBJECT_INDEX = "uq_conversation_binding_subject_open"
# The new definition is built under this name, then takes the old one's.
BUILDING_INDEX = "uq_conversation_binding_channel_subject_open"
QUEUED_INDEX = "ix_conversation_queued_since"
QUEUE_CHECK = "ck_conversation_queue_only_open_bot"
# The desk's new NOT NULL columns and the value each existing desk gets. The default is dropped
# once the rows have it: the service writes every column itself.
BINDING_COLUMNS = (
    ("delivery_url", sa.String(2048), sa.text("''")),
    ("bot_source_mode", sa.String(16), sa.text("'any'")),
    ("bot_allowed_source_cidrs", postgresql.JSONB(astext_type=sa.Text()), sa.text("'[]'::jsonb")),
    ("delivery_last_error", sa.String(64), sa.text("''")),
)


def _rebuild_open_subject_index(columns: list[str]) -> None:
    """Give uq_conversation_binding_subject_open `columns`, never leaving the table without one.

    Built concurrently under another name, then the old index is dropped and the new one takes
    its name. CONCURRENTLY cannot run in a transaction, hence the autocommit block. Dropping the
    building name first clears an invalid index a failed build leaves behind, so a rerun does
    not stop on "already exists"; a rerun after the rename rebuilds and renames again.
    """
    with op.get_context().autocommit_block():
        op.drop_index(
            BUILDING_INDEX, table_name=TABLE, postgresql_concurrently=True, if_exists=True
        )
        op.create_index(
            BUILDING_INDEX,
            TABLE,
            columns,
            unique=True,
            postgresql_where=sa.text("closed_at IS NULL"),
            postgresql_concurrently=True,
        )
        op.drop_index(
            OPEN_SUBJECT_INDEX, table_name=TABLE, postgresql_concurrently=True, if_exists=True
        )
        op.execute(f"ALTER INDEX {BUILDING_INDEX} RENAME TO {OPEN_SUBJECT_INDEX}")


def upgrade() -> None:
    """Upgrade schema.

    A customer's own bot can now talk to a desk (channel `bot`) next to the widget (channel
    `widget`), and its user ids live in `subject` like a signed visitor's `sub`. One open
    conversation per desk, channel and subject: the same id on both channels names two people.

    `conversation.channel` keeps a database default, `widget`, unlike every other column: it is
    what each existing row is, and what a container still running the previous release writes
    while a new one migrates next to it. Adding a column with a constant default is a catalog
    change, so the table is not rewritten; it still waits for a short lock, given up after 5 s
    rather than queueing every conversation write behind it. `queued_since` (the bot queue) is
    null on every existing row.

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

    The desk's new columns are NOT NULL with no database default. They are added with one, so
    existing desks get theirs (no bot key, no delivery URL, every sender allowed, no failure),
    and the default is dropped at once. A desk a previous-release container creates during the
    upgrade fails; desks are created by hand and rarely, so that is accepted.

    `delivery` is the outbox of pushes to the desks' bots; `seq` (bigserial) is the push order.
    Its rows go with their conversation or desk. Only a conversation's first pending row has a
    `next_attempt_at`, so the delivery loop's per-desk read of the due rows (binding_id, then
    next_attempt_at) never reaches a row queued behind a failing bot. A row a worker is pushing
    has `leased_until` set; the claims count those rows, through a partial index holding only
    them, to share the pushes in flight between desks and orgs. `delivery_backoff` holds
    the pushes of a desk whose bot keeps failing (a circuit breaker), one row per such desk.

    The columns and the table commit before the indexes are built concurrently, so each step
    skips what is already there (IF NOT EXISTS): a rerun after a failed build resumes. The
    CHECK has no IF NOT EXISTS: a rerun drops it and adds it again.
    """
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        TABLE,
        sa.Column("channel", sa.String(16), nullable=False, server_default="widget"),
        if_not_exists=True,
    )
    op.add_column(
        TABLE,
        sa.Column("queued_since", sa.DateTime(timezone=True), nullable=True),
        if_not_exists=True,
    )
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {QUEUE_CHECK}")
    op.execute(
        f"ALTER TABLE {TABLE} ADD CONSTRAINT {QUEUE_CHECK}"
        " CHECK (queued_since IS NULL OR (closed_at IS NULL AND mode = 'bot')) NOT VALID"
    )
    op.add_column(
        "binding", sa.Column("bot_key_encrypted", sa.Text(), nullable=True), if_not_exists=True
    )
    op.add_column(
        "binding",
        sa.Column("delivery_failing_since", sa.DateTime(timezone=True), nullable=True),
        if_not_exists=True,
    )
    for name, column_type, existing_value in BINDING_COLUMNS:
        op.add_column(
            "binding",
            sa.Column(name, column_type, nullable=False, server_default=existing_value),
            if_not_exists=True,
        )
        op.alter_column("binding", name, server_default=None)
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
        sa.ForeignKeyConstraint(["binding_id"], ["binding.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversation.id"], ondelete="CASCADE"),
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
    _rebuild_open_subject_index(["binding_id", "channel", "subject"])
    with op.get_context().autocommit_block():
        op.execute(f"ALTER TABLE {TABLE} VALIDATE CONSTRAINT {QUEUE_CHECK}")
        op.drop_index(QUEUED_INDEX, table_name=TABLE, postgresql_concurrently=True, if_exists=True)
        op.create_index(
            QUEUED_INDEX,
            TABLE,
            ["queued_since", "id"],
            unique=False,
            postgresql_where=sa.text("queued_since IS NOT NULL"),
            postgresql_concurrently=True,
        )


def downgrade() -> None:
    """Downgrade schema.

    Bot conversations are deleted first, with their messages and pushes: the previous release
    has no channel, so it would take a bot user's id for a signed widget visitor's `sub`, and a
    visitor with that id would resume the bot user's conversation. Without the channel the old
    open-subject index could not be built over them either.
    """
    op.execute("DELETE FROM conversation WHERE channel = 'bot'")
    _rebuild_open_subject_index(["binding_id", "subject"])
    op.drop_index(QUEUED_INDEX, table_name=TABLE)
    op.drop_constraint(QUEUE_CHECK, TABLE, type_="check")
    op.drop_table("delivery_backoff")
    op.drop_table("delivery")
    for name in (
        "bot_key_encrypted",
        "delivery_url",
        "bot_source_mode",
        "bot_allowed_source_cidrs",
        "delivery_failing_since",
        "delivery_last_error",
    ):
        op.drop_column("binding", name)
    op.drop_column(TABLE, "queued_since")
    op.drop_column(TABLE, "channel")
