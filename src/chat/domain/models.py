from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from uuid import UUID

from domain.enums import (
    BindingStyle,
    BotSourceMode,
    Channel,
    CloseReason,
    ConversationStatus,
    DeliveryType,
    IdentityMode,
    Mode,
    OnBudgetExhausted,
    OnResponseTimeout,
    Role,
    RunState,
    Stream,
)
from domain.errors import ContractFailedError, ConversationClosedError

# The last messages that leave the visitor unanswered: their own, or a system notice, which only
# ever reports a run that failed.
UNANSWERED_ROLES = frozenset({Role.USER, Role.SYSTEM})


@dataclass
class Binding:
    """A flow exposed as a chat. Limits live here so each audience has its own numbers."""

    id: UUID
    org_id: int
    graph_id: int
    name: str
    # Shown to visitors in the widget: assistant messages under the bot's, operator replies under the operator's.
    bot_display_name: str
    operator_display_name: str
    public_key: str
    allowed_origins: list[str]
    identity_mode: IdentityMode
    identity_secret: str | None
    is_active: bool
    history_window: int
    max_message_length: int
    max_turns: int
    token_budget_per_conversation: int
    daily_token_budget: int
    messages_per_minute: int
    on_budget_exhausted: OnBudgetExhausted
    budget_exhausted_message: str
    handoff_enabled: bool
    broken_reason: str | None
    contract_errors: list[str]
    created_at: datetime
    updated_at: datetime
    style: BindingStyle
    # The inactivity rules: how long a visitor may wait for a person, and what happens then.
    response_time_seconds: int
    on_response_timeout: OnResponseTimeout
    # Posted as the bot's message when a visitor is handed back; empty posts nothing.
    handback_message: str
    # How long a Support conversation may stay silent before it closes; Ongoing ignores it.
    close_after_seconds: int
    # The bot API. The key the customer's bot presents, encrypted (AbstractCipher); None: the
    # desk has no bot API. Never the key itself.
    bot_key_encrypted: str | None
    # Where the desk's bot conversations are pushed; empty pushes nothing.
    delivery_url: str
    bot_source_mode: BotSourceMode
    # The networks the bot may call from, normalized (see `allowed_senders`); empty unless `list`.
    bot_allowed_source_cidrs: list[str]
    # The latest push outcome of any of the desk's conversations: since when pushes fail or are
    # lost (None while the latest one went through) and why, in a fixed word (`expired` for one
    # dropped unsent) or `HTTP <status>`.
    delivery_failing_since: datetime | None
    delivery_last_error: str
    # The built-in Telegram connector, exclusive with the bot API (a desk has a bot key or a
    # Telegram bot, never both). The bot's token, encrypted (AbstractCipher); the SHA-256 hex of
    # the secret Telegram presents on every update, never the secret; the bot's id and username,
    # from Telegram's getMe. Token, hash, id and `telegram_connected_at` are all set or all None.
    telegram_token_encrypted: str | None
    telegram_secret_hash: str | None
    telegram_bot_id: int | None
    telegram_bot_username: str
    telegram_connected_at: datetime | None
    # The secret a reconnect of the same bot is registering with Telegram, stored before
    # Telegram is asked: its SHA-256 hex, which `TelegramGate` compares on every update (one
    # presenting it is admitted and makes it the desk's secret), and the secret itself,
    # encrypted (AbstractCipher), which a retried reconnect sends again rather than a new one.
    # A reconnect whose answer from Telegram was lost then leaves no desk refusing its own bot,
    # however many retries fail after it. Both set or both None, only on a connected desk; None
    # once the connect is stored, which is what every desk but one in the middle of a reconnect
    # has, hence the defaults.
    telegram_pending_secret_hash: str | None = None
    telegram_pending_secret_encrypted: str | None = None

    @property
    def bot_api_enabled(self) -> bool:
        return self.bot_key_encrypted is not None

    @property
    def telegram_connected(self) -> bool:
        return self.telegram_token_encrypted is not None

    @property
    def pushes_enabled(self) -> bool:
        """Whether the desk's bot conversations get pushes: to its Telegram bot, or signed with
        its bot key to its delivery URL."""
        return self.telegram_connected or (self.bot_api_enabled and bool(self.delivery_url))

    def pushes_type(self, delivery_type: DeliveryType) -> bool:
        """Whether the desk is pushed events of `delivery_type`.

        A Telegram chat shows messages only: a hand-off or a close has nothing to show its user.
        A desk's own bot gets every type.
        """
        if self.telegram_connected:
            return delivery_type == DeliveryType.MESSAGE_CREATED
        return self.pushes_enabled

    def still_pushes(self, delivery_type: DeliveryType, sent_through: "Binding") -> bool:
        """Whether the desk still pushes `delivery_type` the way `sent_through`, an earlier read
        of it, did: through the same transport, for Telegram through the same connection, and
        for the bot API to the same delivery URL with the same bot key.

        A push answered after its desk was disconnected, its bot key removed or created anew,
        its delivery URL changed or its Telegram bot connected anew says nothing about the desk
        as it is now. A bot key is compared by its encryption, which every new key changes.
        """
        if not self.pushes_type(delivery_type):
            return False
        if self.telegram_connected or sent_through.telegram_connected:
            return self.telegram_connected_at == sent_through.telegram_connected_at
        return (
            self.delivery_url == sent_through.delivery_url
            and self.bot_key_encrypted == sent_through.bot_key_encrypted
        )

    def connect_telegram(
        self,
        *,
        token_encrypted: str,
        secret_hash: str,
        bot_id: int,
        bot_username: str,
        now: datetime,
    ) -> None:
        """Take the Telegram bot as the desk's connection, replacing any it had.

        The caller checked the bot with Telegram and registered the desk's webhook under the
        secret whose hash this stores; a pending secret is dropped. The push status of
        the connection replaced goes with it (`clear_delivery_status`); the caller lifts the
        desk's hold.
        """
        self.telegram_token_encrypted = token_encrypted
        self.telegram_secret_hash = secret_hash
        self.telegram_bot_id = bot_id
        self.telegram_bot_username = bot_username
        self.telegram_connected_at = now
        self.telegram_pending_secret_hash = None
        self.telegram_pending_secret_encrypted = None
        self.clear_delivery_status()

    def disconnect_telegram(self) -> None:
        """Erase the Telegram bot: its token, the webhook secrets and who it was.

        The push status goes with it (`clear_delivery_status`). The caller drops the desk's
        pending pushes.
        """
        self.telegram_token_encrypted = None
        self.telegram_secret_hash = None
        self.telegram_bot_id = None
        self.telegram_bot_username = ""
        self.telegram_connected_at = None
        self.telegram_pending_secret_hash = None
        self.telegram_pending_secret_encrypted = None
        self.clear_delivery_status()

    def clear_delivery_status(self) -> None:
        """Forget the latest push failure, once the setup it was about is gone.

        For a desk that stops pushing where it did (its bot key, delivery URL or Telegram bot
        removed, or another Telegram bot connected): the owner would read an old failure as the
        new setup's. The caller also lifts the desk's hold (`deliveries.delete_for_binding` or
        `deliveries.clear_desk_backoff`).
        """
        self.delivery_failing_since = None
        self.delivery_last_error = ""

    def response_due_at(self, conversation: "Conversation") -> datetime | None:
        """When the visitor's wait for a person runs past the response time.

        None when nobody waits, or the conversation is closed or a test. A visitor is overdue
        once the clock is past this, strictly: the inbox's overdue mark uses the same rule.
        """
        if not conversation.is_open or conversation.is_test:
            return None
        if conversation.visitor_waiting_since is None:
            return None
        return conversation.visitor_waiting_since + timedelta(seconds=self.response_time_seconds)

    def idle_close_at(self, conversation: "Conversation") -> datetime | None:
        """When the conversation closes for inactivity, counted from its last message.

        None on an Ongoing desk, and for a conversation that is closed, a test, silent, or
        waiting for the bot's reply (a run in flight is not inactivity). It closes once the
        clock is past this, strictly.
        """
        if self.style != BindingStyle.SUPPORT or not conversation.is_open or conversation.is_test:
            return None
        if conversation.last_message_at is None or conversation.run_state != RunState.IDLE:
            return None
        return conversation.last_message_at + timedelta(seconds=self.close_after_seconds)

    def operator_visible_name(self, alias: str | None) -> str:
        """The name visitors see on an operator's reply here: their alias on this desk, else the
        desk's operator name. Never the operator's real name."""
        return alias or self.operator_display_name

    def record_contract(self, errors: list[str]) -> None:
        """Store the result of a fresh contract check of a flow the caller could read; failing
        errors pause the binding.

        A flow that was read exists, so the broken reason is cleared. A clean result never
        activates: only `resume` does. The database refuses an active row with contract errors;
        a broken reason on a live row is allowed, because the runtime sets it when Django loses
        the flow. A check that could not read the flow stores nothing: Django answers 404 alike
        for a deleted flow and one the caller's role hides.
        """
        self.contract_errors = errors
        self.broken_reason = None
        if errors:
            self.is_active = False

    def resume(self) -> None:
        """Activate, on the contract errors last recorded.

        Raises:
            ContractFailedError: The flow cannot serve chat; the binding stays paused.
        """
        if self.contract_errors:
            raise ContractFailedError(self.contract_errors, None)
        self.is_active = True


