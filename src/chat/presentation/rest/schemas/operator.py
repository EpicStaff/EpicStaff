import base64
import re
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from application.delivery_url import DELIVERY_URL_MAX_LENGTH
from application.orchestrators.delivery import MAX_AGE_SECONDS
from common.utils import INTEGER_COLUMN_MAX
from domain.allowed_senders import MAX_ALLOWED_SENDER_ENTRIES
from domain.errors import InvalidCursorError
from domain.models import Binding, Message
from domain.public_name import PUBLIC_NAME_MAX_LENGTH, normalize_public_name
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from presentation.rest.schemas.base import BaseSchema, NulFreeStr, refuse_nul

BLOCKS_ALL = "Maximum {}; 0 blocks every message."
PER_DAY = " Per conversation per UTC day."
# The cap is deployment config, so the orchestrator checks it (BindingLimits), not the schema.
BUDGET = "Tokens; at most the deployment's cap ({} setting)."
SHARED_BUDGET = (
    " Shared by every conversation of the desk, so keep token_budget_per_conversation"
    " a small fraction of it on public desks."
)
DURATION = "Seconds, at least 60 and at most the deployment's cap ({} setting)."
DISPLAYED = "Shown to visitors in the chat widget."
# A minute is the smallest step the reconcile loop can be relied on to keep.
MIN_DURATION_SECONDS = 60
HANDBACK_MESSAGE_MAX_LENGTH = 4000
# Defaults are not the schema's: the orchestrator fills an omitted field from BindingLimits.
OMITTED_DEFAULT = " Omitted: the default in GET /bindings/limits."
STYLE = (
    "support: closes on Resolve, on the visitor's new chat or after `close_after_seconds` of "
    "inactivity. ongoing: never closes on its own."
)
RESPONSE_TIME = "How long a visitor may wait for a person before `on_response_timeout` applies. "
ON_RESPONSE_TIMEOUT = (
    "handback: back to the bot, posting `handback_message`. overdue: the inbox marks it. "
    "wait: nothing."
)
HANDBACK_MESSAGE = "Posted as the bot's message on a hand-back; empty posts nothing."
CLOSE_AFTER = "Support desks close a conversation silent this long; Ongoing ignores it. "
DELIVERY_URL = (
    "Your bot's endpoint: replies, operator messages, hand-offs and closes of its conversations "
    f"are pushed here. An https:// URL of at most {DELIVERY_URL_MAX_LENGTH} characters whose host "
    "is a name resolving only to public addresses (CHAT_DELIVERY_ALLOW_PRIVATE_URLS lifts both "
    "rules, for local testing only); an empty string pushes nothing."
)
BOT_SOURCE_MODE = "any: every address may call the bot API. list: only `bot_allowed_source_cidrs`."
BOT_ALLOWED_SOURCE_CIDRS = (
    "With bot_source_mode list: 1 to "
    f"{MAX_ALLOWED_SENDER_ENTRIES} IPv4 or IPv6 networks or addresses (an address is its own /32 "
    "or /128), stored normalized with repeats merged. Empty with any."
)
# The raw list a request may send, refused before any entry is parsed. Above
# MAX_ALLOWED_SENDER_ENTRIES, so a list with repeats still gets the clearer "at most 50".
MAX_RAW_ALLOWED_SENDER_ENTRIES = 200

BindingName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=255),
    AfterValidator(refuse_nul),
]
PUBLIC_NAME_RULES = (
    f"At most {PUBLIC_NAME_MAX_LENGTH} characters of plain text: no control, invisible "
    "formatting (emoji joiners aside) or bidirectional override characters."
)


def _public_name(value: str) -> str:
    name = normalize_public_name(value)
    if name is None:
        raise ValueError("Must not be blank.")
    return name


# A name visitors see; trimmed and in NFC.
PublicName = Annotated[str, AfterValidator(_public_name)]


