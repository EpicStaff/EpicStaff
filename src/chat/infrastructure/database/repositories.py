from __future__ import (
    annotations,  # a `list` method in the class body shadows the builtin in later annotations
)

import re
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID

from common.utils import utcnow
from domain.enums import (
    BindingStyle,
    Channel,
    InboxOrder,
    InboxSection,
    Mode,
    OnResponseTimeout,
    Role,
    RunState,
    Stream,
)
from domain.errors import AliasTakenError, ClaimTimedOutError
from domain.models import (
    Binding,
    CallbackReceipt,
    Conversation,
    ConversationEvent,
    Delivery,
    InboxBadge,
    Message,
    VisitorToken,
)
from domain.ports.repositories import (
    AbstractBindingRepository,
    AbstractConversationRepository,
    AbstractDeliveryRepository,
    AbstractEventRepository,
    AbstractMessageRepository,
    AbstractOperatorAliasRepository,
    AbstractOperatorProfileRepository,
    AbstractReceiptRepository,
    AbstractUsageRepository,
    AbstractVisitorNumberRepository,
    AbstractVisitorTokenRepository,
)
from domain.public_name import public_name_key
from domain.search import InboxSearch
from psycopg.errors import QueryCanceled
from sqlalchemy import (
    DateTime,
    Interval,
    Update,
    and_,
    any_,
    case,
    delete,
    exists,
    func,
    insert,
    literal,
    literal_column,
    or_,
    select,
    true,
    tuple_,
    update,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from infrastructure.database.mappers import to_domain, to_row, values_of
from infrastructure.database.models import (
    BindingRow,
    CallbackReceiptRow,
    ConversationEventRow,
    ConversationRow,
    DailyUsageRow,
    DeliveryBackoffRow,
    DeliveryRow,
    MessageRow,
    OperatorAliasRow,
    OperatorProfileRow,
    VisitorNumberCounterRow,
    VisitorTokenRow,
)

HISTORY_ROLES = (Role.USER.value, Role.ASSISTANT.value, Role.OPERATOR.value)
# What a past action keeps in a run's `chat_history`: which button, and what it said. An action
# may carry up to CHAT_ACTION_MAX_BYTES (edited tables), and every later run repeats the history,
# so its `params`, `tables` and anything else stay only in the run it started.
HISTORY_ACTION_KEYS = ("type", "action", "text")
# The transaction-level advisory lock that runs the delivery claims one at a time ("chatdlvr").
# The chat database is the chat service's own; besides this one, only the Telegram locks below
# are taken in it.
CLAIM_LOCK_KEY = 0x63686174646C7672
# The key spaces of the Telegram connector's transaction-level advisory locks, one per desk
# ("tgds") and one per Telegram bot ("tgbt"), each with a hash of the id as its second key. They
# use the two-key form, whose keys never meet the one-key CLAIM_LOCK_KEY. The locks are only
# tried, never waited for, so two ids of one hash (a chance of 1 in 2^32) refuse each other with
# a spurious 409 `telegram_change_in_progress` while both run.
TELEGRAM_DESK_LOCK_SPACE = 0x74676473
TELEGRAM_BOT_LOCK_SPACE = 0x74676274
# How long a delivery claim may wait for that lock, and then claim, before Postgres cancels it.
# The claim walks every desk with pending rows, held ones included: about 20 ms at 3,000 such
# desks and 0.3 s at 30,000 (measured), so this leaves room for several times that. It keeps a
# bad plan or a cold cache from holding the lock, and with it every worker's pushes, for longer;
# a claim cancelled by it leased nothing, and its worker claims again on its next round.
CLAIM_STATEMENT_TIMEOUT = "5s"


def _history_action(action: dict) -> dict:
    return {key: action[key] for key in HISTORY_ACTION_KEYS if key in action}


@dataclass(frozen=True)
class _SectionSpec:
    """How one inbox section reads.

    `conditions` are exactly the predicate of the section's partial indexes, as bare columns:
    a bound parameter (`is_test = $3`, `status = $4`) would not imply an index's `NOT is_test`
    or `closed_at IS NULL` under a generic plan, so the index would be skipped once the
    statement is prepared. Hence open and closed are told apart by `closed_at`, not `status`.
    """

    conditions: tuple
    # The one direction the section is read in, whatever the caller asks: oldest key first
    # for a queue, newest first for Closed. None lets `order` pick.
    fixed_order: InboxOrder | None
    # Rows can have a holder, so Mine and the holder-name search can match them.
    held: bool
    # Rows can be signed, so the signed-id search can match them; test conversations never are.
    signed: bool


_OPEN = ConversationRow.closed_at.is_(None)
# A closed conversation never waits, so Waiting needs no `closed_at` test.
_WAITING = (ConversationRow.visitor_waiting_since.is_not(None), ~ConversationRow.is_test)
_IN_PROGRESS = (
    ConversationRow.assigned_operator_id.is_not(None),
    ConversationRow.visitor_waiting_since.is_(None),
    ConversationRow.last_message_at.is_not(None),
    ~ConversationRow.is_test,
    _OPEN,
)
_BOT = (
    ConversationRow.handoff_at.is_(None),
    ConversationRow.last_message_at.is_not(None),
    ~ConversationRow.is_test,
    _OPEN,
)
_CLOSED = (
    ConversationRow.closed_at.is_not(None),
    ConversationRow.last_message_at.is_not(None),
    ~ConversationRow.is_test,
)
_SECTIONS = {
    InboxSection.WAITING: _SectionSpec(
        _WAITING, fixed_order=InboxOrder.OLDEST, held=True, signed=True
    ),
    InboxSection.IN_PROGRESS: _SectionSpec(_IN_PROGRESS, fixed_order=None, held=True, signed=True),
    InboxSection.HUMAN: _SectionSpec(
        (ConversationRow.handoff_at.is_not(None), ~ConversationRow.is_test, _OPEN),
        fixed_order=InboxOrder.OLDEST,
        held=True,
        signed=True,
    ),
    InboxSection.BOT: _SectionSpec(_BOT, fixed_order=None, held=False, signed=True),
    # Open and closed tests alike: an operator's tries stay together.
    InboxSection.TEST: _SectionSpec(
        (ConversationRow.is_test, ConversationRow.last_message_at.is_not(None)),
        fixed_order=None,
        held=True,
        signed=False,
    ),
    # A closed conversation keeps its last holder, so Mine and the holder search reach it.
    InboxSection.CLOSED: _SectionSpec(
        _CLOSED, fixed_order=InboxOrder.NEWEST, held=True, signed=True
    ),
}
# Seconds in a binding column, as an interval the timers add to a timestamp.
_SECOND = literal_column("interval '1 second'", Interval)


def _like_escaped(text: str) -> str:
    """`text` with LIKE's wildcards and escape character taken literally (`ESCAPE '\\'`)."""
    return re.sub(r"([\\%_])", r"\\\1", text)


# The last code point, a noncharacter no id contains: a prefix followed by it is above every string
# that starts with the prefix, in byte (UTF-8) order.
_LAST_CODE_POINT = chr(0x10FFFF)


def _search_matches(
    spec: _SectionSpec,
    org_id: int,
    binding_id: UUID | None,
    search: InboxSearch,
    holder_ids: list[int],
) -> list:
    """The ways `search` can match a row of the section, each one an index can answer.

    A way the section's rows can never match is left out, and so is the holder's name when it
    names nobody. Each way stays an index condition, so the plan can combine them (BitmapOr)
    rather than read the section in order and filter it. Postgres lowers both sides of every
    comparison.

    Args:
        holder_ids: The operators whose name contains the search, looked up beforehand: as a
            literal list its length is known to the plan, where a subquery counts as ten.
    """
    matches = []
    if search.visitor_number is not None:
        # The (binding_id, visitor_number) unique index: the desk, or each desk of the org.
        desks = (
            ConversationRow.binding_id == binding_id
            if binding_id is not None
            else ConversationRow.binding_id
            == any_(
                func.array(
                    select(BindingRow.id).where(BindingRow.org_id == org_id).scalar_subquery()
                )
            )
        )
        matches.append(and_(desks, ConversationRow.visitor_number == search.visitor_number))
    if spec.signed:
        # The prefix as the byte-order range LIKE 'q%' stands for, on the text_pattern_ops index.
        # Not LIKE itself: a prepared statement's generic plan cannot turn a LIKE parameter into
        # an index range, and would read every signed row of the org instead.
        subject, prefix = func.lower(ConversationRow.subject), func.lower(search.text)
        matches.append(
            and_(
                ConversationRow.is_signed,
                subject.op("~>=~", is_comparison=True)(prefix),
                # Grouped: Postgres would read `a ~<~ b || c` as `(a ~<~ b) || c`.
                subject.op("~<~", is_comparison=True)(prefix.concat(_LAST_CODE_POINT).self_group()),
            )
        )
    if spec.held and holder_ids:
        # IS NOT NULL spelled out: it lets the Mine indexes, which only hold held rows, answer.
        matches.append(
            and_(
                ConversationRow.assigned_operator_id.is_not(None),
                ConversationRow.assigned_operator_id.in_(holder_ids),
            )
        )
    return matches


class _Repository:
    def __init__(self, session: AsyncSession):
        self._session = session


class BindingRepository(_Repository, AbstractBindingRepository):
    async def add(self, binding: Binding) -> None:
        self._session.add(to_row(binding, BindingRow))
        await self._session.flush()

    async def get(
        self,
        binding_id: UUID,
        org_id: int | None = None,
        *,
        for_update: bool = False,
        for_share: bool = False,
        for_key_share: bool = False,
    ) -> Binding | None:
        query = select(BindingRow).where(BindingRow.id == binding_id)
        if org_id is not None:
            query = query.where(BindingRow.org_id == org_id)
        if for_update:
            query = query.with_for_update()
        elif for_share:
            query = query.with_for_update(read=True)
        elif for_key_share:
            query = query.with_for_update(read=True, key_share=True)
        row = (await self._session.execute(query)).scalar_one_or_none()
        return to_domain(row, Binding) if row else None

    async def get_with_operator_alias(
        self, binding_id: UUID, user_id: int
    ) -> tuple[Binding, str | None] | None:
        found = (
            await self._session.execute(
                select(BindingRow, OperatorAliasRow.alias)
                .outerjoin(
                    OperatorAliasRow,
                    and_(
                        OperatorAliasRow.binding_id == BindingRow.id,
                        OperatorAliasRow.user_id == user_id,
                    ),
                )
                .where(BindingRow.id == binding_id)
            )
        ).one_or_none()
        if found is None:
            return None
        row, alias = found
        return to_domain(row, Binding), alias

    async def get_by_public_key(
        self, public_key: str, *, for_share: bool = False
    ) -> Binding | None:
        query = select(BindingRow).where(BindingRow.public_key == public_key)
        if for_share:
            query = query.with_for_update(read=True)
        row = (await self._session.execute(query)).scalar_one_or_none()
        return to_domain(row, Binding) if row else None

    async def get_by_telegram_bot_id(
        self, bot_id: int, *, for_update: bool = False
    ) -> Binding | None:
        query = select(BindingRow).where(BindingRow.telegram_bot_id == bot_id)
        if for_update:
            query = query.with_for_update()
        row = (await self._session.execute(query)).scalar_one_or_none()
        return to_domain(row, Binding) if row else None

    async def try_lock_telegram_desk(self, binding_id: UUID) -> bool:
        return await self._try_advisory_xact_lock(TELEGRAM_DESK_LOCK_SPACE, str(binding_id))

    async def try_lock_telegram_bot(self, bot_id: int) -> bool:
        return await self._try_advisory_xact_lock(TELEGRAM_BOT_LOCK_SPACE, str(bot_id))

    async def _try_advisory_xact_lock(self, space: int, key: str) -> bool:
        return (
            await self._session.execute(
                select(func.pg_try_advisory_xact_lock(space, func.hashtext(key)))
            )
        ).scalar_one()

    async def set_telegram_pending_secret(
        self, binding_id: UUID, pending_hash: str, pending_encrypted: str
    ) -> None:
        await self._session.execute(
            update(BindingRow)
            .where(BindingRow.id == binding_id)
            .values(
                telegram_pending_secret_hash=pending_hash,
                telegram_pending_secret_encrypted=pending_encrypted,
            )
        )

    async def promote_telegram_pending_secret(self, binding_id: UUID, pending_hash: str) -> None:
        # Postgres reads every right-hand side from the row as it was: the old pending value.
        await self._session.execute(
            update(BindingRow)
            .where(
                BindingRow.id == binding_id,
                BindingRow.telegram_pending_secret_hash == pending_hash,
            )
            .values(
                telegram_secret_hash=BindingRow.telegram_pending_secret_hash,
                telegram_pending_secret_hash=None,
                telegram_pending_secret_encrypted=None,
            )
        )

    async def list(self, org_id: int) -> list[Binding]:
        rows = (
            await self._session.execute(
                select(BindingRow).where(BindingRow.org_id == org_id).order_by(BindingRow.id)
            )
        ).scalars()
        return [to_domain(row, Binding) for row in rows]

    async def update(self, binding: Binding) -> None:
        await self._session.execute(
            update(BindingRow)
            .where(BindingRow.id == binding.id)
            .values(**values_of(binding, exclude=("id",)))
        )

    async def get_many(self, binding_ids: Collection[UUID]) -> list[Binding]:
        rows = (
            await self._session.execute(
                select(BindingRow).where(BindingRow.id.in_(list(binding_ids)))
            )
        ).scalars()
        return [to_domain(row, Binding) for row in rows]

    async def set_broken_reason(self, binding_id: UUID, reason: str | None) -> None:
        await self._session.execute(
            update(BindingRow)
            .where(BindingRow.id == binding_id)
            .values(broken_reason=reason, updated_at=utcnow())
        )

    async def record_delivery_outcome(
        self, binding_id: UUID, error: str | None, now: datetime
    ) -> None:
        if error is None:
            values = {"delivery_failing_since": None, "delivery_last_error": ""}
            differs = or_(
                BindingRow.delivery_failing_since.is_not(None), BindingRow.delivery_last_error != ""
            )
        else:
            values = {
                "delivery_failing_since": func.coalesce(BindingRow.delivery_failing_since, now),
                "delivery_last_error": error,
            }
            differs = or_(
                BindingRow.delivery_failing_since.is_(None), BindingRow.delivery_last_error != error
            )
        # The condition, not a read first: a row it leaves alone is not written at all.
        await self._session.execute(
            update(BindingRow).where(BindingRow.id == binding_id, differs).values(**values)
        )

    async def delete(self, binding_id: UUID, org_id: int) -> str | None:
        return await self._session.scalar(
            delete(BindingRow)
            .where(BindingRow.id == binding_id, BindingRow.org_id == org_id)
            .returning(BindingRow.name)
        )

    async def delete_all_in_org(self, org_id: int) -> int:
        result = await self._session.execute(delete(BindingRow).where(BindingRow.org_id == org_id))
        return result.rowcount


class ConversationRepository(_Repository, AbstractConversationRepository):
    async def add(self, conversation: Conversation) -> None:
        self._session.add(to_row(conversation, ConversationRow))
        await self._session.flush()

    async def _one(
        self, *conditions, for_update: bool = False, skip_locked: bool = False
    ) -> Conversation | None:
        query = select(ConversationRow).where(*conditions)
        if for_update:
            query = query.with_for_update(skip_locked=skip_locked)
        row = (await self._session.execute(query)).scalar_one_or_none()
        return to_domain(row, Conversation) if row else None

    async def get(
        self,
        conversation_id: UUID,
        org_id: int | None = None,
        *,
        for_update: bool = False,
        skip_locked: bool = False,
    ) -> Conversation | None:
        conditions = [ConversationRow.id == conversation_id]
        if org_id is not None:
            conditions.append(ConversationRow.org_id == org_id)
        return await self._one(*conditions, for_update=for_update, skip_locked=skip_locked)

    async def get_open_by_subject(
        self, binding_id: UUID, subject: str, *, channel: Channel, for_update: bool = False
    ) -> Conversation | None:
        return await self._one(
            ConversationRow.binding_id == binding_id,
            ConversationRow.channel == channel.value,
            ConversationRow.subject == subject,
            _OPEN,
            for_update=for_update,
        )

    async def claim_run_slot(self, conversation_id: UUID) -> bool:
        result = await self._session.execute(
            update(ConversationRow)
            .where(
                ConversationRow.id == conversation_id,
                ConversationRow.run_state == RunState.IDLE.value,
                _OPEN,
            )
            # The pause fields are cleared too: the previous release's container, during an
            # upgrade or after a rollback, frees the slot without clearing them.
            .values(
                run_state=RunState.STARTING.value,
                active_since=utcnow(),
                run_paused_at=None,
                run_pause_expires_at=None,
                run_notice_sequence=None,
            )
            .returning(ConversationRow.id)
        )
        return result.scalar_one_or_none() is not None

    async def update(self, conversation: Conversation) -> None:
        await self._session.execute(
            update(ConversationRow)
            .where(ConversationRow.id == conversation.id)
            .values(**values_of(conversation, exclude=("id",)))
        )

    async def list(
        self,
        org_id: int,
        binding_id: UUID | None,
        section: InboxSection,
        limit: int,
        after: tuple[datetime, UUID] | None,
        mode: Mode | None = None,
        *,
        order: InboxOrder = InboxOrder.NEWEST,
        holder_id: int | None = None,
        search: InboxSearch | None = None,
    ) -> list[Conversation]:
        spec = _SECTIONS[section]
        if holder_id is not None and not spec.held:
            return []
        conditions = [*spec.conditions, ConversationRow.org_id == org_id]
        if binding_id is not None:
            conditions.append(ConversationRow.binding_id == binding_id)
        if mode is not None:
            conditions.append(ConversationRow.mode == mode.value)
        if holder_id is not None:
            conditions.append(ConversationRow.assigned_operator_id == holder_id)
        if search is not None:
            holder_ids = await self._operators_named(org_id, search.text) if spec.held else []
            matches = _search_matches(spec, org_id, binding_id, search, holder_ids)
            if not matches:
                return []
            conditions.append(or_(*matches))
        keyset = (getattr(ConversationRow, section.key_field), ConversationRow.id)
        ascending = (spec.fixed_order or order) == InboxOrder.OLDEST
        if after is not None:
            # Both key columns sort the same direction, so "after" is a plain row comparison.
            row_key = tuple_(*keyset)
            conditions.append(row_key > after if ascending else row_key < after)
        ordering = keyset if ascending else tuple(column.desc() for column in keyset)
        # The limit is written into the statement: as a parameter, a prepared statement's generic
        # plan takes it for a tenth of the rows and walks a whole section in order hoping to stop
        # early, where a selective search should fetch its few rows through their indexes.
        rows = (
            await self._session.execute(
                select(ConversationRow)
                .where(*conditions)
                .order_by(*ordering)
                .limit(literal(limit, literal_execute=True))
            )
        ).scalars()
        return [to_domain(row, Conversation) for row in rows]

    async def _operators_named(self, org_id: int, text: str) -> list[int]:
        """The org's operators whose display name contains `text`, case-insensitively.

        Only the org's own names are read (its range of the primary key), so whether anyone
        matches, and how long finding out takes, depends on nothing outside the org: the search
        is no oracle for other orgs' operators.
        """
        pattern = func.concat("%", func.lower(_like_escaped(text)), "%")
        rows = await self._session.execute(
            select(OperatorProfileRow.user_id).where(
                OperatorProfileRow.org_id == org_id,
                func.lower(OperatorProfileRow.display_name).like(pattern, escape="\\"),
            )
        )
        return list(rows.scalars())

    async def badges(self, org_id: int) -> list[InboxBadge]:
        rows = await self._session.execute(
            select(
                ConversationRow.id,
                ConversationRow.binding_id,
                ConversationRow.assigned_operator_id,
            ).where(*_SECTIONS[InboxSection.WAITING].conditions, ConversationRow.org_id == org_id)
        )
        return [InboxBadge(*row) for row in rows]

    async def unanswered_past_response_time(self, now: datetime, limit: int) -> list[UUID]:
        desks = (
            select(BindingRow.id, BindingRow.response_time_seconds.label("seconds"))
            .where(BindingRow.on_response_timeout == OnResponseTimeout.HANDBACK.value)
            .subquery()
        )
        return await self._overdue_per_desk(
            desks, ConversationRow.visitor_waiting_since, _WAITING, now, limit
        )

    async def inactive_past_close_after(self, now: datetime, limit: int) -> list[UUID]:
        desks = (
            select(BindingRow.id, BindingRow.close_after_seconds.label("seconds"))
            .where(BindingRow.style == BindingStyle.SUPPORT.value)
            .subquery()
        )
        conditions = (
            _OPEN,
            ConversationRow.last_message_at.is_not(None),
            ~ConversationRow.is_test,
            # Written into the statement, so a generic plan still matches the index's predicate.
            ConversationRow.run_state == literal(RunState.IDLE.value, literal_execute=True),
        )
        return await self._overdue_per_desk(
            desks, ConversationRow.last_message_at, conditions, now, limit
        )

    async def _overdue_per_desk(
        self, desks, key, conditions: tuple, now: datetime, limit: int
    ) -> list[UUID]:
        """Up to `limit` ids whose `key` is more than each desk's `seconds` before `now`, in
        deadline order (`key + seconds`), so a desk with a short timeout is never starved by
        one with a long timeout.

        `desks` is a subquery of the desks the rule acts on, with `id` and `seconds` columns.
        Each desk is read as its own range of the partial index `conditions` match, in index
        order, stopping at `limit` (a LATERAL read): desks the rule leaves alone are never read,
        however many conversations pile up there. Two planner settings hold for the rest of the
        transaction: no bitmap scans (with a backlog, a plan made for the actual `now` would
        bitmap read and sort a desk's whole overdue range rather than stop at the limit), and no
        JIT (it would compile this cheap read on every pass).
        """
        await self._session.execute(sql_text("SET LOCAL enable_bitmapscan = off"))
        await self._session.execute(sql_text("SET LOCAL jit = off"))
        window = desks.c.seconds * _SECOND
        # timestamptz explicitly: inferred from the value it would be cast to a plain
        # timestamp, read in the server's time zone.
        deadline = literal(now, DateTime(timezone=True)) - window
        # The limits are written into the statement, as in `list`: as parameters a generic plan
        # would take them for a tenth of the rows.
        batch = literal(limit, literal_execute=True)
        per_desk = (
            select(ConversationRow.id, (key + window).label("due_at"))
            .where(ConversationRow.binding_id == desks.c.id, *conditions, key < deadline)
            .order_by(key, ConversationRow.id)
            .limit(batch)
            .lateral()
        )
        rows = await self._session.execute(
            select(per_desk.c.id)
            .select_from(desks)
            .join(per_desk, true())
            .order_by(per_desk.c.due_at, per_desk.c.id)
            .limit(batch)
        )
        return list(rows.scalars())

    async def idle_queues(self, queued_before: datetime, limit: int) -> list[UUID]:
        # `queued_since IS NOT NULL` leads, so the read is a range of ix_conversation_queued_since.
        rows = await self._session.execute(
            select(ConversationRow.id)
            .where(
                ConversationRow.queued_since.is_not(None),
                ConversationRow.queued_since < queued_before,
                ConversationRow.run_state == RunState.IDLE.value,
                ConversationRow.mode == Mode.BOT.value,
                _OPEN,
            )
            .order_by(ConversationRow.queued_since, ConversationRow.id)
            .limit(limit)
        )
        return list(rows.scalars())

    async def stale_runs(self, older_than: datetime) -> list[tuple[Conversation, int]]:
        rows = await self._session.execute(
            select(ConversationRow, CallbackReceiptRow.session_id)
            .join(CallbackReceiptRow, CallbackReceiptRow.run_id == ConversationRow.active_run_id)
            .where(
                ConversationRow.run_state == RunState.RUNNING.value,
                ConversationRow.active_since < older_than,
            )
        )
        return [(to_domain(row, Conversation), session_id) for row, session_id in rows]

    async def unconfirmed_starts(self, older_than: datetime) -> list[Conversation]:
        rows = (
            await self._session.execute(
                select(ConversationRow).where(
                    ConversationRow.run_state == RunState.STARTING.value,
                    ConversationRow.active_since < older_than,
                )
            )
        ).scalars()
        return [to_domain(row, Conversation) for row in rows]

    async def delete_inactive_batch(self, org_id: int, cutoff: datetime, limit: int) -> int:
        owed_callback = exists().where(
            CallbackReceiptRow.conversation_id == ConversationRow.id,
            CallbackReceiptRow.secret != "",
        )
        last_active = func.coalesce(ConversationRow.last_message_at, ConversationRow.created_at)
        # Open or closed alike, but never while a run is in flight. `idle`, not `active_run_id IS
        # NULL`: a claimed slot is `starting` with no run id until the message and its receipt are
        # stored, and an idle row names no run (ck_conversation_idle_holds_no_run). Rendered
        # literally, so even a generic plan matches ix_conversation_org_id_idle_activity.
        # Every guard against a live row is on the conversation itself: a row another
        # transaction holds is skipped, not waited for, and on one it changed and committed
        # meanwhile (a message, a claimed slot) FOR UPDATE re-checks these columns on the locked
        # version. NOT EXISTS keeps the statement's snapshot, but a receipt is only written under
        # a slot that is no longer idle, so the run-state re-check covers a receipt it misses.
        batch = (
            select(ConversationRow.id)
            .where(
                ConversationRow.org_id == org_id,
                ConversationRow.run_state == literal(RunState.IDLE.value, literal_execute=True),
                last_active < cutoff,
                ~owed_callback,
            )
            # Oldest first, and the order is what makes the plan read
            # ix_conversation_org_id_idle_activity: without it Postgres takes the partial
            # expression index for unselective and scans the table.
            .order_by(last_active)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        # `= ANY(ARRAY(...))`, not `IN (...)`: the batch is then read once, up front, and each
        # of its ids found by primary key. As a semi join the planner hashes the batch against
        # a sequential scan of the whole table.
        result = await self._session.execute(
            delete(ConversationRow).where(
                ConversationRow.id == any_(func.array(batch.scalar_subquery()))
            )
        )
        return result.rowcount

    async def count_in_org(self, org_id: int) -> int:
        # Through the org's bindings, like delete_org_batch, so the count is what a purge deletes.
        org_bindings = select(BindingRow.id).where(BindingRow.org_id == org_id)
        return await self._session.scalar(
            select(func.count())
            .select_from(ConversationRow)
            .where(ConversationRow.binding_id.in_(org_bindings))
        )

    async def delete_org_batch(self, org_id: int, limit: int) -> int:
        # Through the org's bindings, not conversation.org_id: every org_id index on conversation
        # is partial, while uq_conversation_binding_visitor_number leads with binding_id. It is
        # also exactly the set the binding delete that ends an org purge cascades to.
        org_bindings = select(BindingRow.id).where(BindingRow.org_id == org_id)
        batch = (
            select(ConversationRow.id)
            .where(ConversationRow.binding_id.in_(org_bindings))
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(
            delete(ConversationRow).where(
                ConversationRow.id == any_(func.array(batch.scalar_subquery()))
            )
        )
        return result.rowcount


class VisitorNumberRepository(_Repository, AbstractVisitorNumberRepository):
    async def next(self, binding_id: UUID) -> int:
        statement = pg_insert(VisitorNumberCounterRow).values(binding_id=binding_id, last_number=1)
        result = await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["binding_id"],
                set_={"last_number": VisitorNumberCounterRow.last_number + 1},
            ).returning(VisitorNumberCounterRow.last_number)
        )
        return result.scalar_one()


class OperatorProfileRepository(_Repository, AbstractOperatorProfileRepository):
    async def remember(
        self, org_id: int, user_id: int, display_name: str | None, now: datetime
    ) -> str | None:
        # Read first: the common case (the name did not change) then takes no row lock and writes nothing.
        stored = (
            await self._session.execute(
                select(OperatorProfileRow.display_name).where(
                    OperatorProfileRow.org_id == org_id, OperatorProfileRow.user_id == user_id
                )
            )
        ).scalar_one_or_none()
        if display_name is None or display_name == stored:
            return stored
        statement = pg_insert(OperatorProfileRow).values(
            org_id=org_id, user_id=user_id, display_name=display_name, updated_at=now
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["org_id", "user_id"],
                set_={
                    "display_name": statement.excluded.display_name,
                    "updated_at": statement.excluded.updated_at,
                },
            )
        )
        return display_name

    async def names(self, org_id: int, user_ids: Collection[int]) -> dict[int, str]:
        if not user_ids:
            return {}
        rows = await self._session.execute(
            select(OperatorProfileRow.user_id, OperatorProfileRow.display_name).where(
                OperatorProfileRow.org_id == org_id, OperatorProfileRow.user_id.in_(user_ids)
            )
        )
        return dict(rows.tuples().all())

    async def delete_all_in_org(self, org_id: int) -> int:
        result = await self._session.execute(
            delete(OperatorProfileRow).where(OperatorProfileRow.org_id == org_id)
        )
        return result.rowcount


