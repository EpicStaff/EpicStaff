__all__ = [
    "AliasReservedError",
    "AliasTakenError",
    "BindingBrokenError",
    "BindingInactiveError",
    "BotApiEnabledError",
    "BotNameTakenError",
    "BudgetAboveCapError",
    "CallbackRejectedError",
    "ChatError",
    "ClaimTimedOutError",
    "ClaimedByOtherError",
    "ContractFailedError",
    "ConversationClosedError",
    "DeskNameUnusableAsBotNameError",
    "DurationAboveCapError",
    "FlowForbiddenError",
    "FlowNotFoundError",
    "FlowStartError",
    "FlowUnavailableError",
    "ForbiddenError",
    "InvalidBotKeyError",
    "InvalidCursorError",
    "InvalidFieldError",
    "InvalidIdentityError",
    "InvalidInternalKeyError",
    "InvalidSearchError",
    "InvalidTelegramSecretError",
    "InvalidTokenError",
    "MessageTooLongError",
    "NotAssignedError",
    "NotFoundError",
    "NotMemberError",
    "NullFieldsError",
    "OriginNotAllowedError",
    "RateLimitedError",
    "RunInProgressError",
    "RunNotFoundError",
    "SecretUseForbiddenError",
    "SenderNotAllowedError",
    "SessionMismatchError",
    "TelegramBotInUseError",
    "TelegramChangeInProgressError",
    "TelegramConnectedError",
    "TelegramNeedsHttpsError",
    "TelegramNotConnectedError",
    "TelegramTokenRejectedError",
    "TelegramUnavailableError",
    "TelegramWebhookConflictError",
    "UndecryptableError",
    "UnknownFlowError",
    "UnknownRunError",
    "UnknownSecretError",
    "UpstreamUnavailableError",
]


class ChatError(Exception):
    """Base of every error the REST layer answers with its own status and code.

    The answer is one error item: `detail` is the message, `attr` the `field` extra, and
    `context` the other extras. A 5xx subclass answers with `default_message` only; its
    own message goes to the log.
    """

    code = "internal_error"
    status_code = 500
    default_message = "Internal error."

    def __init__(self, message: str = "", /, **extra):
        super().__init__(message or self.default_message)
        self.extra = extra

    @property
    def message(self) -> str:
        return str(self)


class InvalidTokenError(ChatError):
    code, status_code, default_message = "invalid_token", 401, "Unknown or revoked visitor token."


class InvalidIdentityError(ChatError):
    code, status_code, default_message = (
        "invalid_identity",
        401,
        "Identity token missing, expired or badly signed.",
    )


class CallbackRejectedError(ChatError):
    code, status_code, default_message = (
        "invalid_signature",
        401,
        "Callback signature or timestamp rejected.",
    )


class InvalidInternalKeyError(ChatError):
    code, status_code, default_message = (
        "invalid_internal_key",
        401,
        "Missing or wrong internal API key.",
    )


class InvalidBotKeyError(ChatError):
    """Every refusal of a bot's key, whatever the cause: no key, a wrong one, another desk's,
    an unknown desk or a desk without a key. Always raised without a message, so every case
    answers the same bytes and a caller learns nothing about which desks exist."""

    code, status_code, default_message = (
        "invalid_bot_key",
        401,
        "Missing or wrong bot key for this desk.",
    )


class ForbiddenError(ChatError):
    code, status_code, default_message = "forbidden", 403, "Missing permission."


class SenderNotAllowedError(ChatError):
    code, status_code, default_message = (
        "sender_not_allowed",
        403,
        "This address may not call the desk's bot API.",
    )


class InvalidTelegramSecretError(ChatError):
    """Every refusal of an update posted to a desk's Telegram webhook before its sender is
    checked: no secret header, a wrong one, an unknown desk or a desk without Telegram. Always
    raised without a message, so every case answers the same bytes."""

    code, status_code, default_message = (
        "invalid_telegram_secret",
        401,
        "Missing or wrong Telegram secret for this desk.",
    )


class FlowForbiddenError(ChatError):
    code, status_code, default_message = (
        "flow_forbidden",
        403,
        "flows:read is required to bind this flow.",
    )


class SecretUseForbiddenError(ChatError):
    code, status_code, default_message = (
        "secret_use_forbidden",
        403,
        "secrets:use is required to use this secret.",
    )

    def __init__(self):
        super().__init__(field="secret_id")


class OriginNotAllowedError(ChatError):
    code, status_code, default_message = (
        "origin_not_allowed",
        403,
        "Origin is not allowed on this binding.",
    )