class BindingInput(BaseSchema):
    name: BindingName
    graph_id: int = Field(ge=1)
    # None (omitted or null): the orchestrator fills the binding name (first 64 characters) and "Support".
    bot_display_name: PublicName | None = Field(
        default=None, description=f"{DISPLAYED} {PUBLIC_NAME_RULES} Omitted: the binding name."
    )
    operator_display_name: PublicName | None = Field(
        default=None, description=f'{DISPLAYED} {PUBLIC_NAME_RULES} Omitted: "Support".'
    )
    allowed_origins: list[NulFreeStr] = Field(default_factory=list, max_length=50)
    identity_mode: Literal["anonymous", "signed"] = "anonymous"
    history_window: int = Field(default=20, ge=0, le=200)
    max_message_length: int = Field(default=4000, ge=1, le=100_000)
    max_turns: int = Field(default=200, ge=0, description=BLOCKS_ALL.format("turns") + PER_DAY)
    # None only when omitted (the validator refuses an explicit null); the orchestrator fills the default.
    token_budget_per_conversation: int | None = Field(
        default=None,
        ge=1,
        le=INTEGER_COLUMN_MAX,
        description=BUDGET.format("CHAT_CONVERSATION_TOKEN_BUDGET_MAX")
        + PER_DAY
        + " Omitted: CHAT_CONVERSATION_TOKEN_BUDGET_DEFAULT.",
    )
    daily_token_budget: int | None = Field(
        default=None,
        ge=1,
        le=INTEGER_COLUMN_MAX,
        description=BUDGET.format("CHAT_DAILY_TOKEN_BUDGET_MAX")
        + SHARED_BUDGET
        + " Omitted: CHAT_DAILY_TOKEN_BUDGET_DEFAULT.",
    )
    messages_per_minute: int = Field(
        default=10, ge=0, le=1000, description=BLOCKS_ALL.format("messages per minute")
    )
    on_budget_exhausted: Literal["reply", "handoff"] = "reply"
    budget_exhausted_message: NulFreeStr = Field(
        default="This conversation has reached its limit.", max_length=4000
    )
    handoff_enabled: bool = True
    # These five, like the budgets, are None only when omitted (the validator refuses an
    # explicit null); the orchestrator fills the default.
    style: Literal["support", "ongoing"] | None = Field(
        default=None, description=STYLE + OMITTED_DEFAULT
    )
    response_time_seconds: int | None = Field(
        default=None,
        ge=MIN_DURATION_SECONDS,
        le=INTEGER_COLUMN_MAX,
        description=RESPONSE_TIME
        + DURATION.format("CHAT_RESPONSE_TIME_MAX")
        + " Omitted: CHAT_RESPONSE_TIME_DEFAULT.",
    )
    on_response_timeout: Literal["handback", "overdue", "wait"] | None = Field(
        default=None, description=ON_RESPONSE_TIMEOUT + OMITTED_DEFAULT
    )
    handback_message: NulFreeStr | None = Field(
        default=None,
        max_length=HANDBACK_MESSAGE_MAX_LENGTH,
        description=HANDBACK_MESSAGE + OMITTED_DEFAULT,
    )
    close_after_seconds: int | None = Field(
        default=None,
        ge=MIN_DURATION_SECONDS,
        le=INTEGER_COLUMN_MAX,
        description=CLOSE_AFTER
        + DURATION.format("CHAT_CLOSE_AFTER_MAX")
        + " Omitted: CHAT_CLOSE_AFTER_DEFAULT.",
    )
    delivery_url: NulFreeStr = Field(default="", description=DELIVERY_URL)
    bot_source_mode: Literal["any", "list"] = Field(default="any", description=BOT_SOURCE_MODE)
    bot_allowed_source_cidrs: list[NulFreeStr] = Field(
        default_factory=list,
        max_length=MAX_RAW_ALLOWED_SENDER_ENTRIES,
        description=BOT_ALLOWED_SOURCE_CIDRS,
    )

    @field_validator(
        "token_budget_per_conversation",
        "daily_token_budget",
        "style",
        "response_time_seconds",
        "on_response_timeout",
        "handback_message",
        "close_after_seconds",
        mode="before",
    )
    @classmethod
    def _defaulted_not_null(cls, value):
        # Defaults are not validated, so this runs only on a value the client sent.
        if value is None:
            raise ValueError("Cannot be null; omit it for the configured default.")
        return value


