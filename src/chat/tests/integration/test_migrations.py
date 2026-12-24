"""The migrations build exactly the models' schema on an empty database, tear it down again, and fill
what they add to the rows already there.

Sync on purpose: alembic's env.py runs its own event loop.
"""

from dataclasses import fields
from datetime import timedelta
from enum import StrEnum

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from common.utils import new_id, utcnow
from domain.enums import CloseReason
from psycopg.types.json import Jsonb
from tests.conftest import SERVICE_ROOT
from tests.factories import make_binding, make_closed, make_conversation


@pytest.fixture
def database(settings):
    """A database of its own, emptied for the test; yields (alembic config, psycopg url).

    Created once and kept, like the main test database, and emptied by recreating its schema:
    a DROP DATABASE on every run would force a checkpoint on the server all the tests share.
    """
    name = settings.CHAT_DB_NAME + "_migrations"
    credentials = f"{settings.CHAT_DB_USER}:{settings.CHAT_DB_PASSWORD}@{settings.CHAT_DB_HOST}:{settings.CHAT_DB_PORT}"
    with psycopg.connect(f"postgresql://{credentials}/postgres", autocommit=True) as connection:
        if not connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            connection.execute(f'CREATE DATABASE "{name}"')
    url = f"postgresql://{credentials}/{name}"
    with psycopg.connect(url, autocommit=True) as connection:
        connection.execute("DROP SCHEMA public CASCADE")
        connection.execute("CREATE SCHEMA public")
    config = Config(str(SERVICE_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", settings.model_copy(update={"CHAT_DB_NAME": name}).database_url)
    return config, url


def _tables(connection) -> set[str]:
    return {name for (name,) in connection.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}


def _index_definitions(connection) -> dict[str, str]:
    """Each index's columns and predicate as Postgres prints them, after `USING btree`."""
    return {
        name: definition.split(" USING btree ", 1)[1]
        for name, definition in connection.execute("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'")
    }


def _statistics(connection) -> dict[str, tuple[str, list[str]]]:
    """Extended statistics objects: their kinds and columns. Alembic's check does not compare them."""
    return {
        name: (kinds, columns)
        for name, kinds, columns in connection.execute(
            "SELECT stxname, array_to_string(stxkind, ''),"
            " array(SELECT attname FROM pg_attribute WHERE attrelid = stxrelid AND attnum = ANY(stxkeys) ORDER BY attnum)"
            " FROM pg_statistic_ext WHERE stxnamespace = 'public'::regnamespace"
        )
    }


def _column_defaults(connection) -> dict[str, str]:
    """Columns with a database default; alembic's check does not compare them."""
    return {
        f"{table}.{column}": default
        for table, column, default in connection.execute(
            "SELECT table_name, column_name, column_default FROM information_schema.columns"
            " WHERE table_schema = 'public' AND column_default IS NOT NULL"
        )
    }


def _checks(connection) -> dict[str, str]:
    return dict(connection.execute("SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE contype = 'c' AND connamespace = 'public'::regnamespace").fetchall())


# The definitions a query or an invariant depends on, exactly: a partial index whose predicate drifts
# from its query's filter is silently skipped, and a CHECK is the last guard of a state rule.
KEY_INDEXES = {
    "ix_conversation_org_id_waiting": "(org_id, visitor_waiting_since, id) WHERE ((visitor_waiting_since IS NOT NULL) AND (NOT is_test))",
    "ix_conversation_org_id_human": "(org_id, handoff_at, id) WHERE ((handoff_at IS NOT NULL) AND (NOT is_test) AND (closed_at IS NULL))",
    "ix_conversation_binding_id_bot": "(binding_id, last_message_at DESC, id DESC) WHERE ((handoff_at IS NULL) AND (last_message_at IS NOT NULL) AND (NOT is_test) AND (closed_at IS NULL))",
    "ix_conversation_org_id_in_progress": "(org_id, last_message_at DESC, id DESC) WHERE ((assigned_operator_id IS NOT NULL) AND (visitor_waiting_since IS NULL) AND (last_message_at IS NOT NULL) AND (NOT is_test) AND (closed_at IS NULL))",
    # Test keeps its closed conversations: no `closed_at` test.
    "ix_conversation_org_id_test": "(org_id, last_message_at DESC, id DESC) WHERE (is_test AND (last_message_at IS NOT NULL))",
    "ix_conversation_binding_id_closed": "(binding_id, closed_at DESC, id DESC) WHERE ((closed_at IS NOT NULL) AND (last_message_at IS NOT NULL) AND (NOT is_test))",
    "ix_conversation_mine_in_progress": "(org_id, assigned_operator_id, last_message_at DESC, id DESC) WHERE ((assigned_operator_id IS NOT NULL) AND (visitor_waiting_since IS NULL) AND (last_message_at IS NOT NULL) AND (NOT is_test) AND (closed_at IS NULL))",
    "ix_conversation_mine_test": "(org_id, assigned_operator_id, last_message_at DESC, id DESC) WHERE ((assigned_operator_id IS NOT NULL) AND is_test AND (last_message_at IS NOT NULL))",
    "ix_conversation_mine_closed": "(org_id, assigned_operator_id, closed_at DESC, id DESC) WHERE ((assigned_operator_id IS NOT NULL) AND (closed_at IS NOT NULL) AND (last_message_at IS NOT NULL) AND (NOT is_test))",
    "ix_conversation_binding_id_open_activity": "(binding_id, last_message_at, id) WHERE ((closed_at IS NULL) AND (last_message_at IS NOT NULL) AND (NOT is_test) AND ((run_state)::text = 'idle'::text))",
    # The retention purge: an org's conversations with no run in flight, open or closed, by last activity.
    "ix_conversation_org_id_idle_activity": "(org_id, COALESCE(last_message_at, created_at)) WHERE ((run_state)::text = 'idle'::text)",
    # conversation_id leads: a conversation's delete cascades to its events through it.
    "ix_event_conversation_seq": "(conversation_id, stream, seq)",
    "ix_conversation_org_id_signed_subject": "(org_id, lower((subject)::text) text_pattern_ops) WHERE is_signed",
    # One open conversation per desk, channel and user: a widget visitor and a bot user may share an id.
    "uq_conversation_binding_subject_open": "(binding_id, channel, subject) WHERE (closed_at IS NULL)",
    "uq_conversation_binding_visitor_number": "(binding_id, visitor_number)",
    "uq_operator_alias_binding_alias": "(binding_id, alias_key)",
    "operator_profile_pkey": "(org_id, user_id)",
    # A claim reads each desk's due first rows, oldest first, and stops at the desk's share.
    "ix_delivery_binding_id_next_attempt_at": "(binding_id, next_attempt_at, seq)",
    # A claim counts the pushes in flight on every worker: only leased rows, never the backlog.
    "ix_delivery_leased_until": "(leased_until, binding_id) WHERE (leased_until IS NOT NULL)",
    # The reconcile loop's look for a bot queue left without its run.
    "ix_conversation_queued_since": "(queued_since, id) WHERE (queued_since IS NOT NULL)",
    # One desk per Telegram bot: its updates have one webhook.
    "uq_binding_telegram_bot_id": "(telegram_bot_id) WHERE (telegram_bot_id IS NOT NULL)",
}
CHECKS = {
    "ck_binding_active_contract_clean": "CHECK (((NOT is_active) OR (contract_errors = '[]'::jsonb)))",
    "ck_conversation_handoff_at_matches_mode": "CHECK ((((mode)::text = 'bot'::text) = (handoff_at IS NULL)))",
    "ck_conversation_waiting_matches_mode": "CHECK (((((mode)::text <> 'bot'::text) OR (visitor_waiting_since IS NULL)) AND (((mode)::text <> 'awaiting_human'::text) OR (visitor_waiting_since IS NOT NULL) OR (closed_at IS NOT NULL))))",
    "ck_conversation_holder_matches_mode": "CHECK ((((mode)::text = 'human'::text) = (assigned_operator_id IS NOT NULL)))",
    "ck_conversation_status_matches_closed_at": "CHECK ((((status)::text = 'closed'::text) = (closed_at IS NOT NULL)))",
    "ck_conversation_close_reason_matches_status": "CHECK ((((status)::text = 'closed'::text) = (close_reason IS NOT NULL)))",
    "ck_conversation_closed_by_only_resolved": "CHECK (((closed_by_user_id IS NOT NULL) = (NOT ((close_reason)::text IS DISTINCT FROM 'resolved'::text))))",
    "ck_conversation_closed_is_settled": "CHECK (((closed_at IS NULL) OR ((visitor_waiting_since IS NULL) AND ((run_state)::text = 'idle'::text) AND (active_run_id IS NULL) AND (active_since IS NULL) AND (late_reply_run_id IS NULL))))",
    "ck_conversation_idle_holds_no_run": "CHECK ((((run_state)::text <> 'idle'::text) OR (active_run_id IS NULL)))",
    "ck_message_action_user_only": "CHECK (((action IS NULL) OR ((role)::text = 'user'::text)))",
    "ck_message_visible_name_operator_only": "CHECK ((((role)::text = 'operator'::text) = (visible_name IS NOT NULL)))",
    "ck_conversation_queue_only_open_bot": "CHECK (((queued_since IS NULL) OR ((closed_at IS NULL) AND ((mode)::text = 'bot'::text))))",
}
# Pinned by what they refuse (test_0007_*, test_0008_*), not by their text.
TELEGRAM_CHECKS = {"ck_binding_telegram_all_or_none", "ck_binding_one_bot_connection", "ck_binding_telegram_pending_secret_connected"}
TABLES = {"alembic_version", "binding", "conversation", "visitor_number_counter", "operator_profile", "operator_alias", "daily_usage", "callback_receipt", "conversation_event", "message", "visitor_token", "delivery", "delivery_backoff"}


def test_head_builds_the_models_schema_from_empty_and_base_removes_it(database):
    config, url = database
    for attempt in ("from empty", "after a downgrade to base"):
        command.upgrade(config, "head")
        command.check(config)  # raises when the migrated schema and the models differ in anything alembic compares
        with psycopg.connect(url) as connection:
            assert _tables(connection) == TABLES, attempt
            indexes = _index_definitions(connection)
            assert {name: indexes.get(name) for name in KEY_INDEXES} == KEY_INDEXES, attempt
            # uq_conversation_binding_visitor_number leads with binding_id: a plain index on it is one more write per insert.
            assert "ix_conversation_binding_id" not in indexes, attempt
            checks = _checks(connection)
            assert {name: checks.get(name) for name in CHECKS} == CHECKS, attempt
            assert set(checks) == set(CHECKS) | TELEGRAM_CHECKS, attempt
            # Dependencies ('f'): a desk's rows are its org's rows, not an independent fraction of them.
            assert _statistics(connection) == {"st_conversation_binding_id_org_id": ("f", ["binding_id", "org_id"])}, attempt
            # The service writes every column itself: a forgotten value must fail, not take a default.
            # Three exceptions: the push order's sequence, the channel every row before the bot API had,
            # and the parts of a push already sent, none on a new row.
            defaults = _column_defaults(connection)
            assert set(defaults) == {"conversation.channel", "delivery.seq", "delivery.parts_sent"}, attempt
            assert "'widget'" in defaults["conversation.channel"] and defaults["delivery.seq"].startswith("nextval("), attempt
            assert defaults["delivery.parts_sent"] == "0", attempt
        command.downgrade(config, "base")
        with psycopg.connect(url) as connection:
            assert _tables(connection) == {"alembic_version"}, attempt
            assert _statistics(connection) == {}, attempt


# What 0005 adds to a conversation (a run paused at a Human approval node); a row written before it has none of them.
RUN_PAUSE_FIELDS = ("run_paused_at", "run_pause_expires_at", "run_notice_sequence")
# What 0008 adds to a desk; a row written before it has none of it.
PENDING_SECRET_FIELDS = ("telegram_pending_secret_hash", "telegram_pending_secret_encrypted")
# What 0007 adds to a desk; a row written before it has none of them.
TELEGRAM_FIELDS = ("telegram_token_encrypted", "telegram_secret_hash", "telegram_bot_id", "telegram_bot_username", "telegram_connected_at")
# What 0006 adds; a row written before it has none of them (nor 0007's or 0008's).
BOT_API_FIELDS = ("channel", "queued_since", "bot_key_encrypted", "delivery_url", "bot_source_mode", "bot_allowed_source_cidrs", "delivery_failing_since", "delivery_last_error", *TELEGRAM_FIELDS, *PENDING_SECRET_FIELDS)


# ---- 0003: when the current holder took the conversation ---------------------------------------

def _insert(connection, table: str, record, *, exclude: tuple[str, ...] = ()) -> None:
    """Insert a domain object as a row, as raw SQL: the models describe the head schema, not this revision's."""
    values = {
        field.name: Jsonb(value) if isinstance(value, (list, dict)) else str(value) if isinstance(value, StrEnum) else value
        for field in fields(record)
        if field.name not in exclude
        for value in (getattr(record, field.name),)
    }
    columns = ", ".join(values)
    placeholders = ", ".join(f"%({name})s" for name in values)
    connection.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", values)


def _event(connection, conversation, type: str, payload: dict, at, stream: str = "conversation") -> None:
    connection.execute(
        "INSERT INTO conversation_event (id, stream, conversation_id, org_id, type, payload, created_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (new_id(), stream, conversation.id, conversation.org_id, type, Jsonb(payload), at),
    )


def _mode_changed(connection, conversation, mode: str, at, stream: str = "conversation") -> None:
    _event(connection, conversation, "mode.changed", {"mode": mode}, at, stream)


def _claimed_at(url) -> dict:
    with psycopg.connect(url) as connection:
        return dict(connection.execute("SELECT id, claimed_at FROM conversation").fetchall())


def test_0003_backfills_the_claim_of_every_held_conversation_and_no_other(database):
    config, url = database
    command.upgrade(config, "0002")
    handed_off_at = utcnow() - timedelta(hours=3)
    first_claim_at, last_claim_at = handed_off_at + timedelta(hours=1), handed_off_at + timedelta(hours=2)
    binding = make_binding()
    with_claim_event = make_conversation(binding, mode="human", handoff_at=handed_off_at)
    events_pruned = make_closed(binding, CloseReason.RESOLVED, mode="human", handoff_at=handed_off_at)
    queued = make_conversation(binding, mode="awaiting_human", handoff_at=handed_off_at)
    with_bot = make_conversation(binding)
    with psycopg.connect(url) as connection:
        _insert(connection, "binding", binding, exclude=BOT_API_FIELDS)
        for conversation in (with_claim_event, events_pruned, queued, with_bot):
            _insert(connection, "conversation", conversation, exclude=("claimed_at", *RUN_PAUSE_FIELDS, *BOT_API_FIELDS))
        _mode_changed(connection, with_claim_event, "awaiting_human", handed_off_at)
        _mode_changed(connection, with_claim_event, "human", first_claim_at)
        _mode_changed(connection, with_claim_event, "human", last_claim_at)
        # The operator's reply after the claim is the conversation's latest event, not a claim.
        replied_at = last_claim_at + timedelta(minutes=5)
        reply = {"id": str(new_id()), "role": "operator", "content": "Hi", "actions": None, "action": None, "visible_name": "Support", "created_at": replied_at.isoformat()}
        _event(connection, with_claim_event, "message.created", reply, replied_at)
        # Only the conversation stream counts.
        _mode_changed(connection, events_pruned, "human", last_claim_at, stream="inbox")
    command.upgrade(config, "head")
    assert _claimed_at(url) == {
        with_claim_event.id: last_claim_at,  # the latest claim the events still record
        events_pruned.id: handed_off_at,  # no claim event left: the hand-off
        queued.id: None,
        with_bot.id: None,
    }


def test_0003_rerun_after_a_failed_backfill_fills_only_the_claims_still_missing(database):
    config, url = database
    command.upgrade(config, "0002")
    handed_off_at = utcnow() - timedelta(hours=3)
    binding = make_binding()
    already_filled, still_missing = (make_conversation(binding, mode="human", handoff_at=handed_off_at) for _ in range(2))
    with psycopg.connect(url) as connection:
        _insert(connection, "binding", binding, exclude=BOT_API_FIELDS)
        for conversation in (already_filled, still_missing):
            _insert(connection, "conversation", conversation, exclude=("claimed_at", *RUN_PAUSE_FIELDS, *BOT_API_FIELDS))
    command.upgrade(config, "head")
    # A backfill that stopped part way: the column is there, one claim set, and no version stamp.
    filled_at = handed_off_at + timedelta(minutes=30)
    with psycopg.connect(url) as connection:
        connection.execute("UPDATE conversation SET claimed_at = %s WHERE id = %s", (filled_at, already_filled.id))
        connection.execute("UPDATE conversation SET claimed_at = NULL WHERE id = %s", (still_missing.id,))
    command.stamp(config, "0002")
    command.upgrade(config, "head")
    assert _claimed_at(url) == {already_filled.id: filled_at, still_missing.id: handed_off_at}


# ---- 0006: the bot API ----------------------------------------------------------------------------

def test_0006_makes_every_existing_conversation_a_widget_one_and_allows_one_open_per_channel(database):
    config, url = database
    command.upgrade(config, "0005")
    binding = make_binding()
    existing = make_conversation(binding, subject="u1")
    with psycopg.connect(url) as connection:
        _insert(connection, "binding", binding, exclude=BOT_API_FIELDS)
        _insert(connection, "conversation", existing, exclude=BOT_API_FIELDS)
    command.upgrade(config, "head")
    with psycopg.connect(url) as connection:
        assert connection.execute("SELECT channel, queued_since FROM conversation WHERE id = %s", (existing.id,)).fetchone() == ("widget", None)
    with psycopg.connect(url) as connection, pytest.raises(psycopg.errors.UniqueViolation):
        _insert(connection, "conversation", make_conversation(binding, subject="u1", channel="widget"))
    with psycopg.connect(url) as connection:
        _insert(connection, "conversation", make_conversation(binding, subject="u1", channel="bot"))
        assert connection.execute("SELECT count(*) FROM conversation WHERE subject = 'u1' AND closed_at IS NULL").fetchone() == (2,)


def test_0006_downgrade_deletes_the_bot_conversations_and_keeps_the_widget_ones(database):
    config, url = database
    command.upgrade(config, "head")
    binding = make_binding()
    # One id on both channels: the previous release would take the bot user for this visitor.
    widget = make_conversation(binding, subject="u1", is_signed=True, channel="widget")
    bot = make_conversation(binding, subject="u1", is_signed=True, channel="bot")
    with psycopg.connect(url) as connection:
        _insert(connection, "binding", binding)
        _insert(connection, "conversation", widget)
        _insert(connection, "conversation", bot)
    command.downgrade(config, "0005")
    with psycopg.connect(url) as connection:
        assert connection.execute("SELECT id FROM conversation").fetchall() == [(widget.id,)]


# ---- 0007: the Telegram connector -----------------------------------------------------------------

CONNECTED = "telegram_token_encrypted = 'encrypted', telegram_secret_hash = repeat('a', 64), telegram_bot_id = {bot_id}, telegram_bot_username = 'desk_bot', telegram_connected_at = now()"


def test_0007_leaves_existing_desks_unconnected_and_their_pushes_unsent(database):
    config, url = database
    command.upgrade(config, "0006")
    binding = make_binding()
    conversation = make_conversation(binding, subject="42", is_signed=True, channel="bot")
    with psycopg.connect(url) as connection:
        _insert(connection, "binding", binding, exclude=(*TELEGRAM_FIELDS, *PENDING_SECRET_FIELDS))
        _insert(connection, "conversation", conversation)
        connection.execute(
            "INSERT INTO delivery (id, binding_id, conversation_id, type, payload, attempts, next_attempt_at, created_at)"
            " VALUES (%s, %s, %s, 'message.created', '{}', 0, now(), now())",
            (new_id(), binding.id, conversation.id),
        )
    command.upgrade(config, "head")
    with psycopg.connect(url) as connection:
        assert connection.execute(f"SELECT {', '.join(TELEGRAM_FIELDS)} FROM binding").fetchall() == [(None, None, None, "", None)]
        assert connection.execute("SELECT parts_sent FROM delivery").fetchall() == [(0,)]


@pytest.mark.parametrize("change", [
    "telegram_token_encrypted = 'encrypted'",
    "telegram_bot_id = 111, telegram_connected_at = now()",
    "bot_key_encrypted = 'encrypted', " + CONNECTED.format(bot_id=111),
], ids=["a token alone", "part of a connection", "a bot key and Telegram"])
def test_0007_refuses_a_half_made_or_double_bot_connection(database, change):
    config, url = database
    command.upgrade(config, "head")
    binding = make_binding()
    with psycopg.connect(url) as connection:
        _insert(connection, "binding", binding)
    with psycopg.connect(url) as connection, pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(f"UPDATE binding SET {change} WHERE id = %s", (binding.id,))


def test_0007_refuses_one_bot_on_two_desks(database):
    config, url = database
    command.upgrade(config, "head")
    first, second = make_binding(), make_binding()
    with psycopg.connect(url) as connection:
        for binding in (first, second):
            _insert(connection, "binding", binding)
        connection.execute(f"UPDATE binding SET {CONNECTED.format(bot_id=111)} WHERE id = %s", (first.id,))
    with psycopg.connect(url) as connection, pytest.raises(psycopg.errors.UniqueViolation):
        connection.execute(f"UPDATE binding SET {CONNECTED.format(bot_id=111)} WHERE id = %s", (second.id,))


# ---- 0008: a reconnect's pending webhook secret ------------------------------------------------

def _columns(connection, table: str) -> set[str]:
    return {name for (name,) in connection.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s", (table,))}


PENDING = "telegram_pending_secret_hash = repeat('b', 64), telegram_pending_secret_encrypted = 'encrypted'"


def test_0008_leaves_existing_desks_without_a_pending_secret_and_its_downgrade_drops_it(database):
    config, url = database
    command.upgrade(config, "0007")
    connected, unconnected = make_binding(), make_binding()
    with psycopg.connect(url) as connection:
        for binding in (connected, unconnected):
            _insert(connection, "binding", binding, exclude=PENDING_SECRET_FIELDS)
        connection.execute(f"UPDATE binding SET {CONNECTED.format(bot_id=111)} WHERE id = %s", (connected.id,))
    command.upgrade(config, "head")
    with psycopg.connect(url) as connection:
        assert connection.execute(f"SELECT {', '.join(PENDING_SECRET_FIELDS)} FROM binding").fetchall() == [(None, None), (None, None)]
        # A reconnect of the connected desk's bot under way.
        connection.execute(f"UPDATE binding SET {PENDING} WHERE id = %s", (connected.id,))
    command.downgrade(config, "0007")
    with psycopg.connect(url) as connection:
        assert set(PENDING_SECRET_FIELDS) & _columns(connection, "binding") == set()
        assert "ck_binding_telegram_pending_secret_connected" not in _checks(connection)
        assert connection.execute("SELECT telegram_bot_id FROM binding WHERE id = %s", (connected.id,)).fetchone() == (111,)


@pytest.mark.parametrize(("connected", "change"), [
    (True, "telegram_pending_secret_hash = repeat('b', 64)"),
    (True, "telegram_pending_secret_encrypted = 'encrypted'"),
    (False, PENDING),
], ids=["a hash without its ciphertext", "a ciphertext without its hash", "on an unconnected desk"])
def test_0008_refuses_half_a_pending_secret_and_one_without_a_connection(database, connected, change):
    # A pending secret replaces a connection's secret; it never makes a connection.
    config, url = database
    command.upgrade(config, "head")
    binding = make_binding()
    with psycopg.connect(url) as connection:
        _insert(connection, "binding", binding)
        if connected:
            connection.execute(f"UPDATE binding SET {CONNECTED.format(bot_id=111)} WHERE id = %s", (binding.id,))
    with psycopg.connect(url) as connection, pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(f"UPDATE binding SET {change} WHERE id = %s", (binding.id,))