class NotFoundError(ChatError):
    code, status_code, default_message = "not_found", 404, "Not found."


class UnknownRunError(ChatError):
    code, status_code, default_message = "unknown_run", 404, "No run with this id."


class SessionMismatchError(ChatError):
    code, status_code, default_message = (
        "session_mismatch",
        409,
        "The callback names another session than the one this run is bound to.",
    )


class RunInProgressError(ChatError):
    code, status_code, default_message = "run_in_progress", 409, "A reply is still being produced."


class ClaimedByOtherError(ChatError):
    code, status_code, default_message = (
        "claimed_by_other",
        409,
        "Another operator holds this conversation.",
    )


class NotAssignedError(ChatError):
    code, status_code, default_message = (
        "not_assigned",
        409,
        "Only the assigned operator can reply, and only in human mode.",
    )


class ConversationClosedError(ChatError):
    code, status_code, default_message = (
        "conversation_closed",
        409,
        "The conversation is closed; a new message needs a new conversation.",
    )

    def __init__(self, close_reason: str):
        super().__init__(close_reason=close_reason)


class BindingInactiveError(ChatError):
    code, status_code, default_message = "binding_inactive", 410, "The binding was switched off."


class MessageTooLongError(ChatError):
    code, status_code, default_message = "message_too_long", 413, "Message is empty or too long."


class RateLimitedError(ChatError):
    code, status_code, default_message = "rate_limited", 429, "Too many messages."

    def __init__(self, retry_after: int):
        super().__init__(retry_after=retry_after)
        self.retry_after = retry_after


class TelegramNeedsHttpsError(ChatError):
    code, status_code, default_message = (
        "telegram_needs_https",
        409,
        "Telegram needs the chat service on a public HTTPS address (CHAT_PUBLIC_BASE_URL).",
    )


class BotApiEnabledError(ChatError):
    code, status_code, default_message = (
        "bot_api_enabled",
        409,
        "Turn off the bot API first: a desk uses the bot API or Telegram, not both.",
    )


class TelegramConnectedError(ChatError):
    code, status_code, default_message = (
        "telegram_connected",
        409,
        "Disconnect Telegram first.",
    )


class TelegramNotConnectedError(ChatError):
    code, status_code, default_message = (
        "telegram_not_connected",
        409,
        "This desk is not connected to a Telegram bot.",
    )


class TelegramBotInUseError(ChatError):
    code, status_code, default_message = (
        "telegram_bot_in_use",
        409,
        "This bot is already connected to another desk.",
    )

    def __init__(self, desk_name: str | None):
        """`desk_name`: the desk it is connected to, only when that desk is in the caller's org."""
        super().__init__(**({"desk_name": desk_name} if desk_name is not None else {}))


class TelegramChangeInProgressError(ChatError):
    """Another Telegram connect or disconnect of the desk, or its delete, is running; refused
    at once rather than waited for, since that one may be talking to Telegram for a while."""

    code, status_code, default_message = (
        "telegram_change_in_progress",
        409,
        "A Telegram change of this desk is in progress. Try again in a moment.",
    )


class TelegramWebhookConflictError(ChatError):
    """The bot already sends its updates to another address; replacing it is the owner's call."""

    code, status_code, default_message = (
        "telegram_webhook_conflict",
        409,
        "This bot already sends its updates to another address.",
    )

    def __init__(self, current_url: str):
        super().__init__(current_url=current_url)


class AliasTakenError(ChatError):
    code, status_code, default_message = (
        "alias_taken",
        409,
        "Another operator on this desk already uses this name.",
    )


class AliasReservedError(ChatError):
    code, status_code, default_message = (
        "alias_reserved",
        409,
        "This is the desk's bot name; visitors could not tell you apart.",
    )


class BotNameTakenError(ChatError):
    code, status_code, default_message = (
        "bot_name_taken",
        409,
        (
            "An operator on this desk already uses this name; visitors could not tell the bot "
            "from them. Choose another bot name."
        ),
    )

    def __init__(self):
        super().__init__(field="bot_display_name")


class InvalidCursorError(ChatError):
    code, status_code, default_message = "invalid_cursor", 400, "The page cursor is malformed."


class InvalidSearchError(ChatError):
    code, status_code, default_message = "invalid_search", 400, "The search is not valid."


class NotATestConversationError(ChatError):
    code, status_code, default_message = (
        "not_a_test_conversation",
        400,
        "Visitor tokens are issued to operators only for test conversations.",
    )