class BindingPatch(BaseSchema):
    name: BindingName | None = None
    graph_id: int | None = Field(default=None, ge=1)
    bot_display_name: PublicName | None = Field(
        default=None, description=f"{DISPLAYED} {PUBLIC_NAME_RULES}"
    )
    operator_display_name: PublicName | None = Field(
        default=None, description=f"{DISPLAYED} {PUBLIC_NAME_RULES}"
    )
    allowed_origins: list[NulFreeStr] | None = Field(default=None, max_length=50)
    identity_mode: Literal["anonymous", "signed"] | None = None
    history_window: int | None = Field(default=None, ge=0, le=200)
    max_message_length: int | None = Field(default=None, ge=1, le=100_000)
    max_turns: int | None = Field(
        default=None, ge=0, description=BLOCKS_ALL.format("turns") + PER_DAY
    )
    token_budget_per_conversation: int | None = Field(
        default=None,
        ge=1,
        le=INTEGER_COLUMN_MAX,
        description=BUDGET.format("CHAT_CONVERSATION_TOKEN_BUDGET_MAX") + PER_DAY,
    )
    daily_token_budget: int | None = Field(
        default=None,
        ge=1,
        le=INTEGER_COLUMN_MAX,
        description=BUDGET.format("CHAT_DAILY_TOKEN_BUDGET_MAX") + SHARED_BUDGET,
    )
    messages_per_minute: int | None = Field(
        default=None, ge=0, le=1000, description=BLOCKS_ALL.format("messages per minute")
    )
    on_budget_exhausted: Literal["reply", "handoff"] | None = None
    budget_exhausted_message: NulFreeStr | None = Field(default=None, max_length=4000)
    handoff_enabled: bool | None = None
    style: Literal["support", "ongoing"] | None = Field(default=None, description=STYLE)
    response_time_seconds: int | None = Field(
        default=None,
        ge=MIN_DURATION_SECONDS,
        le=INTEGER_COLUMN_MAX,
        description=RESPONSE_TIME + DURATION.format("CHAT_RESPONSE_TIME_MAX"),
    )
    on_response_timeout: Literal["handback", "overdue", "wait"] | None = Field(
        default=None, description=ON_RESPONSE_TIMEOUT
    )
    handback_message: NulFreeStr | None = Field(
        default=None, max_length=HANDBACK_MESSAGE_MAX_LENGTH, description=HANDBACK_MESSAGE
    )
    close_after_seconds: int | None = Field(
        default=None,
        ge=MIN_DURATION_SECONDS,
        le=INTEGER_COLUMN_MAX,
        description=CLOSE_AFTER + DURATION.format("CHAT_CLOSE_AFTER_MAX"),
    )
    # Null is refused by the orchestrator (NullFieldsError), like every other field here.
    delivery_url: NulFreeStr | None = Field(default=None, description=DELIVERY_URL)
    bot_source_mode: Literal["any", "list"] | None = Field(
        default=None, description=BOT_SOURCE_MODE
    )
    bot_allowed_source_cidrs: list[NulFreeStr] | None = Field(
        default=None,
        max_length=MAX_RAW_ALLOWED_SENDER_ENTRIES,
        description=BOT_ALLOWED_SOURCE_CIDRS
        + " Omitted: the stored list, with bot_source_mode list.",
    )


class TelegramConnectionOutput(BaseSchema):
    """A desk's Telegram bot. Its token and the webhook's secret are never shown."""

    bot_username: str = Field(description="The bot's @username, without the @.")
    webhook_url: str = Field(description="Where Telegram posts the bot's updates.")
    connected_at: datetime


