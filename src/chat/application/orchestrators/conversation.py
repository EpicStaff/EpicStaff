import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from common.humanize import Rate
from common.logging import error_summary
from common.utils import client_network, new_id, utc_today, utcnow
from domain.enums import (
    Channel,
    CloseReason,
    IdentityMode,
    Mode,
    OnBudgetExhausted,
    Role,
    RunState,
    SubmitState,
)
from domain.errors import (
    TRY_AGAIN_MESSAGE,
    BindingBrokenError,
    BindingInactiveError,
    ConversationClosedError,
    FlowNotFoundError,
    FlowStartError,
    FlowUnavailableError,
    InvalidBotKeyError,
    InvalidTokenError,
    MessageTooLongError,
    NotATestConversationError,
    NotFoundError,
    OriginNotAllowedError,
    RateLimitedError,
    RunInProgressError,
    SessionMismatchError,
    UpstreamUnavailableError,
)
from domain.models import Binding, CallbackReceipt, Conversation, Message, VisitorToken
from loguru import logger
from sqlalchemy.exc import IntegrityError

from application.orchestrators import budgets
from application.orchestrators.events import Emitter, store_message
from application.orchestrators.handoff import can_hand_off, hand_off
from application.orchestrators.lifecycle import close_conversation, free_run_slot, stop_session
from application.ports import (
    AbstractFanout,
    AbstractFlowRunner,
    AbstractRateLimiter,
    AbstractUnitOfWork,
)
from application.results import ApplyOutcome, ApplyResult, EndResult, SubmitResult
from application.tokens import (
    identity_subject,
    issue_visitor_token,
    new_callback_secret,
    visitor_token_hash,
)

__all__ = [
    "ApplyOutcome",
    "ApplyResult",
    "ConversationOrchestrator",
    "PublicLimits",
    "RunConfig",
    "SubmitResult",
    "parse_end_node_result",
]

IDENTITY_MAX_LIFETIME_SECONDS = 3600

# The system notice a failed run leaves (the flow is gone, could not start, ended without a reply
# or stopped). Visitors, operators, bridges and Telegram all read this one stored row, so it names
# no technical cause: that is in the logs, `run.finished` and the binding's broken reason. It
# promises a person only when the run's outcome hands the conversation to one.
HANDED_OFF_NOTICE = "Something went wrong. A person will reply to you soon."
TRY_AGAIN_NOTICE = TRY_AGAIN_MESSAGE


@dataclass(frozen=True)
class RunConfig:
    # Django posts a run's result to `<callback_url>/<run id>`.
    callback_url: str
    ip_message_rate: Rate
    ip_conversation_rate: Rate


@dataclass(frozen=True)
class PublicLimits:
    """What a visitor message may carry beyond its desk's own limits: the deployment's, for every desk.

    The widget reads them from the conversation state; the public API enforces the byte limits
    on `action` and `chat_extra_data`.
    """

    action_max_bytes: int
    extra_data_max_bytes: int


def _storable_text(text: str) -> str:
    """Return `text` without NUL (U+0000) or surrogate code points.

    Postgres text and JSONB cannot store NUL, and psycopg cannot encode a surrogate code point
    as UTF-8. A decoded string can still hold some: `json.loads` turns an unpaired escape such
    as "\\ud800" into a lone surrogate, and decodes bytes with "surrogatepass", so a pair sent
    as raw CESU-8 bytes arrives as two separate surrogates. A round trip through UTF-16 joins
    each such adjacent high-low pair into its one character and replaces every remaining
    surrogate with U+FFFD, marking where text was lost (the UTF-8 encoder's "?" would not).
    NUL goes first, so a pair it separated is joined too.
    """
    without_nul = text.replace("\x00", "")
    return without_nul.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _storable(value: object) -> object:
    """Return a copy of JSON-decoded `value` with `_storable_text` applied to every string, keys included.

    Keys of one object that differ only in NUL or surrogates become equal once cleaned; the
    last of them wins, as with a duplicate key in the JSON itself.

    A loop, not recursion: the JSON decoder accepts nesting deeper than Python's recursion
    limit, and a result that fails here could never be applied.
    """
    root = [value]
    pending: list[tuple[list | dict, int | str]] = [(root, 0)]
    while pending:
        container, key = pending.pop()
        item = container[key]
        if isinstance(item, str):
            container[key] = _storable_text(item)
        elif isinstance(item, list):
            copy = list(item)
            container[key] = copy
            pending.extend((copy, index) for index in range(len(copy)))
        elif isinstance(item, dict):
            copy = {_storable_text(name): entry for name, entry in item.items()}
            container[key] = copy
            pending.extend((copy, name) for name in copy)
    return root[0]


def parse_end_node_result(result: object) -> EndResult:
    """Read the flow contract's outputs; anything malformed becomes "no reply".

    Text Postgres cannot store (see `_storable_text`) is cleaned out of the reply and the
    actions rather than refused: a run whose result fails to store is never released, so its
    conversation would stay "processing" for good.
    """
    if not isinstance(result, dict):
        return EndResult(reply=None, actions=None, request_human=False)
    reply = result.get("reply")
    reply = _storable_text(reply) if isinstance(reply, str) else ""
    actions = result.get("actions")
    return EndResult(
        reply=reply if reply.strip() else None,
        actions=_storable(actions) if isinstance(actions, list) else None,
        request_human=result.get("request_human") is True,
    )


def run_variables(conversation: Conversation, history: list[dict], message: Message) -> dict:
    """The flow's start variables: the same six on every run, declared by the flow or not.

    A past action goes into `chat_history` cut down (`MessageRepository.history`); `action` is
    the current one, whole. The contract is documented in docs/chat/flow-contract.md.
    """
    return {
        "chat_history": history,
        "user_message": message.content,
        "action": message.action,
        "chat_extra_data": conversation.chat_extra_data,
        "chat_user_id": conversation.chat_user_id,
        "chat_conversation_id": str(conversation.id),
    }


def _stored_extra_data(chat_extra_data: dict) -> dict | None:
    """{} clears to no value: a null run variable replaces a default the flow declares, {} would merge into it."""
    return chat_extra_data or None


def _normalize_origin(origin: str | None) -> str:
    return (origin or "").strip().rstrip("/").lower()


# A token used again within this long keeps its stored `last_used_at`: no write on every request.
VISITOR_TOKEN_REFRESH = timedelta(hours=1)


def gate_active(binding: Binding, is_test: bool) -> None:
    """Inactive → 410, except for test conversations, so a flow can be tried before it goes live."""
    if not binding.is_active and not is_test:
        raise BindingInactiveError()