def _violated_constraint(error: IntegrityError) -> str | None:
    return getattr(getattr(error.orig, "diag", None), "constraint_name", None)


class OperatorAliasRepository(_Repository, AbstractOperatorAliasRepository):
    async def get(self, binding_id: UUID, user_id: int) -> str | None:
        return (
            await self._session.execute(
                select(OperatorAliasRow.alias).where(
                    OperatorAliasRow.binding_id == binding_id, OperatorAliasRow.user_id == user_id
                )
            )
        ).scalar_one_or_none()

    async def set(self, binding_id: UUID, user_id: int, alias: str, now: datetime) -> None:
        statement = pg_insert(OperatorAliasRow).values(
            binding_id=binding_id,
            user_id=user_id,
            alias=alias,
            alias_key=public_name_key(alias),
            updated_at=now,
        )
        try:
            # A savepoint takes a refused claim, so the caller's transaction is not aborted.
            async with self._session.begin_nested():
                await self._session.execute(
                    statement.on_conflict_do_update(
                        index_elements=["binding_id", "user_id"],
                        set_={
                            "alias": statement.excluded.alias,
                            "alias_key": statement.excluded.alias_key,
                            "updated_at": statement.excluded.updated_at,
                        },
                    )
                )
        except IntegrityError as error:
            if _violated_constraint(error) == "uq_operator_alias_binding_alias":
                raise AliasTakenError() from error
            raise

    async def clear(self, binding_id: UUID, user_id: int) -> None:
        await self._session.execute(
            delete(OperatorAliasRow).where(
                OperatorAliasRow.binding_id == binding_id, OperatorAliasRow.user_id == user_id
            )
        )

    async def is_taken(self, binding_id: UUID, alias_key: str) -> bool:
        found = await self._session.execute(
            select(OperatorAliasRow.user_id)
            .where(
                OperatorAliasRow.binding_id == binding_id, OperatorAliasRow.alias_key == alias_key
            )
            .limit(1)
        )
        return found.scalar_one_or_none() is not None

    async def mine(self, org_id: int, user_id: int) -> list[tuple[UUID, str]]:
        rows = await self._session.execute(
            select(OperatorAliasRow.binding_id, OperatorAliasRow.alias)
            .join(BindingRow, BindingRow.id == OperatorAliasRow.binding_id)
            .where(BindingRow.org_id == org_id, OperatorAliasRow.user_id == user_id)
            .order_by(OperatorAliasRow.binding_id)
        )
        return list(rows.tuples().all())


