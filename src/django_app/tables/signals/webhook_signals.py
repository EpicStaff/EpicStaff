from collections.abc import Callable

from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save
from django.dispatch import receiver
from loguru import logger

from tables.models.graph_models import WebhookTriggerNode
from tables.models.secret_models import Secret
from tables.models.webhook_models import (
    RealtimeChannel,
    TwilioChannel,
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.services.redis_service import RedisService
from tables.services.webhook_trigger_service import WebhookTriggerService


def _re_register_webhooks(sender, instance) -> None:
    WebhookTriggerService().register_webhooks_after_commit(f"{sender.__name__} ID: {instance.pk}")


@receiver(post_save, sender=WebhookTrigger)
def webhook_trigger_post_save_handler(sender, instance: WebhookTrigger, **_):
    """Every saved setting of a trigger is in the config set the webhook service serves.

    Binning and restoring save the trigger too, so a binned trigger drops out of the
    set and a restored one comes back.
    """
    _re_register_webhooks(sender, instance)


@receiver(post_delete, sender=WebhookTrigger)
def webhook_trigger_post_delete_handler(sender, instance: WebhookTrigger, **_):
    """A hard-deleted trigger must not stay served by the webhook service.

    The live case is organization deletion's cascade. A purge only removes triggers
    that are already binned, which the config set no longer holds.
    """
    _re_register_webhooks(sender, instance)


@receiver(post_save, sender=WebhookTriggerAuth)
def webhook_trigger_auth_post_save_handler(sender, instance: WebhookTriggerAuth, **_):
    """`WebhookTriggerService.set_webhook_trigger_auth` (webhook-kind, via the
    API) and `TelegramTriggerService.register_telegram_trigger`
    (telegram-kind) both persist this row directly via the ORM -- no re-push
    to the `webhook` service on their own -- so a freshly set/rotated
    credential never reaches the webhook service's trigger registry
    state until something unrelated happens to trigger one.
    `register_webhooks()` rebuilds the full config from scratch on every
    call, so firing this unconditionally is safe.
    """
    _re_register_webhooks(sender, instance)


@receiver(post_delete, sender=WebhookTriggerAuth)
def webhook_trigger_auth_post_delete_handler(sender, instance: WebhookTriggerAuth, **_):
    """Symmetric to the post_save handler above -- a removed credential (e.g.
    cascading delete of its parent `WebhookTrigger`) must not stay live in
    the `webhook` service's registry after the DB row is gone.
    """
    _re_register_webhooks(sender, instance)


@receiver(pre_save, sender=WebhookTriggerNode)
def webhook_trigger_node_pre_save_handler(sender, instance: WebhookTriggerNode, **_):
    if instance.pk:
        instance._previous_webhook_trigger_id = (
            WebhookTriggerNode.objects.filter(pk=instance.pk)
            .values_list("webhook_trigger_id", flat=True)
            .first()
        )
    else:
        instance._previous_webhook_trigger_id = None


@receiver(post_save, sender=WebhookTriggerNode)
def webhook_trigger_node_post_save_handler(
    sender, instance: WebhookTriggerNode, created: bool = False, **_
):

    _re_register_webhooks(sender, instance)

    old_trigger_id = getattr(instance, "_previous_webhook_trigger_id", None)
    new_trigger_id = instance.webhook_trigger_id
    if old_trigger_id is not None and old_trigger_id != new_trigger_id:
        _cleanup_orphaned_webhook_node_auth(old_trigger_id)


@receiver(post_delete, sender=WebhookTriggerNode)
def webhook_trigger_node_post_delete_handler(sender, instance: WebhookTriggerNode, **_):
    """Symmetric to the post_save handler above: detaching (deleting) a
    `WebhookTriggerNode` must also re-push so its credentials don't stay live
    in the `webhook` service's registry after the DB row is gone.
    """
    _re_register_webhooks(sender, instance)

    _cleanup_orphaned_webhook_node_auth(instance.webhook_trigger_id)


def cleanup_orphaned_auth_if_unclaimed(
    trigger_id: int | None, kind: str, is_claimed: Callable[[], bool]
) -> None:
    """Delete the trigger's `kind` auth after commit unless something claims the trigger.

    Deferred to commit, and the claim re-checked then, so a delete + recreate in one
    transaction (version restore, import replace) keeps the credentials the
    recreated node re-attaches to. A rolled-back transaction deletes nothing.
    """
    if trigger_id is None:
        return

    def delete_if_unclaimed() -> None:
        if not is_claimed():
            WebhookTriggerAuth.objects.filter(trigger_id=trigger_id, kind=kind).delete()

    # robust: a failed cleanup must not turn an already-committed request into a 500.
    transaction.on_commit(delete_if_unclaimed, robust=True)


def _cleanup_orphaned_twilio_auth(trigger_id: int | None) -> None:
    cleanup_orphaned_auth_if_unclaimed(
        trigger_id,
        WebhookTriggerAuthKind.TWILIO,
        # all_objects: a binned channel still claims the auth; its restore needs it.
        is_claimed=lambda: TwilioChannel.all_objects.filter(webhook_trigger_id=trigger_id).exists(),
    )


def _cleanup_orphaned_webhook_node_auth(trigger_id: int | None) -> None:
    cleanup_orphaned_auth_if_unclaimed(
        trigger_id,
        WebhookTriggerAuthKind.WEBHOOK,
        # all_objects: a binned node still claims the auth (see the telegram one).
        is_claimed=lambda: WebhookTriggerNode.all_objects.filter(
            webhook_trigger_id=trigger_id
        ).exists(),
    )


@receiver(pre_save, sender=TwilioChannel)
def twilio_channel_pre_save_handler(sender, instance: TwilioChannel, **_):
    if instance.pk:
        instance._previous_webhook_trigger_id = (
            TwilioChannel.objects.filter(pk=instance.pk)
            .values_list("webhook_trigger_id", flat=True)
            .first()
        )
    else:
        instance._previous_webhook_trigger_id = None


@receiver(post_save, sender=TwilioChannel)
def twilio_channel_post_save_handler(sender, instance: TwilioChannel, **_):
    # Binning saves the row too: nothing to sync for a channel in the recycle bin.
    # Its restore saves it again as active, which syncs the auth below.
    if not instance.active:
        return
    old_trigger_id = getattr(instance, "_previous_webhook_trigger_id", None)
    new_trigger_id = instance.webhook_trigger_id
    if old_trigger_id is not None and old_trigger_id != new_trigger_id:
        _cleanup_orphaned_twilio_auth(old_trigger_id)

    trigger = instance.webhook_trigger
    # A forward FK reads binned rows too: a trigger in the recycle bin gets no auth.
    if trigger is None or not trigger.active:
        return

    existing = getattr(trigger, "auth", None)
    if existing is not None and existing.kind != WebhookTriggerAuthKind.TWILIO:
        logger.error(
            f"Cannot sync Twilio auth onto trigger {trigger.pk}: its auth is "
            f"already configured for kind='{existing.kind}'."
        )
        return

    WebhookTriggerAuth.objects.update_or_create(
        trigger=trigger,
        defaults={
            "kind": WebhookTriggerAuthKind.TWILIO,
            "secret_id": instance.auth_token_secret_id,
        },
    )


@receiver(post_delete, sender=TwilioChannel)
def twilio_channel_post_delete_handler(sender, instance: TwilioChannel, **_):
    trigger_id = instance.webhook_trigger_id
    _cleanup_orphaned_twilio_auth(trigger_id)


def _invalidate_realtime_channel_cache(token) -> None:
    """Publish a cache-invalidation event for `token` so `realtime`'s per-channel config cache stops serving a changed or removed RealtimeChannel."""

    RedisService().publish_channel_invalidation(token)


@receiver(post_save, sender=RealtimeChannel)
def realtime_channel_post_save_handler(sender, instance: RealtimeChannel, **_):
    """Invalidate the realtime service's cached channel config after every RealtimeChannel save, including cascaded ones."""
    token = instance.token
    transaction.on_commit(lambda: _invalidate_realtime_channel_cache(token))


@receiver(post_delete, sender=RealtimeChannel)
def realtime_channel_post_delete_handler(sender, instance: RealtimeChannel, **_):
    """Invalidate the realtime service's cached channel config after every RealtimeChannel delete, including cascaded ones."""
    token = instance.token
    transaction.on_commit(lambda: _invalidate_realtime_channel_cache(token))


def _secret_feeds_triggers(secret_id: int) -> bool:
    """A trigger's auth uses the secret: the webhook service's registry holds its value."""
    return WebhookTriggerAuth.all_objects.filter(secret_id=secret_id).exists()


@receiver(post_save, sender=Secret)
def secret_post_save_handler(sender, instance: Secret, created: bool = False, **_):
    """A save after the first is a bin, a restore or a value change.

    Its triggers keep the link in each case, so re-push the registry: a binned
    secret drops out of it, a restored or changed one comes back with its value.
    SecretService.change_value reaches the other integrations after this re-push.
    """
    if created or not _secret_feeds_triggers(instance.pk):
        return
    _re_register_webhooks(sender, instance)


@receiver(pre_delete, sender=Secret)
def secret_pre_delete_handler(sender, instance: Secret, **_):
    # Checked before the purge, while the links still point at the secret.
    instance._feeds_triggers = _secret_feeds_triggers(instance.pk)


@receiver(post_delete, sender=Secret)
def secret_post_delete_handler(sender, instance: Secret, **_):
    if not getattr(instance, "_feeds_triggers", False):
        return
    _re_register_webhooks(sender, instance)