@dataclass
class Conversation:
    """One end user's thread on a binding."""

    id: UUID
    binding_id: UUID
    org_id: int
    subject: str
    # 1, 2, ... per binding in creation order, test conversations included; operators call the
    # visitor by it. Never shown to the visitor: it would reveal how many chats the binding had.
    visitor_number: int
    is_test: bool
    mode: Mode
    assigned_operator_id: int | None
    run_state: RunState
    # The run holding the slot; its session id (once Django confirmed it) is on the receipt.
    active_run_id: UUID | None
    active_since: datetime | None
    # Lifetime totals.
    tokens_used: int
    turns: int
    # The per-conversation limits count these; they restart on the first touch of a new UTC day.
    usage_day: date
    tokens_today: int
    turns_today: int
    last_message_at: datetime | None
    last_message_preview: str
    handoff_reason: str
    created_at: datetime
    # The subject is unique among the open conversations of one desk and channel.
    channel: Channel
    # Bot channel only: since when user messages wait for the run in flight to finish; the run
    # after it answers them all. None when nothing waits.
    queued_since: datetime | None = None
    # Set only when an unconfirmed start was released: that run may still post its reply late.
    late_reply_run_id: UUID | None = None
    # When it last left bot mode; None exactly while in bot mode. The human inbox queues by it.
    handoff_at: datetime | None = None
    # When the current holder took it; None exactly while nobody holds it. Owned by `claim` and
    # `return_to_bot`, so a close keeps it with the holder.
    claimed_at: datetime | None = None
    # Untrusted widget context sent to every run; set on create, replaced by each stored message
    # carrying one. {} is stored as None, so the run sends null.
    chat_extra_data: dict | None = None
    # True only when a verified identity token created it, so `subject` is the customer's `sub`.
    is_signed: bool = False
    # Since when the visitor has waited for a person; owned by `change_mode` and `record_message`.
    visitor_waiting_since: datetime | None = None
    last_message_role: Role | None = None
    # The operator who wrote the last message; None unless it is an operator reply.
    last_message_author_user_id: int | None = None
    # Owned by `close`; the inbox filters on `closed_at`, which is set exactly while closed.
    status: ConversationStatus = ConversationStatus.OPEN
    close_reason: CloseReason | None = None
    closed_at: datetime | None = None
    # The operator who resolved it; None for any other reason.
    closed_by_user_id: int | None = None
    # Set while the running run waits for a person in EpicStaff (a Human approval node), from
    # Django's "session paused" notice; `run_pause_expires_at` is None when the wait has no timeout.
    # Only a `running` row is paused (not a CHECK yet: see migration 0005).
    run_paused_at: datetime | None = None
    run_pause_expires_at: datetime | None = None
    # The highest notice sequence applied to the run holding the slot; None before any.
    run_notice_sequence: int | None = None

    @property
    def state(self) -> str:
        return "idle" if self.run_state == RunState.IDLE else "processing"

    @property
    def is_open(self) -> bool:
        return self.status == ConversationStatus.OPEN

    @property
    def chat_user_id(self) -> str | None:
        """The verified customer id the flow gets; None on anonymous and test conversations."""
        return self.subject if self.is_signed else None

    @property
    def operator_ids(self) -> set[int]:
        """The operators the inbox row names: the holder, the last message's author and who resolved it."""
        return {
            self.assigned_operator_id,
            self.last_message_author_user_id,
            self.closed_by_user_id,
        } - {None}

    def ensure_open(self) -> None:
        """Refuse to change a closed conversation; only its usage counters still move.

        Raises:
            ConversationClosedError: It is closed.
        """
        if not self.is_open:
            raise ConversationClosedError(self.close_reason.value)

    def close(self, reason: CloseReason, now: datetime, by_user_id: int | None = None) -> bool:
        """Close for good; False when it already was, whoever closed it.

        Nobody waits on a closed conversation and no run holds it: the wait ends, the bot queue
        is dropped and the run slot is freed, so a late reply is dropped and only counts its
        tokens. The mode, the hand-off and the holder stay as they were, a snapshot of who had
        it. The database refuses a closed row that still waits, queues or runs.

        Args:
            by_user_id: The operator who resolved it: set exactly when `reason` is `resolved`.
        """
        if not self.is_open:
            return False
        if (reason == CloseReason.RESOLVED) != (by_user_id is not None):
            raise ValueError(
                "Only a resolved conversation names who closed it, and it always does."
            )
        self.status, self.close_reason, self.closed_at = ConversationStatus.CLOSED, reason, now
        self.closed_by_user_id = by_user_id
        self.visitor_waiting_since = None
        self.queued_since = None
        self.release_run()
        self.late_reply_run_id = None
        return True

    def release_run(self) -> None:
        """Free the run slot: no run holds it, so none is paused and no notice is counted."""
        self.run_state, self.active_run_id, self.active_since = RunState.IDLE, None, None
        self.run_paused_at = self.run_pause_expires_at = None
        self.run_notice_sequence = None

    def is_new_notice(self, run_id: UUID, sequence: int) -> bool:
        """Whether a notice of `run_id` is for the run holding the slot and newer than any applied."""
        return self.active_run_id == run_id and (
            self.run_notice_sequence is None or sequence > self.run_notice_sequence
        )

    def pause_run(self, sequence: int, paused_at: datetime, expires_at: datetime | None) -> None:
        """Record that the run holding the slot waits for a person; a run still starting is running now.

        The notice proves Django started the run, so a `starting` slot moves to `running`.
        """
        self.run_state = RunState.RUNNING
        self.run_paused_at, self.run_pause_expires_at = paused_at, expires_at
        self.run_notice_sequence = sequence

    def restart_run_timeout(self, now: datetime) -> None:
        """Count the run timeout from `now`: the run was just seen waiting for a person, which does not count."""
        self.active_since = now

    def resume_run(self, now: datetime) -> None:
        """End the run's wait for a person; the run timeout counts again from `now`."""
        self.run_paused_at = self.run_pause_expires_at = None
        self.restart_run_timeout(now)

    def claim(self, operator_id: int, now: datetime) -> None:
        """Make `operator_id` the holder in human mode, taking it from any other operator.

        `claimed_at` marks when this holder joined: a take over by another operator restarts
        it at `now`, while the holder claiming again keeps it, since they never left.

        Raises:
            ConversationClosedError: It is closed.
        """
        self.change_mode(Mode.HUMAN, now)
        if self.assigned_operator_id != operator_id:
            self.assigned_operator_id = operator_id
            self.claimed_at = now
        # A reply of a run released before the take over belongs to the old exchange.
        self.late_reply_run_id = None

    def return_to_bot(self, now: datetime) -> None:
        """Hand the conversation back to the bot: nobody holds it and no hand-off is pending.

        Raises:
            ConversationClosedError: It is closed.
        """
        self.change_mode(Mode.BOT, now)
        self.assigned_operator_id = None
        self.claimed_at = None
        self.handoff_reason = ""
        # A reply of a run released before the hand-off belongs to the old exchange.
        self.late_reply_run_id = None

    def change_mode(self, mode: Mode, now: datetime) -> None:
        """Switch to `mode`, keeping `handoff_at` and `visitor_waiting_since` in step.

        Every mode change goes through here. Leaving bot mode stamps `handoff_at` with `now`,
        returning to it clears the stamp, and a move between `awaiting_human` and `human`
        keeps it, so a claimed conversation holds its place in the human queue.

        The visitor's wait follows the same moves: entering `awaiting_human` (a hand-off)
        starts it unless one is running, returning to the bot ends it, and a take over keeps it,
        because taking over is not answering. A take over straight from the bot starts the wait
        at the last message when nobody answered the visitor: the visitor wrote last (the bot's
        run was still going), or a system notice did (every system message reports a run that
        failed). After a bot or operator answer it starts none. The database refuses a row where
        any of these disagree with the mode.

        Leaving bot mode also ends the bot queue (`queued_since`): the queued messages stay in
        the thread for the person, and no run starts for them.

        Raises:
            ConversationClosedError: It is closed.
        """
        self.ensure_open()
        if mode == Mode.BOT:
            self.handoff_at = None
            self.visitor_waiting_since = None
        elif self.mode == Mode.BOT:
            self.handoff_at = now
            # Messages queued for the bot are a person's to answer now; no run starts for them.
            self.queued_since = None
            if mode == Mode.HUMAN and self.last_message_role in UNANSWERED_ROLES:
                self.visitor_waiting_since = self.last_message_at
        if mode == Mode.AWAITING_HUMAN and self.visitor_waiting_since is None:
            self.visitor_waiting_since = now
        self.mode = mode

    def record_message(self, message: "Message") -> None:
        """Take a newly stored message as the conversation's last one; the caller saves the conversation.

        An operator reply ends the visitor's wait. A visitor message while a person has the
        conversation (any mode but bot) starts one if none is running, so the earliest
        unanswered message counts. Bot and system messages leave the wait as it is.

        Raises:
            ConversationClosedError: It is closed; the caller's transaction must not commit
                the message it stored.
        """
        self.ensure_open()
        self.last_message_at = message.created_at
        self.last_message_role = message.role
        self.last_message_author_user_id = message.author_user_id
        if message.role == Role.OPERATOR:
            self.visitor_waiting_since = None
        elif (
            message.role == Role.USER
            and self.mode != Mode.BOT
            and self.visitor_waiting_since is None
        ):
            self.visitor_waiting_since = message.created_at

    def usage_on(self, today: date) -> tuple[int, int]:
        """(tokens, turns) counted on `today`, without a write: zero while the stored counters are an earlier day's."""
        if self.usage_day < today:
            return 0, 0
        return self.tokens_today, self.turns_today

    def roll_usage_day(self, today: date) -> None:
        """Start today's counters if `usage_day` is an earlier day; the lifetime totals keep going."""
        if self.usage_day < today:
            self.usage_day, self.tokens_today, self.turns_today = today, 0, 0

    def count_tokens(self, tokens: int, today: date) -> None:
        self.roll_usage_day(today)
        self.tokens_used += tokens
        self.tokens_today += tokens

    def count_turn(self, today: date) -> None:
        self.roll_usage_day(today)
        self.turns += 1
        self.turns_today += 1