class VisitorTokenRepository(_Repository, AbstractVisitorTokenRepository):
    async def add(self, token: VisitorToken) -> None:
        self._session.add(to_row(token, VisitorTokenRow))
        await self._session.flush()

    async def get(self, token_hash: str) -> VisitorToken | None:
        row = await self._session.get(VisitorTokenRow, token_hash)
        return to_domain(row, VisitorToken) if row else None

    async def touch(self, token_hash: str, now: datetime) -> None:
        await self._session.execute(
            update(VisitorTokenRow)
            .where(VisitorTokenRow.token_hash == token_hash)
            .values(last_used_at=now)
        )

    async def delete_for_binding(self, binding_id: UUID) -> int:
        result = await self._session.execute(
            delete(VisitorTokenRow).where(
                VisitorTokenRow.conversation_id.in_(
                    select(ConversationRow.id).where(ConversationRow.binding_id == binding_id)
                )
            )
        )
        return result.rowcount

    async def delete_idle(self, used_before: datetime) -> int:
        result = await self._session.execute(
            delete(VisitorTokenRow).where(VisitorTokenRow.last_used_at < used_before)
        )
        return result.rowcount


class MessageRepository(_Repository, AbstractMessageRepository):
    async def add(self, message: Message) -> None:
        self._session.add(to_row(message, MessageRow))
        await self._session.flush()

    async def set_session(self, message_id: UUID, session_id: int) -> None:
        await self._session.execute(
            update(MessageRow).where(MessageRow.id == message_id).values(session_id=session_id)
        )

    async def page(self, conversation_id: UUID, before: UUID | None, limit: int) -> list[Message]:
        query = select(MessageRow).where(MessageRow.conversation_id == conversation_id)
        if before is not None:
            query = query.where(MessageRow.id < before)
        rows = (
            (await self._session.execute(query.order_by(MessageRow.id.desc()).limit(limit)))
            .scalars()
            .all()
        )
        return [to_domain(row, Message) for row in reversed(rows)]

    async def history(
        self, conversation_id: UUID, window: int, *, excluding: UUID | None = None
    ) -> list[dict]:
        query = select(MessageRow.role, MessageRow.content, MessageRow.action).where(
            MessageRow.conversation_id == conversation_id,
            MessageRow.role.in_(HISTORY_ROLES),
        )
        if excluding is not None:
            query = query.where(MessageRow.id != excluding)
        rows = (
            await self._session.execute(query.order_by(MessageRow.id.desc()).limit(window))
        ).all()
        return [
            {
                "role": role,
                "content": content,
                **({"action": _history_action(action)} if action is not None else {}),
            }
            for role, content, action in reversed(rows)
        ]

    async def latest_user_message(self, conversation_id: UUID) -> Message | None:
        # Backwards along ix_message_conversation_id_id; the user's newest is a few rows back.
        row = await self._session.scalar(
            select(MessageRow)
            .where(
                MessageRow.conversation_id == conversation_id, MessageRow.role == Role.USER.value
            )
            .order_by(MessageRow.id.desc())
            .limit(1)
        )
        return to_domain(row, Message) if row else None

    async def latest(self, conversation_id: UUID) -> Message | None:
        row = await self._session.scalar(
            select(MessageRow)
            .where(MessageRow.conversation_id == conversation_id)
            .order_by(MessageRow.id.desc())
            .limit(1)
        )
        return to_domain(row, Message) if row else None


