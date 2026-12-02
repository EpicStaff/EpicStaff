from tables.models.webhook_models import WebhookTriggerAuthKind
from tables.validators.telegram_secret_token_validator import validate_telegram_secret_token

AUTH_SECRET_MIN_LENGTH = 32


def validate_trigger_auth_plaintext(plaintext: str, *, kind: str) -> None:
    """Raise ValueError when `plaintext` cannot authenticate a trigger with `kind` auth.

    Twilio auth holds the account's auth token, which Twilio issues, so it is not checked.
    """
    if kind == WebhookTriggerAuthKind.TWILIO:
        return
    if len(plaintext) < AUTH_SECRET_MIN_LENGTH:
        raise ValueError(
            f"The provided secret must be at least {AUTH_SECRET_MIN_LENGTH} characters long."
        )
    if kind == WebhookTriggerAuthKind.TELEGRAM:
        validate_telegram_secret_token(plaintext)
