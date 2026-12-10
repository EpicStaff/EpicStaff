"""What a restore does besides bringing the batch back: free a taken or unproven
unique value before it, reconnect an outside service after it."""

import uuid

from tables.models import WebhookTrigger
from tables.models.graph_models import TelegramTriggerNode
from utils.logger import logger


def end_old_url_unless_still_its_own(trigger: WebhookTrigger, batch: uuid.UUID) -> None:
    """Bring a legacy trigger back without its old one-segment URL when it would be ambiguous.

    /webhooks/<path> names no trigger id, so one live legacy trigger at most may
    hold a path (unique_live_legacy_webhook_path). A restore never takes that URL from
    a live trigger: the restored one loses its flag instead of failing. A restore that
    renamed the path (its organization took the path meanwhile) ends the old URL too,
    as a rename through the API does.

    Runs after the restore picked the path, which it writes with a queryset update, so
    `trigger.path` is still the path the trigger was binned with.
    """
    if not trigger.legacy_path_route:
        return
    restored_path = (
        WebhookTrigger.all_objects.filter(pk=trigger.pk).values_list("path", flat=True).get()
    )
    if (
        restored_path == trigger.path
        and not WebhookTrigger.objects.filter(path=restored_path, legacy_path_route=True).exists()
    ):
        return
    logger.info(
        "Restoring webhook trigger {trigger_id} without its old URL: the path was renamed "
        "or a live trigger answers on it",
        trigger_id=trigger.pk,
    )
    WebhookTrigger.all_objects.filter(pk=trigger.pk).update(legacy_path_route=False)


def register_telegram_bots(trigger: WebhookTrigger) -> None:
    """Register the Telegram bots of the trigger's live flows again.

    Their nodes kept the link while the trigger was binned, so the restore
    doesn't save them, and their post_save registration never runs.
    Runs after commit, after the trigger's own re-registration.
    """
    from tables.services.telegram_trigger_service import TelegramTriggerService

    service = TelegramTriggerService()
    for node in TelegramTriggerNode.objects.filter(
        webhook_trigger_id=trigger.pk, graph__active=True
    ):
        service.register_and_log(node)