def _scope(stream: Stream, conversation_id: UUID | None, org_id: int | None) -> list:
    conditions = [ConversationEventRow.stream == stream.value]
    if conversation_id is not None:
        conditions.append(ConversationEventRow.conversation_id == conversation_id)
    if org_id is not None:
        conditions.append(ConversationEventRow.org_id == org_id)
    return conditions


class EventRepository(_Repository, AbstractEventRepository):
    async def add(self, event: ConversationEvent) -> int:
        result = await self._session.execute(
            insert(ConversationEventRow)
            .values(**values_of(event, exclude=("seq",)))
            .returning(ConversationEventRow.seq)
        )
        event.seq = result.scalar_one()
        return event.seq

    async def replay(
        self,
        stream: Stream,
        *,
        conversation_id: UUID | None = None,
        org_id: int | None = None,
        after_seq: int | None,
    ) -> list[ConversationEvent]:
        conditions = _scope(stream, conversation_id, org_id)
        if after_seq is not None:
            conditions.append(ConversationEventRow.seq > after_seq)
        rows = (
            await self._session.execute(
                select(ConversationEventRow).where(*conditions).order_by(ConversationEventRow.seq)
            )
        ).scalars()
        return [to_domain(row, ConversationEvent) for row in rows]

    async def min_seq(
        self, stream: Stream, *, conversation_id: UUID | None = None, org_id: int | None = None
    ) -> int:
        return (
            await self._session.execute(
                select(func.coalesce(func.min(ConversationEventRow.seq), 0)).where(
                    *_scope(stream, conversation_id, org_id)
                )
            )
        ).scalar_one()

    async def max_seq(
        self, stream: Stream, *, conversation_id: UUID | None = None, org_id: int | None = None
    ) -> int:
        return (
            await self._session.execute(
                select(func.coalesce(func.max(ConversationEventRow.seq), 0)).where(
                    *_scope(stream, conversation_id, org_id)
                )
            )
        ).scalar_one()

    async def delete_older_than(self, cutoff: datetime) -> int:
        result = await self._session.execute(
            delete(ConversationEventRow).where(ConversationEventRow.created_at < cutoff)
        )
        return result.rowcount