class BindingOutput(BaseSchema):
    id: UUID
    org_id: int
    graph_id: int
    name: str
    bot_display_name: str
    operator_display_name: str
    public_key: str
    allowed_origins: list[str]
    identity_mode: str
    is_active: bool
    history_window: int
    max_message_length: int
    max_turns: int
    token_budget_per_conversation: int
    daily_token_budget: int
    messages_per_minute: int
    on_budget_exhausted: str
    budget_exhausted_message: str
    handoff_enabled: bool
    broken_reason: str | None
    contract_errors: list[str]
    created_at: datetime
    updated_at: datetime
    style: str
    response_time_seconds: int
    on_response_timeout: str
    handback_message: str
    close_after_seconds: int
    delivery_url: str = Field(description="Empty when the desk pushes nothing.")
    messages_endpoint: str = Field(
        description="Where the desk's bot posts its users' messages, with the bot key."
    )
    bot_api_enabled: bool = Field(
        description="The desk has a bot key; the key is never shown again."
    )
    bot_source_mode: str
    bot_allowed_source_cidrs: list[str]
    delivery_failing_since: datetime | None = Field(
        description="Since when pushes to `delivery_url` fail; null while the latest one went through."
    )
    delivery_last_error: str = Field(
        description="Why the latest push failed: HTTP <status>, timeout, connection_error or "
        "blocked_address; expired when a push was dropped unsent after "
        f"{MAX_AGE_SECONDS // 3600} hours of retries; "
        "empty when none did."
    )
    telegram: TelegramConnectionOutput | None = Field(
        description="The desk's Telegram bot; null when none is connected. A desk has a bot "
        "key or a Telegram bot, never both."
    )

    @classmethod
    def from_binding(
        cls, binding: Binding, messages_endpoint: str, telegram_webhook_url: str
    ) -> Self:
        computed = {
            "messages_endpoint": messages_endpoint,
            "telegram": (
                TelegramConnectionOutput(
                    bot_username=binding.telegram_bot_username,
                    webhook_url=telegram_webhook_url,
                    connected_at=binding.telegram_connected_at,
                )
                if binding.telegram_connected
                else None
            ),
        }
        fields = {name: getattr(binding, name) for name in cls.model_fields if name not in computed}
        return cls.model_validate({**fields, **computed})


class BindingWithSecretOutput(BindingOutput):
    identity_secret: str | None


class TelegramConnectInput(BaseSchema):
    # The format is checked after the desk is found (TelegramConnector.connect), so an unknown
    # desk answers 404 whatever the token; the length cap only bounds what is read.
    bot_token: NulFreeStr = Field(
        max_length=256,
        description="The bot's token from @BotFather. Stored encrypted and never shown again.",
    )
    replace_webhook: bool = Field(
        default=False,
        description="Take the bot's webhook over when it posts its updates to another address. "
        "Without it that case is refused (409 `telegram_webhook_conflict`, the address in "
        "`context.current_url`) and nothing changes.",
    )


class TelegramWebhookOutput(BaseSchema):
    """Where the desk's bot sends its updates now, by Telegram's `getWebhookInfo`."""

    url: str = Field(description="The bot's webhook; empty when it has none.")
    points_here: bool = Field(
        description="Whether `url` is this desk's webhook. False: the desk receives nothing "
        "from the bot until it is registered again (POST on this path)."
    )
    pending_update_count: int = Field(description="Updates Telegram holds, not yet delivered.")
    last_error_message: str | None = Field(
        description="Telegram's text about its last failed delivery to `url`; null when none."
    )
    last_error_at: datetime | None = Field(description="When that delivery failed.")


class BotKeyOutput(BaseSchema):
    bot_key: str = Field(
        description="Shown once: only its encryption is stored. The bot sends it as "
        "`Authorization: Bearer <bot_key>`, and pushes are signed with it."
    )


class ContractMissing(BaseSchema):
    """What a flow lacks to serve chat, by name: no flag set and empty lists mean it can."""

    missing_start_node: bool
    missing_end_node: bool
    start_variables: list[str] = Field(
        description="Start node variables to declare, of `chat_history` and `user_message`; "
        "empty when the start node is missing."
    )
    end_outputs: list[str] = Field(
        description="End node output map keys to add (`reply`); empty when the end node is missing."
    )


class ContractCheckOutput(BaseSchema):
    """What stops a flow from serving chat; empty means it can."""

    contract_errors: list[str]
    contract_missing: ContractMissing


