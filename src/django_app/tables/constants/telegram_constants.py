from enum import StrEnum


class TelegramRegistrationBlockerCode(StrEnum):
    """Why registering a node's webhook with Telegram cannot work. Values are an API contract."""

    NO_BOT_KEY = "no_bot_key"
    BOT_KEY_IN_RECYCLE_BIN = "bot_key_in_recycle_bin"
    NO_WEBHOOK_TRIGGER = "no_webhook_trigger"
    WEBHOOK_TRIGGER_IN_RECYCLE_BIN = "webhook_trigger_in_recycle_bin"
    WEBHOOK_TRIGGER_OFFLINE = "webhook_trigger_offline"
    NO_TUNNEL_PROVIDER = "no_tunnel_provider"
    PUBLIC_URL_NOT_HTTPS = "public_url_not_https"
    AUTH_KIND_CONFLICT = "auth_kind_conflict"
    NO_TELEGRAM_SECRET = "no_telegram_secret"
    INVALID_TELEGRAM_SECRET = "invalid_telegram_secret"
    UNRESOLVABLE_TELEGRAM_SECRET = "unresolvable_telegram_secret"