class UsageRepository(_Repository, AbstractUsageRepository):
    async def add_daily(self, binding_id: UUID, day: date, tokens: int) -> None:
        statement = pg_insert(DailyUsageRow).values(binding_id=binding_id, day=day, tokens=tokens)
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["binding_id", "day"],
                set_={"tokens": DailyUsageRow.tokens + statement.excluded.tokens},
            )
        )

    async def daily_tokens(self, binding_id: UUID, day: date) -> int:
        value = (
            await self._session.execute(
                select(DailyUsageRow.tokens).where(
                    DailyUsageRow.binding_id == binding_id, DailyUsageRow.day == day
                )
            )
        ).scalar_one_or_none()
        return int(value or 0)


class ReceiptRepository(_Repository, AbstractReceiptRepository):
    async def add(self, receipt: CallbackReceipt) -> None:
        self._session.add(to_row(receipt, CallbackReceiptRow))
        await self._session.flush()

    async def get(self, run_id: UUID) -> CallbackReceipt | None:
        row = await self._session.get(CallbackReceiptRow, run_id)
        return to_domain(row, CallbackReceipt) if row else None

    async def bind_session(self, run_id: UUID, session_id: int) -> bool:
        result = await self._session.execute(
            update(CallbackReceiptRow)
            .where(
                CallbackReceiptRow.run_id == run_id,
                or_(
                    CallbackReceiptRow.session_id.is_(None),
                    CallbackReceiptRow.session_id == session_id,
                ),
            )
            .values(session_id=session_id)
            .returning(CallbackReceiptRow.run_id)
        )
        return result.scalar_one_or_none() is not None

    async def mark_received(
        self, run_id: UUID, tokens_counted: int = 0, *, keep_secret: bool = False
    ) -> bool:
        values = {"received_at": utcnow(), "tokens_counted": tokens_counted}
        if not keep_secret:
            values["secret"] = ""
        result = await self._session.execute(
            update(CallbackReceiptRow)
            .where(
                CallbackReceiptRow.run_id == run_id,
                CallbackReceiptRow.received_at.is_(None),
            )
            .values(**values)
            .returning(CallbackReceiptRow.run_id)
        )
        return result.scalar_one_or_none() is not None

    async def raise_tokens_counted(self, run_id: UUID, tokens: int) -> int:
        counted = (
            await self._session.execute(
                select(CallbackReceiptRow.tokens_counted).where(
                    CallbackReceiptRow.run_id == run_id,
                    CallbackReceiptRow.received_at.is_not(None),
                )
            )
        ).scalar_one_or_none()
        if counted is None:
            return 0
        await self._session.execute(
            update(CallbackReceiptRow)
            .where(CallbackReceiptRow.run_id == run_id)
            .values(secret="", tokens_counted=max(counted, tokens))
        )
        return max(0, tokens - counted)

    async def delete_older_than(self, cutoff: datetime) -> int:
        result = await self._session.execute(
            delete(CallbackReceiptRow).where(
                func.coalesce(CallbackReceiptRow.received_at, CallbackReceiptRow.created_at)
                < cutoff
            )
        )
        return result.rowcount