class LimitCaps(BaseSchema):
    token_budget_per_conversation: int
    daily_token_budget: int
    response_time_seconds: int = Field(description="Seconds.")
    close_after_seconds: int = Field(description="Seconds.")


class LimitDefaults(LimitCaps):
    style: str
    on_response_timeout: str
    handback_message: str


class BindingLimitsOutput(BaseSchema):
    """What a binding created without them gets (`defaults`): the deployment's token budgets and
    inactivity durations, and the response action and notice; and the most a binding may set
    for each budget and duration (`caps`)."""

    defaults: LimitDefaults
    caps: LimitCaps


class SnippetOutput(BaseSchema):
    public_key: str
    chat_base_url: str
    snippet: str


class ConversationOutput(BaseSchema):
    """An inbox row: validates `conversation_summary`, the same dict `conversation.updated` carries."""

    # A key the summary adds or drops fails here, so the REST row and the stream row cannot drift.
    model_config = ConfigDict(extra="forbid")

    id: UUID
    binding_id: UUID
    visitor_number: int = Field(
        description="Per binding, from 1 in creation order, test conversations included."
    )
    chat_user_id: str | None = Field(
        description="The verified customer id on signed bindings; null otherwise."
    )
    mode: str
    state: str
    is_test: bool
    assigned_operator_id: int | None
    assigned_operator_name: str | None = Field(
        description="The holder's EpicStaff display name; null when unassigned or not known yet."
    )
    tokens_used: int = Field(description="Lifetime total.")
    turns: int = Field(description="Lifetime total.")
    tokens_today: int = Field(
        description="Counted against token_budget_per_conversation; restarts each UTC day."
    )
    turns_today: int = Field(description="Counted against max_turns; restarts each UTC day.")
    last_message_at: datetime | None
    last_message_preview: str
    last_message_role: str | None = Field(
        description="user, assistant, operator or system; null before the first message."
    )
    last_message_author_user_id: int | None = Field(
        description="The operator who wrote the last message; null unless it is an operator reply."
    )
    last_message_author_name: str | None = Field(
        description="That operator's EpicStaff display name; null when not known yet."
    )
    handoff_reason: str
    handoff_at: datetime | None = Field(
        description="When it last left bot mode; null in bot mode. The human section queues by it."
    )
    claimed_at: datetime | None = Field(
        description="When the current holder took it; null while nobody holds it. A take over by "
        "another operator restarts it, a return to the bot clears it and a close keeps it. A "
        "conversation the previous release claimed or released during an upgrade may have it "
        "null while held, or still set while nobody holds it."
    )
    visitor_waiting_since: datetime | None = Field(
        description="Since when the visitor has waited for a person: set by a hand-off or by a "
        "visitor message after the last operator reply, cleared by an operator reply, a return "
        "to the bot or a close; a take over keeps it. Set while an open conversation is "
        "awaiting_human, null in bot mode. Overdue once the desk's response_time_seconds have "
        "passed since."
    )
    status: str = Field(description="open or closed; a closed conversation never reopens.")
    close_reason: str | None = Field(
        description="resolved (an operator), ended (the visitor) or inactive (the desk's "
        "close-after timer); null while open."
    )
    closed_at: datetime | None = Field(description="Null while open. Closed lists by it.")
    closed_by_user_id: int | None = Field(
        description="The operator who resolved it; null for any other reason."
    )
    closed_by_name: str | None = Field(
        description="That operator's EpicStaff display name; null when not known yet."
    )
    run_paused_at: datetime | None = Field(
        description="Set while the bot's run waits for a person in EpicStaff (a Human approval "
        "node); null otherwise. Cleared when the run goes on or ends."
    )
    run_pause_expires_at: datetime | None = Field(
        description="When that wait times out in EpicStaff; null while not paused or when the "
        "wait has no timeout."
    )


class VisitorTokenOutput(BaseSchema):
    visitor_token: str


class TestConversationOutput(BaseSchema):
    visitor_token: str
    # The inbox stream announces the row before this response lands, so the caller gets it here too.
    conversation: ConversationOutput