class TelegramTokenRejectedError(ChatError):
    code, status_code, default_message = (
        "telegram_token_rejected",
        400,
        "Telegram did not accept this bot token.",
    )

    def __init__(self):
        super().__init__(field="secret_id")


class UnknownFlowError(ChatError):
    code, status_code, default_message = (
        "unknown_flow",
        400,
        "The flow does not exist in this organization.",
    )


class UnknownSecretError(ChatError):
    code, status_code, default_message = (
        "unknown_secret",
        400,
        "The secret does not exist in this organization.",
    )

    def __init__(self):
        super().__init__(field="secret_id")


class BudgetAboveCapError(ChatError):
    code, status_code = "budget_above_cap", 400

    def __init__(self, field: str, cap: int):
        super().__init__(f"`{field}` cannot exceed {cap} on this deployment.", field=field, max=cap)


class DeskNameUnusableAsBotNameError(ChatError):
    """The bot takes the desk name when no bot name is given, and this desk name can't be shown to visitors."""

    # `validation_error` on `bot_display_name`, so the desk dialog shows it under the bot name.
    code, status_code = "validation_error", 400

    def __init__(self, reason: str):
        super().__init__(
            f"The desk name becomes the bot's name, which visitors see: {reason} Enter a bot name.",
            field="bot_display_name",
        )


class InvalidFieldError(ChatError):
    """A request field the service refuses for a reason the schema cannot see (it needs the
    stored row, a lookup or the deployment's settings)."""

    # `validation_error` on the field, so the desk dialog shows it under that field.
    code, status_code = "validation_error", 400

    def __init__(self, field: str, message: str):
        super().__init__(message, field=field)


class NullFieldsError(ChatError):
    """Fields a binding update set to null, which none of them may be."""

    # `validation_error`, like the other refused fields, because the desk dialog branches on it.
    code, status_code, default_message = "validation_error", 400, "This field cannot be null."

    def __init__(self, fields: list[str]):
        super().__init__()
        self.fields = fields


class DurationAboveCapError(ChatError):
    code, status_code = "duration_above_cap", 400

    def __init__(self, field: str, cap: int):
        super().__init__(
            f"`{field}` cannot exceed {cap} seconds on this deployment.", field=field, max=cap
        )


class ContractFailedError(ChatError):
    code, status_code, default_message = "contract_failed", 400, "The flow cannot serve chat."

    def __init__(self, errors: list[str], missing: dict | None):
        """`missing` is the structured form of `errors` (see `contract_missing`); None when unknown."""
        super().__init__(contract_errors=errors, contract_missing=missing)


# What a visitor sees when the desk cannot run its flow; the cause is in `code` and the logs.
TRY_AGAIN_MESSAGE = "Something went wrong. Please try again later."


class BindingBrokenError(ChatError):
    code, status_code, default_message = "binding_broken", 503, TRY_AGAIN_MESSAGE


class FlowUnavailableError(ChatError):
    code, status_code, default_message = "flow_unavailable", 503, TRY_AGAIN_MESSAGE


class UpstreamUnavailableError(ChatError):
    code, status_code, default_message = (
        "upstream_unavailable",
        503,
        "EpicStaff could not be reached.",
    )


class TelegramUnavailableError(ChatError):
    """Telegram gave no usable answer: a timeout, a connection error, a 3xx, 5xx or 429, or
    `ok: false`. Carries no Telegram text: its descriptions are not the chat's to show."""

    code, status_code, default_message = (
        "telegram_unavailable",
        502,
        "Telegram could not be reached.",
    )


# Port-level errors: raised by adapters, translated by orchestrators, never reach HTTP as-is.
class FlowNotFoundError(Exception):
    """Django answered 404 for the graph."""


class FlowStartError(Exception):
    """Django refused or failed to start the run (anything but 201 and 404).

    Carries the status only, never the answer's body: nothing in the chat reads it, and it is
    text the chat does not control (a refusal can name the flow's secrets, a proxy's error
    page can hold anything), so it must stay out of the logs.
    """

    def __init__(self, status_code: int):
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


class RunNotFoundError(Exception):
    """Django answered 404 for the session."""


class NotMemberError(Exception):
    """Django refused the org header for this user."""


class UndecryptableError(Exception):
    """A stored value was encrypted with a key the service no longer holds, or is corrupt."""


class ClaimTimedOutError(Exception):
    """A delivery claim ran out of its time limit, waiting for its turn or claiming, and was
    cancelled: its transaction is rolled back, so it leased nothing."""
