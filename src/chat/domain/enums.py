from enum import StrEnum


class IdentityMode(StrEnum):
    ANONYMOUS = "anonymous"
    SIGNED = "signed"


class OnBudgetExhausted(StrEnum):
    REPLY = "reply"
    HANDOFF = "handoff"


class Mode(StrEnum):
    BOT = "bot"
    AWAITING_HUMAN = "awaiting_human"
    HUMAN = "human"


class ConversationStatus(StrEnum):
    """Open or closed, apart from the mode; a closed conversation never reopens."""

    OPEN = "open"
    CLOSED = "closed"


class CloseReason(StrEnum):
    # An operator resolved it.
    RESOLVED = "resolved"
    # The visitor started a new chat.
    ENDED = "ended"
    # The desk's close-after timer.
    INACTIVE = "inactive"


class BindingStyle(StrEnum):
    """Support closes on Resolve, on the visitor's new chat or after inactivity; Ongoing never
    closes on its own, so one thread carries the visitor's whole history."""

    SUPPORT = "support"
    ONGOING = "ongoing"


class OnResponseTimeout(StrEnum):
    """What a desk does once a visitor has waited past its response time."""

    # Back to the bot, with the desk's notice.
    HANDBACK = "handback"
    # Nothing here: the inbox marks the conversation overdue.
    OVERDUE = "overdue"
    WAIT = "wait"


class InboxSection(StrEnum):
    """The operator inbox's lists.

    Waiting, In progress, Bot, Test and Closed never share a row; only Test lists tests, open
    and closed alike.

    Waiting: a visitor waits for a person (`visitor_waiting_since` set): handed off and not
    answered yet, or held and the visitor wrote after the last operator reply, or held since a
    take over straight from the bot that found the visitor's message or a run-failure notice
    last. In progress: open, held by an operator with nobody waiting, and at least one message:
    the operator replied after the visitor's last message, or took it over from the bot after
    the bot answered and the visitor has not written since. Each desk's inactivity rules bound
    them: a desk set to hand back returns a visitor waiting past its response time to the bot,
    and a Support desk closes a conversation silent for its close-after time. Otherwise a
    conversation stays until someone acts: on an Ongoing desk, In progress always does, and
    Waiting does unless the desk hands back.

    Bot: open, with the bot, at least one message. Test: operators' test conversations with at
    least one message, whatever their state. Closed: closed, at least one message, not a test.
    Human, every open handed-off conversation, overlaps Waiting and In progress; it stays until
    every client lists those instead.
    """

    WAITING = "waiting"
    IN_PROGRESS = "in_progress"
    HUMAN = "human"
    BOT = "bot"
    TEST = "test"
    CLOSED = "closed"

    @property
    def key_field(self) -> str:
        """The `Conversation` field the section is ordered by, then by id."""
        return _SECTION_KEYS[self]


_SECTION_KEYS = {
    InboxSection.WAITING: "visitor_waiting_since",
    InboxSection.IN_PROGRESS: "last_message_at",
    InboxSection.HUMAN: "handoff_at",
    InboxSection.BOT: "last_message_at",
    InboxSection.TEST: "last_message_at",
    InboxSection.CLOSED: "closed_at",
}


class InboxOrder(StrEnum):
    """Newest or oldest activity first. Waiting and Human are queues and ignore it, and Closed
    always lists the most recently closed first."""

    NEWEST = "newest"
    OLDEST = "oldest"


class RunState(StrEnum):
    IDLE = "idle"
    STARTING = "starting"
    RUNNING = "running"


class Role(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    OPERATOR = "operator"
    SYSTEM = "system"


class Stream(StrEnum):
    CONVERSATION = "conversation"
    INBOX = "inbox"


class SubmitState(StrEnum):
    PROCESSING = "processing"
    FORWARDED_TO_OPERATOR = "forwarded_to_operator"
    BUDGET_EXHAUSTED = "budget_exhausted"
    # The visitor stopped the run before or while it started: the message is stored, no reply comes.
    STOPPED = "stopped"
    # Bot channel only: a run was in flight, so the message waits for the run after it.
    QUEUED = "queued"


class Channel(StrEnum):
    """Where a conversation's end user writes from; each channel has its own open conversation
    per subject, so a widget visitor and a bot user with the same id never share one."""

    WIDGET = "widget"
    # A customer's own bot, through the desk's bot API; replies are pushed to its delivery URL.
    BOT = "bot"


class BotSourceMode(StrEnum):
    """Which addresses may call a desk's bot API."""

    ANY = "any"
    # Only `bot_allowed_source_cidrs`.
    LIST = "list"


class DeliveryType(StrEnum):
    """What a push to a desk's bot reports."""

    MESSAGE_CREATED = "message.created"
    MODE_CHANGED = "conversation.mode_changed"
    CLOSED = "conversation.closed"


TERMINAL_RUN_STATUSES = frozenset({"end", "error", "stop", "expired"})
# Django's session status while a run waits for a person (a Human approval node).
RUN_PAUSED_STATUS = "wait_for_user"
# Statuses Django sends as a notice while the run goes on; a resume is never sent, the reconcile
# poll or the final callback reports it.
RUN_NOTICE_STATUSES = frozenset({RUN_PAUSED_STATUS})