@dataclass(frozen=True)
class InboxBadge:
    """A conversation a Waiting or In progress count includes: its desk and its holder."""

    id: UUID
    binding_id: UUID
    assigned_operator_id: int | None


@dataclass
class VisitorToken:
    """One device's credential for a conversation; signed bindings keep one per device."""

    token_hash: str
    conversation_id: UUID
    created_at: datetime
    # Sliding idle expiry: refreshed on use (at most hourly), rejected once older than the idle TTL.
    last_used_at: datetime


@dataclass
class Message:
    id: UUID
    conversation_id: UUID
    role: Role
    content: str
    actions: list | None
    session_id: int | None
    created_at: datetime
    # The operator who wrote it; None for visitor, bot and system messages.
    author_user_id: int | None
    # The visitor's answer to an offered action; only user messages carry one. Untrusted: the
    # service doesn't check it against the offered actions, so the flow must validate it.
    action: dict | None = None
    # Operator messages only: the name visitors saw on it when it was sent (the operator's alias
    # on the desk, else the desk's operator name). Kept as sent: a later rename does not rewrite it.
    visible_name: str | None = None


@dataclass
class ConversationEvent:
    """One line of the append-only log the streams push; `seq` is assigned by the database."""

    id: UUID
    stream: Stream
    conversation_id: UUID
    org_id: int
    type: str
    payload: dict
    created_at: datetime
    seq: int | None = field(default=None)