def gate_desk(binding: Binding, is_test: bool = False) -> None:
    """Inactive → 410 (test conversations excepted), broken → 503: whether the desk takes messages."""
    gate_active(binding, is_test)
    if binding.broken_reason:
        raise BindingBrokenError()  # the stored reason is for operators, not visitors


def gate(binding: Binding, origin: str | None, is_test: bool) -> None:
    """Lifecycle step 2: inactive → 410, broken → 503, origin not allowed → 403.

    Test conversations skip the active and origin checks, so a flow can be tried before it goes live.
    """
    gate_desk(binding, is_test)
    if is_test:
        return
    allowed = {_normalize_origin(item) for item in binding.allowed_origins}
    normalized = _normalize_origin(origin)
    if not normalized or normalized not in allowed:
        raise OriginNotAllowedError()


def _message_content(binding: Binding, content: str, action: dict | None) -> str:
    """The content to store: blank becomes "" on an action reply.

    Raises:
        MessageTooLongError: Blank without an action, or longer than the desk allows.
    """
    if not content.strip():
        if action is None:
            raise MessageTooLongError()
        content = ""
    if len(content) > binding.max_message_length:
        raise MessageTooLongError()
    return content


@dataclass(frozen=True)
class _Inbound:
    """An end user's message, checked and not yet stored."""

    content: str
    action: dict | None
    # Replaces the conversation's stored value once the message is stored; None keeps it.
    chat_extra_data: dict | None


def _total_tokens(session_id: int, token_usage: dict | None) -> int:
    value = (token_usage or {}).get("total_tokens") or 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        logger.warning(
            "Session {} reported non-integer total_tokens {!r}; counted as 0", session_id, value
        )
        return 0


