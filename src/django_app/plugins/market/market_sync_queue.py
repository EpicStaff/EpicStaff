"""Handing a market source's sync to the background worker, on the plugin market sync stream."""

import redis
from src.shared.redis_streams import (
    PLUGIN_MARKET_SYNC_REQUESTED_BY_FIELD,
    PLUGIN_MARKET_SYNC_SOURCE_ID_FIELD,
    PLUGIN_MARKET_SYNC_STREAM,
    PLUGIN_MARKET_SYNC_STREAM_MAXLEN,
)
from tables.services.redis_service import RedisService


def enqueue_market_sync(
    source_id: int, requested_by: int | None, redis_client: redis.Redis | None = None
) -> None:
    """Ask a django_app container to sync the source.

    Call it once the source is marked queued (`MarketSyncSchedule`), from
    `transaction.on_commit`: the worker claims only a source it finds queued.

    Args:
        requested_by: The id of the SuperAdmin who asked; None for the schedule.
    """
    fields = {PLUGIN_MARKET_SYNC_SOURCE_ID_FIELD: str(source_id)}
    if requested_by is not None:
        fields[PLUGIN_MARKET_SYNC_REQUESTED_BY_FIELD] = str(requested_by)
    client = redis_client if redis_client is not None else RedisService().redis_client
    client.xadd(
        PLUGIN_MARKET_SYNC_STREAM, fields, maxlen=PLUGIN_MARKET_SYNC_STREAM_MAXLEN, approximate=True
    )