class ConversationPageOutput(BaseSchema):
    results: list[ConversationOutput]
    next_cursor: str | None = Field(
        description="Pass back as `cursor` for the next page; null on the last page."
    )


class InboxBadgeOutput(BaseSchema):
    id: UUID
    binding_id: UUID
    assigned_operator_id: int | None


class InboxBadgesOutput(BaseSchema):
    """Every conversation the Waiting counts include, org-wide, tests excluded; a closed
    conversation never waits.

    Count per desk by `binding_id` and for Mine by `assigned_operator_id`; keep the set current
    from each `conversation.updated`. Only Waiting is counted: the demand still open, plus
    chats a visitor left unanswered (an unclaimed hand-off, a last "thanks" after an answer)
    until they are answered, released, handed back or closed. In progress holds answered
    conversations until someone releases or closes them, or a Support desk's close-after timer
    does, so it is no demand to count.
    """

    waiting: list[InboxBadgeOutput]


class _InboxCursor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # The section's key: `visitor_waiting_since` (waiting), `handoff_at` (human), `closed_at`
    # (closed) or `last_message_at` (in progress, bot, test).
    at: AwareDatetime
    id: UUID


_URL_SAFE_BASE64 = re.compile(r"[A-Za-z0-9_-]+")


def encode_inbox_cursor(key: tuple[datetime, UUID]) -> str:
    """Opaque `cursor` for the inbox list: unpadded url-safe base64 of the keyset as JSON."""
    at, conversation_id = key
    cursor = _InboxCursor(at=at, id=conversation_id)
    return base64.urlsafe_b64encode(cursor.model_dump_json().encode()).decode().rstrip("=")


def decode_inbox_cursor(value: str) -> tuple[datetime, UUID]:
    """Keyset from a `cursor` produced by `encode_inbox_cursor`.

    Raises:
        InvalidCursorError: Not url-safe base64, not JSON, or not exactly the two key fields.
    """
    # The decoder silently drops characters outside the alphabet; reject them instead.
    if not _URL_SAFE_BASE64.fullmatch(value):
        raise InvalidCursorError()
    # pydantic.ValidationError, binascii.Error and UnicodeDecodeError are all ValueErrors.
    try:
        cursor = _InboxCursor.model_validate_json(
            base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        )
    except ValueError as error:
        raise InvalidCursorError() from error
    return cursor.at, cursor.id


class OperatorMessageOutput(BaseSchema):
    id: UUID
    role: str
    content: str
    actions: list | None
    action: dict | None
    session_id: int | None
    created_at: datetime
    author_user_id: int | None
    visible_name: str | None = Field(
        description="Operator messages: the name visitors saw on it (the author's alias on the "
        "desk, else the desk's operator name), as sent. Null on any other message."
    )
    author_name: str | None = Field(
        description="The authoring operator's EpicStaff display name; null when not known yet "
        "and on visitor, bot and system messages."
    )

    @classmethod
    def from_message(cls, message: Message, author_name: str | None) -> Self:
        fields = {
            name: getattr(message, name) for name in cls.model_fields if name != "author_name"
        }
        return cls.model_validate({**fields, "author_name": author_name})


class OperatorAliasOutput(BaseSchema):
    binding_id: UUID
    alias: str


class MyAliasInput(BaseSchema):
    alias: str | None = Field(
        description=f"Your name on this desk, shown to visitors on your replies. {PUBLIC_NAME_RULES} "
        "Unique on the desk ignoring case, and not the desk's bot name. Null or blank clears it."
    )

    @field_validator("alias")
    @classmethod
    def _normalized(cls, value: str | None) -> str | None:
        return normalize_public_name(value) if value is not None else None


class MyAliasOutput(BaseSchema):
    binding_id: UUID
    alias: str | None
    visible_name: str = Field(
        description="What visitors now see on your replies here: the alias, else the desk's "
        "operator name."
    )


class ClaimInput(BaseSchema):
    force: bool = False


class CloseInput(BaseSchema):
    force: bool = Field(default=False, description="Close one another operator holds.")


class ReplyInput(BaseSchema):
    content: NulFreeStr = Field(min_length=1, max_length=100_000)