class ConversationOrchestrator:
    """Every public-side decision about a conversation, in the spec's lifecycle order."""

    def __init__(
        self,
        uow_factory: Callable[[], AbstractUnitOfWork],
        *,
        flows: AbstractFlowRunner,
        fanout: AbstractFanout,
        limiter: AbstractRateLimiter,
        config: RunConfig,
        visitor_token_idle_seconds: int,
    ):
        self._uow = uow_factory
        self._flows = flows
        self._fanout = fanout
        self._limiter = limiter
        self._config = config
        self._token_idle = timedelta(seconds=visitor_token_idle_seconds)
        # Refresh well inside the TTL, so a token in use never expires between two refreshes.
        self._token_refresh = min(VISITOR_TOKEN_REFRESH, self._token_idle / 2)

    # ---- creation and lookup -------------------------------------------------------------------

    async def create(
        self,
        public_key: str,
        identity_token: str | None,
        origin: str | None,
        client_ip: str,
        *,
        chat_extra_data: dict | None = None,
    ) -> tuple[Conversation, str, Binding]:
        """A widget's first call: find the binding by public key, mint a visitor token.

        `chat_extra_data` is stored on a new conversation; on a signed binding's existing one a
        non-null value replaces the stored one. {} stores no value.

        Returns:
            The conversation (on signed bindings the customer's open one, if any: a closed one
            is never resumed), a fresh visitor token, and the binding, whose display names the
            widget shows.
        """
        async with self._uow() as uow:
            # Shared lock until commit: a rotate-key or identity switch (FOR UPDATE) waits for this token,
            # then revokes it; a create behind a rotation re-reads the row, misses the old key and 404s.
            binding = await uow.bindings.get_by_public_key(public_key, for_share=True)
            if binding is None:
                raise NotFoundError("Unknown public key.")
            gate(binding, origin, is_test=False)
            limit, window = self._config.ip_conversation_rate
            retry_after = await self._limiter.hit(
                f"chat:rl:ipconv:{client_network(client_ip)}:{int(time.time() // window)}",
                limit,
                window,
            )
            if retry_after:
                raise RateLimitedError(retry_after)
            if binding.identity_mode == IdentityMode.SIGNED:
                subject = identity_subject(
                    identity_token,
                    binding.identity_secret or "",
                    now=int(time.time()),
                    max_lifetime_seconds=IDENTITY_MAX_LIFETIME_SECONDS,
                )
            else:
                subject = secrets.token_urlsafe(16)
            token, token_hash = issue_visitor_token()
            try:
                conversation = await self._bind_token(
                    uow, binding, subject, token_hash, chat_extra_data
                )
                await uow.commit()
            except IntegrityError as error:
                # Two devices of one signed subject raced to create its open conversation; join the winner's.
                await uow.rollback()
                # The rollback dropped the shared lock; a binding changed meanwhile issues no token.
                relocked = await uow.bindings.get_by_public_key(public_key, for_share=True)
                if relocked is None or relocked.identity_mode != binding.identity_mode:
                    raise NotFoundError("Unknown public key.") from error
                conversation = await self._bind_token(
                    uow, binding, subject, token_hash, chat_extra_data
                )
                await uow.commit()
        return conversation, token, binding

    async def _bind_token(
        self,
        uow: AbstractUnitOfWork,
        binding: Binding,
        subject: str,
        token_hash: str,
        chat_extra_data: dict | None,
    ) -> Conversation:
        """The subject's open conversation (created when it has none) plus one more device token for it."""
        replaces_extra_data = chat_extra_data is not None
        # Always locked: a lock waiting on a close re-checks `closed_at IS NULL` once the close
        # commits, so a device racing an end gets a new conversation, not the closed one.
        conversation = await uow.conversations.get_open_by_subject(
            binding.id, subject, channel=Channel.WIDGET, for_update=True
        )
        if conversation is None:
            conversation = await self._add_conversation(
                uow,
                binding,
                subject,
                is_test=False,
                is_signed=binding.identity_mode == IdentityMode.SIGNED,
                chat_extra_data=_stored_extra_data(chat_extra_data),
            )
        elif replaces_extra_data:
            conversation.chat_extra_data = _stored_extra_data(chat_extra_data)
            await uow.conversations.update(conversation)
        await self._add_visitor_token(uow, conversation.id, token_hash)
        return conversation

    @staticmethod
    async def _add_visitor_token(
        uow: AbstractUnitOfWork, conversation_id: UUID, token_hash: str
    ) -> None:
        now = utcnow()
        await uow.visitor_tokens.add(VisitorToken(token_hash, conversation_id, now, now))

    async def create_test(self, binding_id: UUID, org_id: int) -> tuple[dict, str]:
        """An operator's simulate panel: a test conversation that skips the origin check.

        Returns:
            The conversation's inbox row, as `conversation.updated` carried it, and a visitor token.
        """
        async with self._uow() as uow:
            # Locked before the counter row, as `create` does: a desk delete then waits here, rather
            # than holding the binding while its cascade waits for the counter row this create holds.
            binding = await uow.bindings.get(binding_id, org_id=org_id, for_share=True)
            if binding is None:
                raise NotFoundError()
            token, token_hash = issue_visitor_token()
            conversation = await self._add_conversation(
                uow, binding, f"test-{secrets.token_urlsafe(8)}", is_test=True
            )
            await self._add_visitor_token(uow, conversation.id, token_hash)
            emitter = Emitter(uow, self._fanout)
            row = await emitter.conversation_updated(conversation)
            await uow.commit()
            await emitter.flush()
        return row, token

    async def issue_test_visitor_token(self, conversation_id: UUID, org_id: int) -> str:
        """One more visitor token for an operator's test conversation; earlier tokens stay valid.

        The server keeps only token hashes, so this is how an operator writes as the visitor
        again after the page that held the first token is gone.

        Raises:
            NotFoundError: No such conversation in `org_id`.
            NotATestConversationError: A real visitor's conversation: operators never get its token.
        """
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id, org_id=org_id)
            if conversation is None:
                raise NotFoundError()
            if not conversation.is_test:
                raise NotATestConversationError()
            token, token_hash = issue_visitor_token()
            await self._add_visitor_token(uow, conversation.id, token_hash)
            await uow.commit()
        return token

    @staticmethod
    async def _add_conversation(
        uow: AbstractUnitOfWork,
        binding: Binding,
        subject: str,
        *,
        is_test: bool,
        is_signed: bool = False,
        chat_extra_data: dict | None = None,
        channel: Channel = Channel.WIDGET,
    ) -> Conversation:
        """Insert a new conversation, numbered in this transaction: a rollback gives the number back.

        The caller holds a shared lock on the binding: the counter row comes second, after the
        binding, on every path, so a binding delete (binding, then counter) cannot deadlock it.
        """
        conversation = Conversation(
            id=new_id(),
            binding_id=binding.id,
            org_id=binding.org_id,
            subject=subject,
            visitor_number=await uow.visitor_numbers.next(binding.id),
            is_test=is_test,
            mode=Mode.BOT,
            assigned_operator_id=None,
            run_state=RunState.IDLE,
            active_run_id=None,
            active_since=None,
            tokens_used=0,
            turns=0,
            usage_day=utc_today(),
            tokens_today=0,
            turns_today=0,
            last_message_at=None,
            last_message_preview="",
            handoff_reason="",
            created_at=utcnow(),
            channel=channel,
            chat_extra_data=chat_extra_data,
            is_signed=is_signed,
        )
        await uow.conversations.add(conversation)
        return conversation

    async def _resolve(
        self,
        uow: AbstractUnitOfWork,
        conversation_id: UUID,
        visitor_token: str | None,
        *,
        for_update: bool = False,
    ) -> Conversation:
        if not visitor_token:
            raise InvalidTokenError()
        token = await uow.visitor_tokens.get(visitor_token_hash(visitor_token))
        now = utcnow()
        # An idle-expired token answers exactly like an unknown one.
        if token is None or token.last_used_at < now - self._token_idle:
            raise InvalidTokenError()
        if token.conversation_id != conversation_id:
            raise NotFoundError()
        conversation = await uow.conversations.get(token.conversation_id, for_update=for_update)
        if conversation is None:  # deleted between the token lookup and the read
            raise NotFoundError()
        # After the conversation read: the conversation lock comes first, as on every write path.
        if token.last_used_at < now - self._token_refresh:
            await uow.visitor_tokens.touch(token.token_hash, now)
        return conversation

    async def resolve(
        self, conversation_id: UUID, visitor_token: str | None
    ) -> tuple[Conversation, Binding]:
        """For the visitor's reads: unknown or idle-expired token → 401, another conversation's → 404,
        inactive binding → 410 (test conversations excepted). Commits the token's refresh.

        Returns:
            The conversation and its binding, read in the same transaction.
        """
        async with self._uow() as uow:
            conversation = await self._resolve(uow, conversation_id, visitor_token)
            binding = await uow.bindings.get(conversation.binding_id)
            if binding is None:  # deleted after the unlocked conversation read
                raise NotFoundError()
            gate_active(binding, conversation.is_test)
            await uow.commit()
        return conversation, binding

    async def check_streamable(self, conversation_id: UUID) -> None:
        """At stream connect: the ticket was issued up to a ticket TTL ago, so re-check the binding."""
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id)
            binding = await uow.bindings.get(conversation.binding_id) if conversation else None
            if binding is None:
                raise NotFoundError()
            gate_active(binding, conversation.is_test)

    async def messages(
        self, conversation_id: UUID, before: UUID | None, limit: int
    ) -> list[Message]:
        async with self._uow() as uow:
            return await uow.messages.page(conversation_id, before, limit)

    async def end(
        self, conversation_id: UUID, visitor_token: str | None, origin: str | None
    ) -> tuple[Conversation, Binding]:
        """The visitor's "Start a new chat": close the conversation (reason `ended`).

        Checked like a message: the visitor token, then the binding's gate (inactive → 410,
        broken → 503, origin → 403). Idempotent: a conversation already closed, for any reason,
        is answered as it is. A run in flight is stopped; its late callback only counts tokens.
        The visitor's tokens stay valid, so the history can still be read.

        Returns:
            The conversation and its binding, read in the same transaction.
        """
        async with self._uow() as uow:
            conversation = await self._resolve(uow, conversation_id, visitor_token, for_update=True)
            binding = await uow.bindings.get(conversation.binding_id)
            gate(binding, origin, conversation.is_test)
            if not conversation.is_open:
                await uow.commit()
                return conversation, binding
            emitter = Emitter(uow, self._fanout)
            _, session_to_stop = await close_conversation(
                uow, emitter, conversation, CloseReason.ENDED, utcnow()
            )
            await uow.conversations.update(conversation)
            await uow.commit()
            await emitter.flush()
        await stop_session(self._flows, session_to_stop)
        return conversation, binding

    async def stop(
        self, conversation_id: UUID, visitor_token: str | None, origin: str | None
    ) -> tuple[Conversation, Binding]:
        """The visitor's Stop: end the run in flight; the conversation stays open, with the bot.

        The slot is freed here, as a take over frees it, and Django is asked to stop the run
        after commit. Waiting for the run's own `stop` result instead would make
        `apply_run_result` post a failure notice and hand off to a person,
        which is right for a run that fails, not for the visitor's own stop: so nothing is
        posted and nobody is asked for. The run's late callback finds the slot gone and only
        counts its tokens. A run still starting is stopped by its `submit` once Django answers.

        Checked like `end`: the visitor token, then the binding's gate. Idempotent: with no run
        in flight, on a closed conversation or outside bot mode the state is answered as it is.

        Returns:
            The conversation and its binding, read in the same transaction.
        """
        async with self._uow() as uow:
            conversation = await self._resolve(uow, conversation_id, visitor_token, for_update=True)
            binding = await uow.bindings.get(conversation.binding_id)
            gate(binding, origin, conversation.is_test)
            emitter = Emitter(uow, self._fanout)
            session_to_stop = None
            if (
                conversation.is_open
                and conversation.mode == Mode.BOT
                and conversation.run_state != RunState.IDLE
            ):
                _, session_to_stop = await free_run_slot(uow, conversation)
                await emitter.conversation(conversation, "run.finished", {"status": "stop"})
                await emitter.conversation_updated(conversation)
                await uow.conversations.update(conversation)
            await uow.commit()
            await emitter.flush()
        await stop_session(self._flows, session_to_stop)
        return conversation, binding

    # ---- inbound message -----------------------------------------------------------------------

    async def submit(
        self,
        conversation_id: UUID,
        visitor_token: str | None,
        content: str,
        origin: str | None,
        client_ip: str,
        *,
        action: dict | None = None,
        chat_extra_data: dict | None = None,
    ) -> SubmitResult:
        """Lifecycle steps 1-9. Nothing is stored before the conversation may take the message.

        An action reply may have no content. `chat_extra_data` replaces the stored value only
        once the message is stored; a refused request leaves it unchanged.

        Returns:
            The stored message id and one of processing / forwarded_to_operator /
            budget_exhausted / stopped (the visitor stopped the run before it started, or while
            it was starting: the message is stored, no run answers it).
            A start Django did not answer (timeout, connection error) is processing too: its
            callback or the reconciler settles it.

        Raises:
            RunInProgressError: A run is in flight; nothing is stored.
            ConversationClosedError: Closed before the message was stored, which then stores
                nothing; or closed while its run was starting, which keeps the message and
                stops the run.
            FlowUnavailableError: The reconciler released the run slot before the message was
                stored (the start was taken for lost); nothing is stored.
        """
        async with self._uow() as uow:
            conversation = await self._resolve(uow, conversation_id, visitor_token, for_update=True)
            binding = await uow.bindings.get(conversation.binding_id)
            gate(binding, origin, conversation.is_test)
            # Before the content checks and the rate limits: a closed conversation counts nothing.
            conversation.ensure_open()
            inbound = _Inbound(_message_content(binding, content, action), action, chat_extra_data)
            await self._rate_limit(conversation, binding, client_ip)
            if conversation.mode != Mode.BOT:
                return await self._forward_to_operator(uow, conversation, inbound)
            if not await uow.conversations.claim_run_slot(conversation.id):
                raise RunInProgressError()
            last_message_at = conversation.last_message_at
            await uow.commit()
        return await self._run_claimed_slot(conversation_id, binding, last_message_at, inbound)

    async def submit_from_bot(
        self,
        binding_id: UUID,
        chat_user_id: str,
        content: str,
        *,
        action: dict | None = None,
        chat_extra_data: dict | None = None,
    ) -> tuple[UUID, SubmitResult]:
        """A message from the desk's own bot, for its user `chat_user_id`.

        The caller has admitted the bot (`BotGate`). The user's open bot conversation on the
        desk takes the message; without one a signed bot conversation is opened for them. Unlike
        the widget, the message is stored as soon as it is taken, and a run in flight does not
        refuse it: it waits (`queued_since`), and once the run's result is applied one more run
        answers the newest message, with the others in its history (`start_queued_run`). Only
        the conversation's own rate limit applies: every user of the bot calls from its address.

        Returns:
            The conversation id, and the stored message id with one of processing / queued /
            forwarded_to_operator / budget_exhausted / stopped.

        Raises:
            InvalidBotKeyError: The desk was deleted since the bot was admitted.
            BindingInactiveError, BindingBrokenError: The desk was paused or broke since then.
            MessageTooLongError: Blank without an action, or longer than the desk allows.
            RateLimitedError: Over the desk's messages per minute for this conversation.
            FlowUnavailableError, BindingBrokenError: The run could not be started; the message
                stays stored.
        """
        async with self._uow() as uow:
            try:
                binding, conversation, content = await self._bot_conversation(
                    uow, binding_id, chat_user_id, content, action
                )
            except IntegrityError:
                # Two first messages of one user raced to open their conversation; join the
                # winner's. Its insert committed before this one failed, so the lookup finds it.
                await uow.rollback()
                binding, conversation, content = await self._bot_conversation(
                    uow, binding_id, chat_user_id, content, action
                )
            inbound = _Inbound(content, action, chat_extra_data)
            await self._rate_limit(conversation, binding, client_ip=None)
            if conversation.mode != Mode.BOT:
                return conversation.id, await self._forward_to_operator(uow, conversation, inbound)
            emitter = Emitter(uow, self._fanout)
            message = await self._store_user_message(uow, emitter, conversation, inbound)
            if conversation.run_state != RunState.IDLE:
                if conversation.queued_since is None:
                    conversation.queued_since = message.created_at
                await self._save(uow, emitter, conversation)
                return conversation.id, SubmitResult(message.id, SubmitState.QUEUED)
            await emitter.conversation_updated(conversation)
            # Saved before the claim: the save writes every column, the run state included.
            await uow.conversations.update(conversation)
            # Idle under this transaction's row lock, so the claim cannot miss.
            await uow.conversations.claim_run_slot(conversation.id)
            last_message_at = conversation.last_message_at
            await uow.commit()
            await emitter.flush()
        result = await self._run_claimed_slot(conversation.id, binding, last_message_at, None)
        # The run answers the newest message, which may have come in since; the bot gets its own.
        return conversation.id, SubmitResult(message.id, result.state)

    async def end_from_bot(self, binding_id: UUID, chat_user_id: str) -> UUID | None:
        """The bot's user starts over: close their open bot conversation (reason `ended`).

        In any mode, also one an operator holds; a run in flight is stopped, its late callback
        only counts tokens. Idempotent. The user's next message opens a new conversation.

        Returns:
            The closed conversation's id; None when the user had no open one.

        Raises:
            InvalidBotKeyError, BindingInactiveError, BindingBrokenError: As `submit_from_bot`.
        """
        async with self._uow() as uow:
            binding = await self._bot_desk(uow, binding_id)
            conversation = await uow.conversations.get_open_by_subject(
                binding.id, chat_user_id, channel=Channel.BOT, for_update=True
            )
            if conversation is None:
                return None
            emitter = Emitter(uow, self._fanout)
            _, session_to_stop = await close_conversation(
                uow, emitter, conversation, CloseReason.ENDED, utcnow()
            )
            await uow.conversations.update(conversation)
            await uow.commit()
            await emitter.flush()
        await stop_session(self._flows, session_to_stop)
        return conversation.id

    @staticmethod
    async def _bot_desk(uow: AbstractUnitOfWork, binding_id: UUID) -> Binding:
        """The desk, share-locked as `create` locks it, if it still takes the bot's messages."""
        binding = await uow.bindings.get(binding_id, for_share=True)
        if binding is None:
            raise InvalidBotKeyError()
        gate_desk(binding)
        return binding

    async def _bot_conversation(
        self,
        uow: AbstractUnitOfWork,
        binding_id: UUID,
        chat_user_id: str,
        content: str,
        action: dict | None,
    ) -> tuple[Binding, Conversation, str]:
        """The desk, the user's open bot conversation (locked; opened when they have none) and
        the content to store. The checks come before the conversation, so a refused message
        opens none.

        Raises:
            IntegrityError: Another message of the user opened the conversation first.
        """
        binding = await self._bot_desk(uow, binding_id)
        content = _message_content(binding, content, action)
        # Locked: a lock waiting on a close re-checks `closed_at IS NULL` once the close commits,
        # so a message racing an end opens a new conversation, not the closed one.
        conversation = await uow.conversations.get_open_by_subject(
            binding.id, chat_user_id, channel=Channel.BOT, for_update=True
        )
        if conversation is None:
            # Signed: the bot vouches for its user's id, so the flow gets it as `chat_user_id`.
            conversation = await self._add_conversation(
                uow, binding, chat_user_id, is_test=False, is_signed=True, channel=Channel.BOT
            )
        return binding, conversation, content

    async def start_queued_run(self, conversation_id: UUID) -> bool:
        """Start the run that answers a bot conversation's queued messages, if it still waits.

        Called after the callback that applied a run's result is answered (`apply_run_result`
        names the queue), and by the reconciler for a queue whose run never started (a lost
        callback, a crash, a start that failed). The run answers the newest user message; the queued
        ones before it are in its `chat_history`. A conversation that no longer waits (closed,
        handed to a person, no queue, a run in flight) is left alone. On a paused or broken desk
        the queue is dropped instead: the messages stay, and the user's next message runs with
        them in its history.

        Returns:
            Whether a run was started (`processing`). A start Django refused posts its notice;
            a queue the budget answered, or one handed off or stopped while the run started,
            started none. All are False.
        """
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id, for_update=True)
            if (
                conversation is None
                or conversation.queued_since is None
                or conversation.run_state != RunState.IDLE
            ):
                return False
            binding = await uow.bindings.get(conversation.binding_id)
            try:
                gate_desk(binding)
            except (BindingInactiveError, BindingBrokenError):
                conversation.queued_since = None
                await uow.conversations.update(conversation)
                await uow.commit()
                return False
            # `queued_since` is set only while the conversation is open and with the bot (a
            # close and a hand-off clear it), so the idle slot is the bot's to take.
            await uow.conversations.claim_run_slot(conversation.id)
            last_message_at = conversation.last_message_at
            await uow.commit()
        try:
            result = await self._run_claimed_slot(conversation_id, binding, last_message_at, None)
        except (BindingBrokenError, FlowUnavailableError, ConversationClosedError) as error:
            # Settled already: a refused start posted its notice and freed the slot.
            logger.warning(
                "Queued run of conversation {} did not start: {}", conversation_id, error.code
            )
            return False
        return result.state == SubmitState.PROCESSING

    async def _run_claimed_slot(
        self,
        conversation_id: UUID,
        binding: Binding,
        last_message_at: datetime | None,
        inbound: _Inbound | None,
    ) -> SubmitResult:
        """Start a run in the slot the caller claimed and committed, and confirm it.

        The one run start every path shares: the widget's message, the bot's, and a bot queue's
        follow-up. `inbound` is the message the run answers, stored here; None answers the
        newest user message already stored (the bot channel stores its messages when it takes
        them). Every message stored before the run counts as answered: the bot queue
        (`queued_since`) ends here.

        Args:
            last_message_at: The conversation's as the claim left it: a slot freed since then
                with no message posted was freed by a stop, not by the reconciler's release.

        Returns:
            As `submit`: the answered message's id and its state.

        Raises:
            ConversationClosedError: Closed since the claim, which then stores nothing; or
                closed while the run was starting, which keeps the message and stops the run.
            FlowUnavailableError: The reconciler released the slot since the claim (nothing is
                stored), or Django could not start the run.
            BindingBrokenError: The flow is gone.
        """
        # The slot is ours from here, unless something took it between the transactions: every
        # exit below releases it, and so do a take over, a stop, a close and the reconciler.
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id, for_update=True)
            # Closed meanwhile: the close freed the slot.
            conversation.ensure_open()
            # Taken over or stopped (either, waiting on the claim's row lock, always lands here
            # first) or released by the reconciler: the slot is no longer as the claim left it.
            # Starting the run anyway would leave its id on an idle row, and its result would be
            # applied to a conversation an operator holds.
            slot_kept = (
                conversation.run_state == RunState.STARTING and conversation.active_run_id is None
            )
            # The visitor's stop freed the slot and posted nothing; the reconciler's release
            # posts its notice, and names the run it may still hear from.
            stopped = (
                conversation.run_state == RunState.IDLE
                and conversation.late_reply_run_id is None
                and conversation.last_message_at == last_message_at
            )
            if not slot_kept and conversation.mode == Mode.BOT and not stopped:
                raise FlowUnavailableError()
            emitter = Emitter(uow, self._fanout)
            message = await self._message_to_answer(uow, emitter, conversation, inbound)
            if conversation.mode != Mode.BOT or not slot_kept:
                # Handed off meanwhile with the slot left alone: the late reply of a run
                # released as unconfirmed asked for a human. The message is for a person now.
                if slot_kept:
                    conversation.release_run()
                state = (
                    SubmitState.FORWARDED_TO_OPERATOR
                    if conversation.mode != Mode.BOT
                    else SubmitState.STOPPED
                )
                await self._save(uow, emitter, conversation)
                return SubmitResult(message.id, state)
            today = utc_today()
            conversation.roll_usage_day(today)
            # Answered from here on, by this run or by the budget's reply.
            conversation.queued_since = None
            reason = budgets.exhausted_reason(
                binding, conversation, await uow.usage.daily_tokens(binding.id, today)
            )
            if reason:
                conversation.release_run()
                handed_off = (
                    binding.on_budget_exhausted == OnBudgetExhausted.HANDOFF
                    and await hand_off(
                        emitter, conversation, binding, f"budget exhausted: {reason}"
                    )
                )
                if not handed_off:
                    await store_message(
                        uow, emitter, conversation, Role.ASSISTANT, binding.budget_exhausted_message
                    )
                await self._save(uow, emitter, conversation)
                return SubmitResult(message.id, SubmitState.BUDGET_EXHAUSTED)
            history = await uow.messages.history(
                conversation.id, binding.history_window, excluding=message.id
            )
            variables = run_variables(conversation, history, message)
            # The receipt is stored with the message, before Django is asked: a callback that beats
            # the start response, or follows a lost one, still finds its run and secret.
            run_id, secret = new_id(), new_callback_secret()
            await uow.receipts.add(
                CallbackReceipt(
                    run_id=run_id,
                    conversation_id=conversation.id,
                    message_id=message.id,
                    secret=secret,
                    created_at=utcnow(),
                )
            )
            conversation.active_run_id = run_id
            conversation.late_reply_run_id = None
            await self._save(uow, emitter, conversation)

        try:
            session_id = await self._flows.start_run(
                org_id=binding.org_id,
                graph_id=binding.graph_id,
                variables=variables,
                token_budget=budgets.run_token_budget(binding),
                callback_url=f"{self._config.callback_url.rstrip('/')}/{run_id}",
                callback_secret=secret,
            )
        except FlowNotFoundError as error:
            await self._fail_start(
                conversation_id, run_id, binding, broken="Django answered 404 for the flow."
            )
            raise BindingBrokenError() from error
        except FlowStartError as error:
            logger.error(
                "run-session failed for conversation {}: {}, HTTP {}",
                conversation_id,
                error_summary(error),
                error.status_code,
            )
            await self._fail_start(conversation_id, run_id, binding, broken=None)
            raise FlowUnavailableError() from error
        except UpstreamUnavailableError as error:
            # Django may have started the run before the answer was lost. The conversation stays
            # `starting`: the run's callback settles it, or the reconciler releases the slot.
            logger.warning(
                "run-session outcome unknown for conversation {} (run {}): {}",
                conversation_id,
                run_id,
                error,
            )
            return SubmitResult(message.id, SubmitState.PROCESSING)

        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id, for_update=True)
            receipt = await uow.receipts.get(run_id)
            await self._bind_session(uow, receipt, session_id)
            if receipt.received_at is not None:
                # The callback beat this response and has already applied the run.
                await uow.commit()
                return SubmitResult(message.id, SubmitState.PROCESSING)
            # An operator claimed, the visitor stopped or someone closed while the run was
            # starting, or the reconciler already released the slot as unconfirmed: then the
            # run is not ours to keep.
            aborted = conversation.active_run_id != run_id or conversation.mode != Mode.BOT
            # Only the reconciler's release names the run as the one whose reply may come late.
            released_unconfirmed = conversation.late_reply_run_id == run_id
            emitter = Emitter(uow, self._fanout)
            if aborted:
                if released_unconfirmed:
                    # The visitor gets a 503 for this run below; its reply must not appear later.
                    conversation.late_reply_run_id = None
                    await uow.conversations.update(conversation)
            # A "session paused" notice that beat this response already made the run running
            # and announced it.
            elif conversation.run_state == RunState.STARTING:
                conversation.run_state = RunState.RUNNING
                await emitter.conversation(conversation, "run.started", {})
                await emitter.conversation_updated(conversation)
                await uow.conversations.update(conversation)
            await uow.commit()
            await emitter.flush()
        if aborted:
            # The receipt stays live, so the stopped run's callback still counts its tokens.
            await stop_session(self._flows, session_id)
            conversation.ensure_open()
            if conversation.mode != Mode.BOT:
                return SubmitResult(message.id, SubmitState.FORWARDED_TO_OPERATOR)
            if released_unconfirmed:
                raise FlowUnavailableError()
            # Freed while starting with the bot still in charge: the visitor's stop (or a take
            # over already handed back). The message stays; no reply will come for it.
            return SubmitResult(message.id, SubmitState.STOPPED)
        return SubmitResult(message.id, SubmitState.PROCESSING)

    async def _message_to_answer(
        self,
        uow: AbstractUnitOfWork,
        emitter: Emitter,
        conversation: Conversation,
        inbound: _Inbound | None,
    ) -> Message:
        """Store `inbound`, or, without one, the newest user message already stored."""
        if inbound is None:
            return await uow.messages.latest_user_message(conversation.id)
        return await self._store_user_message(uow, emitter, conversation, inbound)

    async def _forward_to_operator(
        self, uow: AbstractUnitOfWork, conversation: Conversation, inbound: _Inbound
    ) -> SubmitResult:
        """Store the end user's message for the person who has the conversation, and commit."""
        emitter = Emitter(uow, self._fanout)
        message = await self._store_user_message(uow, emitter, conversation, inbound)
        await self._save(uow, emitter, conversation)
        return SubmitResult(message.id, SubmitState.FORWARDED_TO_OPERATOR)

    @staticmethod
    async def _save(uow: AbstractUnitOfWork, emitter: Emitter, conversation: Conversation) -> None:
        """Save the conversation, tell the inbox, commit and wake the streams."""
        await emitter.conversation_updated(conversation)
        await uow.conversations.update(conversation)
        await uow.commit()
        await emitter.flush()

    @staticmethod
    async def _store_user_message(
        uow: AbstractUnitOfWork, emitter: Emitter, conversation: Conversation, inbound: _Inbound
    ) -> Message:
        # Replace, never merge: None keeps the stored value. The caller saves the conversation.
        if inbound.chat_extra_data is not None:
            conversation.chat_extra_data = _stored_extra_data(inbound.chat_extra_data)
        return await store_message(
            uow, emitter, conversation, Role.USER, inbound.content, action=inbound.action
        )

    async def _rate_limit(
        self, conversation: Conversation, binding: Binding, client_ip: str | None
    ) -> None:
        """The conversation's messages per minute, and with `client_ip` the per-address limit too."""
        now = time.time()
        buckets = [(f"chat:rl:conv:{conversation.id}", Rate(binding.messages_per_minute, 60))]
        if client_ip is not None:
            buckets.append(
                (f"chat:rl:ip:{client_network(client_ip)}", self._config.ip_message_rate)
            )
        for prefix, (limit, window) in buckets:
            # Fixed windows: the bucket index in the key starts a fresh count each window.
            retry_after = await self._limiter.hit(f"{prefix}:{int(now // window)}", limit, window)
            if retry_after:
                raise RateLimitedError(retry_after)

    @staticmethod
    async def _bind_session(
        uow: AbstractUnitOfWork, receipt: CallbackReceipt, session_id: int
    ) -> None:
        if not await uow.receipts.bind_session(receipt.run_id, session_id):
            logger.warning(
                "Run {} is bound to session {}, not {}; rejected",
                receipt.run_id,
                receipt.session_id,
                session_id,
            )
            raise SessionMismatchError()
        await uow.messages.set_session(receipt.message_id, session_id)

    async def _fail_start(
        self,
        conversation_id: UUID,
        run_id: UUID,
        binding: Binding,
        *,
        broken: str | None,
    ) -> None:
        """Settle a run Django refused: post the try-again notice and free the slot, or, on a
        conversation closed meanwhile, which a close already settled, only retire the receipt.
        Nothing hands off here, so the notice promises no person.

        Raises:
            ConversationClosedError: Closed while the run was starting; the binding's broken
                reason is still recorded, since it describes the flow.
        """
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id, for_update=True)
            # Django refused the run, so no callback will come; this also clears its secret.
            await uow.receipts.mark_received(run_id)
            if not conversation.is_open:
                if broken:
                    await uow.bindings.set_broken_reason(binding.id, broken)
                await uow.commit()
                raise ConversationClosedError(conversation.close_reason.value)
            emitter = Emitter(uow, self._fanout)
            await store_message(uow, emitter, conversation, Role.SYSTEM, TRY_AGAIN_NOTICE)
            conversation.release_run()
            await emitter.conversation(conversation, "run.finished", {"status": "error"})
            await emitter.conversation_updated(conversation)
            await uow.conversations.update(conversation)
            if broken:
                await uow.bindings.set_broken_reason(binding.id, broken)
            await uow.commit()
            await emitter.flush()

    # ---- run result ----------------------------------------------------------------------------

    async def receipt(self, run_id: UUID) -> CallbackReceipt | None:
        """The run started here under this id; its secret is "" once applied or refused."""
        async with self._uow() as uow:
            return await uow.receipts.get(run_id)

    async def release_unconfirmed_start(self, conversation_id: UUID, run_id: UUID | None) -> bool:
        """Free a slot whose run Django never confirmed. False when the conversation moved on meanwhile.

        A "session paused" notice confirms the run too: it makes the slot `running`, so it is
        never released here.

        The receipt stays: if Django did start the run, its late callback still counts the tokens,
        and the conversation names the run as the one whose reply may still arrive late. Such a
        run is no longer watched by the reconciler, so CHAT_RUN_TIMEOUT does not stop it; crew's
        token budget and the manager's session TTL bound it.
        `run_id` is None when the service stopped between claiming the slot and storing the receipt.
        """
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id, for_update=True)
            if conversation.run_state != RunState.STARTING or conversation.active_run_id != run_id:
                return False
            emitter = Emitter(uow, self._fanout)
            await store_message(uow, emitter, conversation, Role.SYSTEM, TRY_AGAIN_NOTICE)
            conversation.release_run()
            conversation.late_reply_run_id = run_id
            await emitter.conversation(conversation, "run.finished", {"status": "error"})
            await emitter.conversation_updated(conversation)
            await uow.conversations.update(conversation)
            await uow.commit()
            await emitter.flush()
        return True

    async def apply_run_result(
        self,
        run_id: UUID,
        session_id: int,
        status: str,
        end_node_result: object,
        token_usage: dict | None,
        *,
        final_usage: bool = True,
    ) -> ApplyResult:
        """Lifecycle step 10, from the callback or the reconcile loop. Idempotent per run.

        The run's tokens always count against the budgets. Its result is applied when the run
        still holds the slot, or when it ended with `end` and is the conversation's
        `late_reply_run_id` (released as an unconfirmed start, and the conversation has not
        moved on since): the reply then arrives late. Any other result is dropped, and so is
        every result on a closed conversation (closing frees the slot).

        A result without a reply posts a system notice: the hand-off notice when it hands the
        conversation off, otherwise the try-again notice, except on a late reply, whose
        release already posted that one.

        An applied result can leave a bot conversation with messages queued during the run
        (a hand-off clears the queue). Their run is not started here: it would keep Django's
        callback waiting on Django's own run-session call. The result names the conversation,
        and the caller starts its run with `start_queued_run` once the result is committed;
        the reconcile loop starts any queue a caller failed to.

        Args:
            final_usage: False when `token_usage` is a snapshot (the reconcile loop): the receipt
                then keeps its secret, so Django's own callback can still add what the run used
                after the snapshot.

        Raises:
            SessionMismatchError: The run is already bound to another session id.
        """
        async with self._uow() as uow:
            receipt = await uow.receipts.get(run_id)
            if receipt is None:
                logger.info(
                    "Run {} (session {}) finished with {} but was never started here; ignored",
                    run_id,
                    session_id,
                    status,
                )
                return ApplyResult(ApplyOutcome.IGNORED)
            # The conversation lock comes first, as on every path that writes a receipt.
            conversation = await uow.conversations.get(receipt.conversation_id, for_update=True)
            await self._bind_session(uow, receipt, session_id)
            tokens = _total_tokens(session_id, token_usage)
            # A run started before midnight counts on the day it is applied, as in the binding's daily usage.
            today = utc_today()
            emitter = Emitter(uow, self._fanout)
            if not await uow.receipts.mark_received(run_id, tokens, keep_secret=not final_usage):
                extra = (
                    await uow.receipts.raise_tokens_counted(run_id, tokens) if final_usage else 0
                )
                if extra:
                    # A reconcile pass counted a snapshot; this is Django's final usage.
                    conversation.count_tokens(extra, today)
                    await uow.usage.add_daily(conversation.binding_id, today, extra)
                    await emitter.conversation_updated(conversation)
                    await uow.conversations.update(conversation)
                await uow.commit()
                await emitter.flush()
                return ApplyResult(ApplyOutcome.DUPLICATE)
            binding = await uow.bindings.get(conversation.binding_id)
            conversation.count_tokens(tokens, today)
            await uow.usage.add_daily(binding.id, today, tokens)
            holds_slot = conversation.active_run_id == run_id
            arrives_late = (
                not holds_slot
                and status == "end"
                and conversation.is_open
                and conversation.mode == Mode.BOT
                and conversation.late_reply_run_id == run_id
            )
            if arrives_late:
                conversation.late_reply_run_id = None
            if not holds_slot and not arrives_late:
                logger.warning(
                    "Run {} (session {}) finished with {} after conversation {} moved on; "
                    "{} tokens counted, result dropped",
                    run_id,
                    session_id,
                    status,
                    conversation.id,
                    tokens,
                )
                await emitter.conversation_updated(conversation)
                await uow.conversations.update(conversation)
                await uow.commit()
                await emitter.flush()
                return ApplyResult(ApplyOutcome.IGNORED)
            parsed = parse_end_node_result(end_node_result) if status == "end" else None
            if parsed is None:
                handoff_reason = f"run {status}"
            else:
                handoff_reason = "the flow asked for a human" if parsed.request_human else None
                if binding.broken_reason:
                    await uow.bindings.set_broken_reason(binding.id, None)
            # Decided once, up front: the notice below follows it and is stored ahead of
            # `run.finished` and `mode.changed`, as a reply is.
            hands_off = handoff_reason is not None and can_hand_off(conversation, binding)
            notice = None
            if parsed is not None and parsed.reply is not None:
                await store_message(
                    uow,
                    emitter,
                    conversation,
                    Role.ASSISTANT,
                    parsed.reply,
                    actions=parsed.actions,
                    session_id=session_id,
                )
            elif hands_off:
                notice = HANDED_OFF_NOTICE
            elif not arrives_late:
                # A late reply's run was released as an unconfirmed start, which already
                # posted TRY_AGAIN_NOTICE; a second one would only repeat it.
                notice = TRY_AGAIN_NOTICE
            if notice is not None:
                await store_message(
                    uow, emitter, conversation, Role.SYSTEM, notice, session_id=session_id
                )
            conversation.count_turn(today)
            if holds_slot:
                conversation.release_run()
                await emitter.conversation(conversation, "run.finished", {"status": status})
            if hands_off:
                handed_off = await hand_off(emitter, conversation, binding, handoff_reason)
                # Releasing the slot and counting the turn leave what `can_hand_off` checks as it was.
                if not handed_off:
                    # Raising here would roll back a result the reconcile loop then retries forever.
                    logger.error(
                        f"Conversation {conversation.id}: hand-off refused after can_hand_off allowed it"
                    )
            await emitter.conversation_updated(conversation)
            await uow.conversations.update(conversation)
            await uow.commit()
            await emitter.flush()
        # A hand-off has cleared the queue: those messages are a person's to answer.
        queued = conversation.id if conversation.queued_since is not None else None
        return ApplyResult(ApplyOutcome.APPLIED, queued_conversation_id=queued)

    async def apply_run_notice(
        self,
        run_id: UUID,
        session_id: int,
        *,
        sequence: int,
        paused_at: datetime,
        expires_at: datetime | None,
    ) -> ApplyOutcome:
        """Show that a run waits for a person in EpicStaff, from Django's "session paused" notice.

        Applied only while the run holds the slot and `sequence` is above the last one applied
        to it; anything else (a stale or repeated notice, or one for a run that already finished
        or was stopped) is ignored. The receipt is never marked received: the run's final
        callback still comes and ends the pause with the run. A run still `starting` is proven
        started, so it becomes `running` and the visitor's stream gets `run.started` before
        `run.paused`; the start response then announces nothing.

        Args:
            paused_at: Django's clock, like `expires_at`.
            expires_at: When the wait times out in EpicStaff; None when it never does.

        Raises:
            SessionMismatchError: The run is already bound to another session id.
        """
        async with self._uow() as uow:
            receipt = await uow.receipts.get(run_id)
            if receipt is None:
                return ApplyOutcome.IGNORED
            # The conversation lock comes first, as on every path that writes a receipt.
            conversation = await uow.conversations.get(receipt.conversation_id, for_update=True)
            await self._bind_session(uow, receipt, session_id)
            if not conversation.is_new_notice(run_id, sequence):
                logger.info(
                    "Paused notice {} of run {} (session {}) is stale; ignored",
                    sequence,
                    run_id,
                    session_id,
                )
                await uow.commit()
                return ApplyOutcome.IGNORED
            emitter = Emitter(uow, self._fanout)
            if conversation.run_state == RunState.STARTING:
                await emitter.conversation(conversation, "run.started", {})
            conversation.pause_run(sequence, paused_at, expires_at)
            await emitter.conversation(
                conversation,
                "run.paused",
                {
                    "paused_at": paused_at.isoformat(),
                    "expires_at": expires_at.isoformat() if expires_at else None,
                },
            )
            await emitter.conversation_updated(conversation)
            await uow.conversations.update(conversation)
            await uow.commit()
            await emitter.flush()
        return ApplyOutcome.APPLIED

    async def resume_paused_run(
        self, conversation_id: UUID, run_id: UUID, notice_sequence: int | None, now: datetime
    ) -> bool:
        """End the pause of a run Django reports running again; the run timeout restarts at `now`.

        Django sends no notice when a person decides or the wait times out, so the reconcile
        loop calls this when it sees the run going on. Emits `run.resumed` to the visitor.

        Args:
            notice_sequence: The pause the caller saw before asking Django. A newer notice that
                arrived meanwhile is a later pause, which this poll says nothing about.

        Returns:
            False when the run no longer holds the slot, is not paused, or paused again.
        """
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id, for_update=True)
            if (
                conversation.active_run_id != run_id
                or conversation.run_paused_at is None
                or conversation.run_notice_sequence != notice_sequence
            ):
                return False
            emitter = Emitter(uow, self._fanout)
            conversation.resume_run(now)
            await emitter.conversation(conversation, "run.resumed", {})
            await emitter.conversation_updated(conversation)
            await uow.conversations.update(conversation)
            await uow.commit()
            await emitter.flush()
        return True

    async def restart_run_timeout(self, conversation_id: UUID, run_id: UUID, now: datetime) -> bool:
        """Count the run timeout from `now` for a run Django reports waiting for a person.

        The reconcile loop calls this on each such poll, so a run whose pause notice was lost
        is not stopped right after a person answers. Records no pause: no deadline is known.

        Returns:
            False when the run no longer holds the slot.
        """
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id, for_update=True)
            if conversation.active_run_id != run_id:
                return False
            conversation.restart_run_timeout(now)
            await uow.conversations.update(conversation)
            await uow.commit()
        return True