class DeliveryRepository(_Repository, AbstractDeliveryRepository):
    """Only a conversation's first pending row has a `next_attempt_at`; every later row has
    none until the rows before it are gone, so a claim reads each desk's due first rows through
    ix_delivery_binding_id_next_attempt_at and never the backlog queued behind them.

    Every insert and delete keeps that up through `_promote_first`. A claimed row carries its
    lease in `leased_until` until it is deleted or rescheduled: the pushes in flight that the
    claims' shares count, on every worker.
    """

    async def add(self, delivery: Delivery) -> int:
        # Inserted first, which takes the desk's and the conversation's key-share locks through
        # the foreign keys before any delivery row lock: the order `delete_for_binding`'s caller
        # (desk row lock, then the rows) cannot deadlock with.
        result = await self._session.execute(
            insert(DeliveryRow)
            .values(**values_of(delivery, exclude=("seq", "next_attempt_at")), next_attempt_at=None)
            .returning(DeliveryRow.seq)
        )
        delivery.seq = result.scalar_one()
        delivery.next_attempt_at = None
        if await self._promote_first(delivery.conversation_id) == delivery.seq:
            delivery.next_attempt_at = delivery.created_at
        return delivery.seq

    async def _promote_first(self, conversation_id: UUID) -> int | None:
        """Make the conversation's first row due (at its `created_at`) if it has no time yet.

        Run as a statement of its own after an insert or a delete, so it sees what transactions
        that statement waited for committed. The first row is read FOR KEY SHARE: a concurrent
        delete of it waits for this transaction, and its own follow-up promotion then sees this
        transaction's rows; when that delete came first, the read waits for it, skips the
        deleted row and reads on. Either way no row is left without a time behind a first row
        that is gone. Key share does not block a claim or a reschedule (no-key updates).

        Returns:
            The promoted row's `seq`; None when the first row already had a time, or none is left.
        """
        first = aliased(DeliveryRow)
        first_seq = (
            select(first.seq)
            .where(first.conversation_id == conversation_id)
            .order_by(first.seq)
            .limit(1)
            .with_for_update(read=True, key_share=True)
            .scalar_subquery()
        )
        return await self._session.scalar(
            update(DeliveryRow)
            .where(DeliveryRow.seq == first_seq, DeliveryRow.next_attempt_at.is_(None))
            .values(next_attempt_at=DeliveryRow.created_at)
            .returning(DeliveryRow.seq)
            .execution_options(synchronize_session=False)
        )

    async def claim_due(
        self,
        clock: Callable[[], datetime],
        lease: timedelta,
        limit: int,
        *,
        per_desk: int,
        per_org: int,
    ) -> list[Delivery]:
        # Set first, so that it bounds the wait for the lock below as well as the claim: every
        # worker's claim queues behind the one holding the lock (see CLAIM_STATEMENT_TIMEOUT).
        # Local to the transaction, so the pooled connection goes back without it.
        await self._session.execute(
            select(func.set_config("statement_timeout", CLAIM_STATEMENT_TIMEOUT, True))
        )
        try:
            # One claim at a time, across every worker: each claim then counts the pushes every
            # claim before it leased (its statement's snapshot is taken after this lock is
            # granted), so the shares hold for the whole cluster, not per worker. A claim never
            # waits on a row lock (SKIP LOCKED), so it holds this lock only while its statement
            # walks the desks with pending rows.
            await self._session.execute(select(func.pg_advisory_xact_lock(CLAIM_LOCK_KEY)))
            # Read once the lock is held: time spent waiting for it neither shortens the lease
            # (another worker would take the row again while this one still pushes it) nor
            # makes the claim count leases that ran out meanwhile.
            now = clock()
            # Each desk's read must stay an index range read that stops at its limit, whatever
            # plan is cached: no bitmap scan (it would read and sort a flooded desk's every due
            # row), and no JIT, which would compile this cheap read on every claim.
            await self._session.execute(sql_text("SET LOCAL enable_bitmapscan = off"))
            await self._session.execute(sql_text("SET LOCAL jit = off"))
            rows = await self._session.scalars(
                self._claim_statement(now, now + lease, limit, per_desk=per_desk, per_org=per_org)
            )
        except OperationalError as error:
            if isinstance(error.orig, QueryCanceled):
                raise ClaimTimedOutError() from error
            raise
        return sorted((to_domain(row, Delivery) for row in rows), key=lambda row: row.seq)

    @staticmethod
    def _claim_statement(
        now: datetime, lease_until: datetime, limit: int, *, per_desk: int, per_org: int
    ) -> Update:
        """The claim's UPDATE ... RETURNING; see `claim_due` for the session settings it needs.

        Rows go by load, not age: a row's place is its org's pushes in flight plus its rank among
        the org's candidates, then its desk's pushes in flight plus its rank in the desk, then
        `next_attempt_at, seq`. An org or desk with nothing in flight is first in line for the
        next free slot, however old another tenant's backlog is.
        """
        per_desk_value = literal(per_desk, literal_execute=True)
        per_org_value = literal(per_org, literal_execute=True)
        # The desks with pending rows, one index probe each: the next desk is the lowest
        # binding_id above the one before (a loose index scan; Postgres 15 has no skip scan).
        # ORDER BY + LIMIT 1, not min(): Postgres 15 has no min(uuid). The last step finds none
        # and yields NULL, which ends the walk.
        first = aliased(DeliveryRow)
        desks = select(
            select(first.binding_id)
            .order_by(first.binding_id)
            .limit(1)
            .scalar_subquery()
            .label("binding_id")
        ).cte("desk", recursive=True)
        following = aliased(DeliveryRow)
        desks = desks.union_all(
            select(
                select(following.binding_id)
                .where(following.binding_id > desks.c.binding_id)
                .order_by(following.binding_id)
                .limit(1)
                .scalar_subquery()
            ).where(desks.c.binding_id.is_not(None))
        )
        # The pushes in flight on every worker: rows under a lease that has not run out. A
        # worker that died mid-push stops counting when its lease ends, and its rows are due
        # again then. Read through the partial ix_delivery_leased_until, which holds only the
        # rows in flight (and those of dead workers until they are claimed again): its size
        # follows the workers' pools, never the backlog. The IS NOT NULL is the index's own
        # predicate, spelled out for the estimate: under a generic plan `leased_until > $1`
        # alone is guessed at a third of the table, which could tip the read to a full scan.
        leased = aliased(DeliveryRow)
        desk_pushes = (
            select(leased.binding_id, func.count().label("pushes"))
            .where(leased.leased_until.is_not(None), leased.leased_until > now)
            .group_by(leased.binding_id)
            .cte("desk_pushes")
        )
        org_leased = aliased(DeliveryRow)
        org_desk = aliased(BindingRow)
        org_pushes = (
            select(org_desk.org_id, func.count().label("pushes"))
            .select_from(org_leased)
            .join(org_desk, org_desk.id == org_leased.binding_id)
            .where(org_leased.leased_until.is_not(None), org_leased.leased_until > now)
            .group_by(org_desk.org_id)
            .cte("org_pushes")
        )
        desk = aliased(BindingRow)
        held = DeliveryBackoffRow
        desk_in_flight = func.coalesce(desk_pushes.c.pushes, 0)
        org_in_flight = func.coalesce(org_pushes.c.pushes, 0)
        # A desk whose hold ran out sends one probe push; the others, their full share. Neither
        # beyond what its org has left.
        desk_cap = case((held.binding_id.is_(None), per_desk_value), else_=1)
        room = (
            select(
                desks.c.binding_id,
                desk.org_id,
                desk_in_flight.label("desk_pushes"),
                org_in_flight.label("org_pushes"),
                func.least(desk_cap - desk_in_flight, per_org_value - org_in_flight).label("room"),
            )
            .select_from(desks)
            .join(desk, desk.id == desks.c.binding_id)
            .outerjoin(held, held.binding_id == desks.c.binding_id)
            .outerjoin(desk_pushes, desk_pushes.c.binding_id == desks.c.binding_id)
            .outerjoin(org_pushes, org_pushes.c.org_id == desk.org_id)
            .where(or_(held.retry_at.is_(None), held.retry_at <= now))
            .subquery("room")
        )
        row = aliased(DeliveryRow)
        desk_due = (
            select(row.seq, row.next_attempt_at)
            .where(row.binding_id == room.c.binding_id, row.next_attempt_at <= now)
            .order_by(row.next_attempt_at, row.seq)
            .limit(room.c.room)
            .lateral("desk_due")
        )
        # A desk or org at its share has no room and reads none of its rows.
        candidate = (
            select(
                room.c.org_id,
                room.c.org_pushes,
                desk_due.c.seq,
                desk_due.c.next_attempt_at,
                (
                    room.c.desk_pushes
                    + func.row_number().over(
                        partition_by=room.c.binding_id,
                        order_by=(desk_due.c.next_attempt_at, desk_due.c.seq),
                    )
                ).label("desk_position"),
            )
            .select_from(room)
            .join(desk_due, true())
            .where(room.c.room > 0)
            .subquery("candidate")
        )
        # Within an org its desks take turns: the org's rows are ranked by their desk's place.
        ranked = select(
            candidate.c.seq,
            candidate.c.next_attempt_at,
            candidate.c.desk_position,
            (
                candidate.c.org_pushes
                + func.row_number().over(
                    partition_by=candidate.c.org_id,
                    order_by=(
                        candidate.c.desk_position,
                        candidate.c.next_attempt_at,
                        candidate.c.seq,
                    ),
                )
            ).label("org_position"),
        ).subquery("ranked")
        candidates = (
            select(ranked.c.seq)
            .where(ranked.c.org_position <= per_org_value)
            .order_by(
                ranked.c.org_position,
                ranked.c.desk_position,
                ranked.c.next_attempt_at,
                ranked.c.seq,
            )
            .limit(literal(limit, literal_execute=True))
        )
        earlier = aliased(DeliveryRow)
        # Only a first row ever has a time, so this probe always passes; it is kept so that the
        # bot's order never rests on every writer holding the conversation lock. One index probe
        # per candidate, at most `limit` of them.
        has_earlier = exists().where(
            earlier.conversation_id == DeliveryRow.conversation_id, earlier.seq < DeliveryRow.seq
        )
        # The candidates are read without a lock, then locked here, FOR NO KEY UPDATE (the lock
        # the update below takes), so that a writer's key-share lock on a first row
        # (`_promote_first`) does not skip it. A row another claim leased and committed
        # meanwhile is re-checked under the lock, where `next_attempt_at` is then its lease, and
        # left out; one it still holds is skipped. `= ANY(ARRAY(...))`, as in
        # `delete_inactive_batch`: the batch is read once, and each row found by its key.
        due = (
            select(DeliveryRow.seq)
            .where(
                DeliveryRow.seq == any_(func.array(candidates.scalar_subquery())),
                DeliveryRow.next_attempt_at <= now,
                ~has_earlier,
            )
            .with_for_update(skip_locked=True, key_share=True)
        )
        # `leased_until` marks the row in flight (what the next claims count); `next_attempt_at`
        # keeps it from being due again before the lease ends.
        return (
            update(DeliveryRow)
            .where(DeliveryRow.seq == any_(func.array(due.scalar_subquery())))
            .values(
                next_attempt_at=lease_until,
                leased_until=lease_until,
                attempts=DeliveryRow.attempts + 1,
            )
            .returning(DeliveryRow)
            .execution_options(synchronize_session=False)
        )

    async def back_off_desk(
        self, binding_id: UUID, now: datetime, wait_for: Callable[[int], timedelta]
    ) -> None:
        # The desk row first, FOR KEY SHARE, then the hold's row: the order a desk's delete (the
        # desk, then its cascade) and `delete_for_binding`'s callers take, so neither waits for
        # the other in a circle. A desk being deleted is waited for and then not found.
        desk = await self._session.scalar(
            select(BindingRow.id)
            .where(BindingRow.id == binding_id)
            .with_for_update(read=True, key_share=True)
        )
        if desk is None:
            return
        current = (
            await self._session.execute(
                select(DeliveryBackoffRow.failures, DeliveryBackoffRow.retry_at)
                .where(DeliveryBackoffRow.binding_id == binding_id)
                .with_for_update()
            )
        ).one_or_none()
        if current is not None and current.retry_at > now:
            return
        failures = (current.failures if current else 0) + 1
        statement = pg_insert(DeliveryBackoffRow).values(
            binding_id=binding_id, failures=failures, retry_at=now + wait_for(failures)
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[DeliveryBackoffRow.binding_id],
                set_={
                    "failures": statement.excluded.failures,
                    "retry_at": statement.excluded.retry_at,
                },
                # A failure of the same window inserted it first, while this one read none.
                where=DeliveryBackoffRow.retry_at <= now,
            )
        )

    async def clear_desk_backoff(self, binding_id: UUID) -> None:
        await self._session.execute(
            delete(DeliveryBackoffRow).where(DeliveryBackoffRow.binding_id == binding_id)
        )

    async def delete(self, seq: int) -> None:
        conversation_id = await self._session.scalar(
            delete(DeliveryRow)
            .where(DeliveryRow.seq == seq)
            .returning(DeliveryRow.conversation_id)
            .execution_options(synchronize_session=False)
        )
        if conversation_id is not None:
            await self._promote_first(conversation_id)

    async def reschedule(self, seq: int, next_attempt_at: datetime, *, parts_sent: int) -> None:
        # No longer in flight: a backing-off row takes no slot of its desk's share.
        await self._session.execute(
            update(DeliveryRow)
            .where(DeliveryRow.seq == seq)
            .values(next_attempt_at=next_attempt_at, leased_until=None, parts_sent=parts_sent)
        )

    async def delete_for_binding(self, binding_id: UUID) -> int:
        result = await self._session.execute(
            delete(DeliveryRow).where(DeliveryRow.binding_id == binding_id)
        )
        # A row a write committed while the delete waited for its lock is not in the delete's
        # snapshot and stays. Its conversation's first row is then gone, so the first of what
        # stays is made due; a claim drops it, as the desk pushes no more. Under the desk row
        # lock the callers hold, nothing stays and this reads no row.
        remaining = aliased(DeliveryRow)
        first_seqs = (
            select(func.min(remaining.seq))
            .where(remaining.binding_id == binding_id)
            .group_by(remaining.conversation_id)
        )
        await self._session.execute(
            update(DeliveryRow)
            .where(DeliveryRow.seq.in_(first_seqs), DeliveryRow.next_attempt_at.is_(None))
            .values(next_attempt_at=DeliveryRow.created_at)
            .execution_options(synchronize_session=False)
        )
        # The hold was earned by the URL or key now gone: the next ones start without it.
        await self.clear_desk_backoff(binding_id)
        return result.rowcount
