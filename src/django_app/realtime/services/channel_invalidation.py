"""Keep the `realtime` service's channel cache in step with the channels stored here.

The `realtime` service caches each channel's `RealtimeChannelViewSet.lookup_by_token`
response, Twilio settings included, for 60 seconds (`_CHANNEL_TTL`). Every save or delete
of a channel or its Twilio settings tells it to drop that entry, so a channel switched
off, binned or deleted stops answering calls at once instead of up to a minute later.
"""

import json

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from tables.services.redis_service import RedisService
from utils.logger import logger

from realtime.models import RealtimeChannel, TwilioChannel


def publish_channel_invalidation(token) -> None:
    """Tell the `realtime` service to drop its cached config of the channel with `token`."""
    message = json.dumps({"token": str(token)})
    RedisService().redis_client.publish(settings.REALTIME_CHANNELS_INVALIDATE_CHANNEL, message)
    logger.info(
        "Sent channel invalidation to {}: token={}.",
        settings.REALTIME_CHANNELS_INVALIDATE_CHANNEL,
        token,
    )


def invalidate_channels_using_secret(secret_id: int) -> None:
    """Drop the cached config of every channel whose Twilio auth token is the secret.

    The `realtime` service caches a channel's auth token with it, so a changed value
    would otherwise be used only once the entry expires. Registered as a secret
    value-change listener.
    """
    channel_tokens = RealtimeChannel.objects.filter(
        twilio__auth_token_secret_id=secret_id
    ).values_list("token", flat=True)
    for token in channel_tokens:
        publish_channel_invalidation(token)


@receiver(post_save, sender=RealtimeChannel)
def realtime_channel_post_save_handler(sender, instance: RealtimeChannel, **_):
    """Invalidate the realtime service's cached channel config after every RealtimeChannel save, including cascaded ones."""
    token = instance.token
    transaction.on_commit(lambda: publish_channel_invalidation(token))


@receiver(post_delete, sender=RealtimeChannel)
def realtime_channel_post_delete_handler(sender, instance: RealtimeChannel, **_):
    """Invalidate the realtime service's cached channel config after every RealtimeChannel delete, including cascaded ones."""
    token = instance.token
    transaction.on_commit(lambda: publish_channel_invalidation(token))


@receiver(post_save, sender=TwilioChannel)
def twilio_channel_post_save_handler(sender, instance: TwilioChannel, **_):
    """Realtime caches a channel's Twilio settings with the channel: drop that entry too.

    Runs for a binned row as well; dropping a cache entry is harmless.
    """
    token = instance.channel.token
    transaction.on_commit(lambda: publish_channel_invalidation(token))


@receiver(post_delete, sender=TwilioChannel)
def twilio_channel_post_delete_handler(sender, instance: TwilioChannel, **_):
    """Drop the cached Twilio settings (incl. the auth token) when the row is hard-deleted.

    A cascade from the parent channel publishes twice (here and in the parent's own
    handler); dropping a cache entry twice is harmless.
    """
    token = instance.channel.token
    transaction.on_commit(lambda: publish_channel_invalidation(token))