@dataclass
class Delivery:
    """One push owed to a desk's bot: an outbox row, written in the transaction of the event it
    reports and deleted once sent or given up.

    Only a conversation's lowest-`seq` row is ever sent, so a bot gets its pushes in order.
    """

    # Sent as the push's `X-Chat-Delivery-Id` and body `id`; the bot dedupes by it.
    id: UUID
    binding_id: UUID
    conversation_id: UUID
    type: DeliveryType
    # The whole JSON body pushed, built when the event happened.
    payload: dict
    attempts: int
    # When a pass may send it next. None while an earlier row of its conversation is pending; its
    # `created_at` once it is the first; a claim moves it past the push's lease, a failure past
    # its backoff. Set by the repository, never by the writer.
    next_attempt_at: datetime | None
    created_at: datetime
    # Assigned by the database on insert: the push order.
    seq: int | None = field(default=None)
    # The parts of a multi-part push already delivered (a long Telegram message goes as several);
    # a retry starts at the next one.
    parts_sent: int = 0


@dataclass
class CallbackReceipt:
    """One row per run, written before Django is asked to start it.

    The run id is in the callback URL, so a callback that beats the start response, or one for a
    start whose response was lost, still finds its secret. `session_id` is bound from Django's
    start response or from the first verified callback, whichever comes first.
    """

    run_id: UUID
    conversation_id: UUID
    # The user message that started the run.
    message_id: UUID
    secret: str
    created_at: datetime
    session_id: int | None = None
    received_at: datetime | None = None
    # Tokens already added to the budgets for this run; a later, larger final usage adds the difference.
    tokens_counted: int = 0
