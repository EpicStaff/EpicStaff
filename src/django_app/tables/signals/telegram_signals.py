from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver
from loguru import logger

from tables.models.graph_models import TelegramTriggerNode
from tables.models.webhook_models import WebhookTriggerAuthKind
from tables.services.recycle_bin.restoring import is_restoring
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.signals.webhook_signals import cleanup_orphaned_auth_if_unclaimed


def _cleanup_orphaned_telegram_node_auth(trigger_id: int | None) -> None:
    cleanup_orphaned_auth_if_unclaimed(
        trigger_id,
        WebhookTriggerAuthKind.TELEGRAM,
        # all_objects: a binned node still claims the auth, so a restore can
        # register it again. Only a purge (post_delete) frees it.
        is_claimed=lambda: TelegramTriggerNode.all_objects.filter(
            webhook_trigger_id=trigger_id
        ).exists(),
    )


@receiver(pre_save, sender=TelegramTriggerNode)
def telegram_trigger_node_pre_save_handler(sender, instance: TelegramTriggerNode, **_):
    previous = None
    if instance.pk:
        previous = (
            TelegramTriggerNode.objects.filter(pk=instance.pk)
            .values_list("webhook_trigger_id", "telegram_bot_api_key_secret_id")
            .first()
        )
    (
        instance._previous_webhook_trigger_id,
        instance._previous_bot_api_key_secret_id,
    ) = previous or (None, None)


def _retire_webhook_after_commit(instance: TelegramTriggerNode) -> None:
    """Retire a binned or deleted node's bot webhook once the change has committed.

    After commit, so a rolled-back delete keeps the webhook, and a delete +
    recreate in one transaction (version restore, import replace) sees the
    recreated node still using the bot. Called before the orphaned-auth
    cleanup is queued, so it runs while the auth still exists.
    """
    TelegramTriggerService().retire_bot_webhook_after_commit(
        instance.webhook_trigger_id, instance.telegram_bot_api_key_secret_id, instance.pk
    )


def _register_node_after_commit(instance: TelegramTriggerNode) -> None:
    """Register the saved node's bot once the save has committed.

    After commit, so the calls to Telegram (seconds when it does not answer) hold no
    row locks, a rolled-back save registers nothing, and a failed query of the
    registration cannot break the transaction of the save.

    The node is read again then, and skipped when it is gone, binned, or saved with
    another trigger or bot key since: that save registers it itself.
    """
    node_id = instance.pk
    webhook_trigger_id = instance.webhook_trigger_id
    bot_api_key_secret_id = instance.telegram_bot_api_key_secret_id

    def register() -> None:
        node = TelegramTriggerNode.objects.filter(
            pk=node_id,
            webhook_trigger_id=webhook_trigger_id,
            telegram_bot_api_key_secret_id=bot_api_key_secret_id,
        ).first()
        if node is not None:
            TelegramTriggerService().register_and_log(node)

    # robust: a failed read must not turn an already-committed request into a 500.
    transaction.on_commit(register, robust=True)


@receiver(post_save, sender=TelegramTriggerNode)
def telegram_trigger_post_save_handler(sender, instance: TelegramTriggerNode, **kwargs):
    id_ = instance.pk
    logger.info("Triggered post_save signal for TelegramTriggerNode ID: {}", id_)

    if is_restoring(instance):
        # A restore only flips the soft-delete fields, so there's no old trigger to
        # clean up: registering is all that's left.
        _register_node_after_commit(instance)
        return

    if not instance.active:
        _retire_webhook_after_commit(instance)
        _cleanup_orphaned_telegram_node_auth(instance.webhook_trigger_id)
        logger.info(f"TelegramTriggerNode {id_} is soft-deleted, skipping registration")
        return

    old_trigger_id = getattr(instance, "_previous_webhook_trigger_id", None)
    new_trigger_id = instance.webhook_trigger_id
    old_bot_api_key_secret_id = getattr(instance, "_previous_bot_api_key_secret_id", None)
    if (old_trigger_id, old_bot_api_key_secret_id) != (
        new_trigger_id,
        instance.telegram_bot_api_key_secret_id,
    ):
        # Before registering: registration overwrites the auth's record of the
        # URL the old bot was registered at, which retiring compares against.
        TelegramTriggerService().retire_bot_webhook_after_commit(
            old_trigger_id, old_bot_api_key_secret_id, id_
        )
    if old_trigger_id is not None and old_trigger_id != new_trigger_id:
        _cleanup_orphaned_telegram_node_auth(old_trigger_id)

    _register_node_after_commit(instance)


@receiver(post_delete, sender=TelegramTriggerNode)
def telegram_trigger_post_delete_handler(sender, instance: TelegramTriggerNode, **kwargs):
    logger.info(f"Triggered post_delete signal for TelegramTriggerNode ID: {instance.pk}")
    if instance.active:
        # A binned node's webhook was retired when it was binned.
        _retire_webhook_after_commit(instance)
    _cleanup_orphaned_telegram_node_auth(instance.webhook_trigger_id)
