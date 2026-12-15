"""Hand a secret's changed value to the integrations that hold it between runs.

The trigger registry is re-pushed by the Secret post_save signal; these are the rest.
"""

from collections.abc import Callable

from django.db.models import Q
from tables.models.graph_models import TelegramTriggerNode
from tables.models.webhook_models import (
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)


def forget_telegram_registrations(secret_id: int) -> None:
    """Make the next registration of every Telegram trigger using the secret call setWebhook.

    A registration is recorded by secret id, which a value change keeps, so the record
    would otherwise read as current and every later registration would skip Telegram.
    Only the secret-id columns are cleared: the recorded URL is still the one the bot
    posts to, and retiring a bot's webhook reads it.
    """
    telegram_auths = WebhookTriggerAuth.all_objects.filter(kind=WebhookTriggerAuthKind.TELEGRAM)
    telegram_auths.filter(registered_secret_id=secret_id).update(registered_secret_id=None)
    telegram_auths.filter(registered_bot_api_key_secret_id=secret_id).update(
        registered_bot_api_key_secret_id=None
    )


ValueChangeListener = Callable[[int], None]

_value_change_listeners: list[ValueChangeListener] = []


def register_value_change_listener(listener: ValueChangeListener) -> None:
    """Have `listener(secret_id)` run on every change of a secret's value.

    For another app whose integrations hold a secret's value between runs. It runs after
    commit, after the Telegram webhooks are registered, and must not raise: log a
    failure instead.
    """
    _value_change_listeners.append(listener)


def push_changed_value(secret_id: int) -> None:
    """Register the Telegram webhooks that use the secret, then run the registered listeners.

    Telegram keeps a trigger's auth as its webhook's `secret_token` and posts to the bot
    the key belongs to, so the webhook is set again; a failure is logged, and the record
    `forget_telegram_registrations` cleared makes the next registration retry. Run after
    commit, after the trigger registry's re-push, so the webhook service already holds the
    new value when Telegram starts sending it.
    """
    # Deferred: the service imports the secrets package, which imports this module.
    from tables.services.telegram_trigger_service import TelegramTriggerService

    telegram_service = TelegramTriggerService()
    nodes = TelegramTriggerNode.objects.filter(
        Q(telegram_bot_api_key_secret_id=secret_id)
        | Q(
            webhook_trigger__auth__secret_id=secret_id,
            webhook_trigger__auth__kind=WebhookTriggerAuthKind.TELEGRAM,
        )
    ).distinct()
    for node in nodes:
        telegram_service.register_and_log(node)
    for listener in _value_change_listeners:
        listener(secret_id)
