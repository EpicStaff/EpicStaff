"""Periodic tick for django_app's plugin market sync.

``request_plugin_market_sync_tick`` is scheduler-agnostic: it takes its Redis service as an
argument and knows nothing about APScheduler, so a Celery task or beat entry can call it
directly. ``PluginMarketSyncTickService`` is only the APScheduler wiring around it.
"""

from datetime import UTC, datetime, timedelta, tzinfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from helpers.logger import logger
from src.shared.redis_streams import (
    PLUGIN_MARKET_SYNC_STREAM,
    PLUGIN_MARKET_SYNC_STREAM_MAXLEN,
    PLUGIN_MARKET_SYNC_TICK_REQUESTED_AT_FIELD,
)

from services.redis_service import RedisService

# Only the resolution of the schedule: each source says when it is due (its `next_sync_at`,
# set from PLUGINS_MARKET_SYNC_INTERVAL_MINUTES, which only django_app reads).
PLUGIN_MARKET_SYNC_TICK_INTERVAL = timedelta(minutes=5)


async def request_plugin_market_sync_tick(redis_service: RedisService) -> None:
    """Add one tick to the plugin market sync Redis stream.

    Manager has no ORM and no network access to markets, so it only ticks; one django_app
    consumer reads the tick through a consumer group, queues the market sources that are due
    and recovers syncs that stopped, so a tick is handled once per deployment however many
    django_app containers there are. Safe to call any number of times: a source already queued
    or syncing is not queued again, and the stream is capped.

    Raises whatever the Redis call raises, so a caller with retries (a Celery task) can retry;
    ``PluginMarketSyncTickService`` logs the error instead to keep its scheduler running.
    """
    await redis_service.async_stream_add(
        PLUGIN_MARKET_SYNC_STREAM,
        {PLUGIN_MARKET_SYNC_TICK_REQUESTED_AT_FIELD: datetime.now(UTC).isoformat()},
        maxlen=PLUGIN_MARKET_SYNC_STREAM_MAXLEN,
    )
    logger.info("PluginMarketSyncTick: tick requested")


class PluginMarketSyncTickService:
    """Call ``request_plugin_market_sync_tick`` on a fixed interval with APScheduler."""

    def __init__(
        self,
        redis_service: RedisService,
        timezone: tzinfo,
        interval: timedelta = PLUGIN_MARKET_SYNC_TICK_INTERVAL,
    ):
        self.redis_service = redis_service
        self.scheduler = AsyncIOScheduler(timezone=timezone)
        self._trigger = IntervalTrigger(seconds=interval.total_seconds(), timezone=timezone)

    async def start(self) -> None:
        """Schedule the periodic tick; nothing is requested until the first fire."""
        self.scheduler.add_job(
            func=self._request_tick_logging_errors,
            trigger=self._trigger,
            id="plugin_market_sync_tick",
            name="PluginMarketSyncTick",
            replace_existing=True,
            max_instances=1,
            # A fire delayed past this is dropped; the next interval ticks anyway.
            misfire_grace_time=120,
            coalesce=True,
        )
        self.scheduler.start()
        logger.info("PluginMarketSyncTickService scheduled (every {}).", self._trigger.interval)

    async def _request_tick_logging_errors(self) -> None:
        # APScheduler would catch the error too, but log it through stdlib logging, which
        # bypasses loguru; log it here instead. The next fire retries.
        try:
            await request_plugin_market_sync_tick(self.redis_service)
        except Exception:
            logger.exception("PluginMarketSyncTick: failed to request a tick")

    def stop(self) -> None:
        """Stop the scheduler without waiting for a running job."""
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
