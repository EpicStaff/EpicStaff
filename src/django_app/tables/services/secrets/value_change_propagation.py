"""Hand a secret's changed value to the integrations that hold it between runs.

The trigger registry is re-pushed by the Secret post_save signal; these are the rest.
"""

from django.db.models import Q
from tables.models.graph_models import TelegramTriggerNode
from tables.models.webhook_models import (
    RealtimeChannel,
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


def push_changed_value(secret_id: int) -> None:
    """Register the Telegram webhooks and drop the realtime Twilio caches that use the secret.

    Telegram keeps a trigger's auth as its webhook's `secret_token` and posts to the bot
    the key belongs to, so the webhook is set again; a failure is logged, and the record
    `forget_telegram_registrations` cleared makes the next registration retry. The
    realtime service caches a Twilio channel's auth token, so its cache entry is dropped.
    Run after commit, after the trigger registry's re-push, so the webhook service already
    holds the new value when Telegram starts sending it.
    """
    # Deferred: both services import the secrets package, which imports this module.
    from tables.services.redis_service import RedisService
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
    channel_tokens = RealtimeChannel.objects.filter(
        twilio__auth_token_secret_id=secret_id
    ).values_list("token", flat=True)
    for token in channel_tokens:
        RedisService().publish_channel_invalidation(token)
