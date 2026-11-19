"""Runs market source syncs and schedule ticks from the plugin market sync stream.

Each entry is a tick from manager (queue the sources that are due) or one source to sync.
Entries are served one at a time and acknowledged one at a time, whatever happened, so one
source that fails never holds back the others.
"""

from django.db import close_old_connections
from src.shared.redis_streams import (
    PLUGIN_MARKET_SYNC_CONSUMER_GROUP,
    PLUGIN_MARKET_SYNC_REQUESTED_BY_FIELD,
    PLUGIN_MARKET_SYNC_SOURCE_ID_FIELD,
    PLUGIN_MARKET_SYNC_STREAM,
    PLUGIN_MARKET_SYNC_TICK_REQUESTED_AT_FIELD,
)
from tables.services.stream_request_consumer import StreamRequestConsumer
from utils.logger import logger

from plugins.market.market_sync_job import MarketSyncJob
from plugins.market.market_sync_schedule import MarketSyncSchedule


class MarketSyncConsumer(StreamRequestConsumer):
    """Serves the plugin market sync stream through its consumer group."""

    stream = PLUGIN_MARKET_SYNC_STREAM
    group = PLUGIN_MARKET_SYNC_CONSUMER_GROUP
    description = "Plugin market sync consumer"
    # A sync can take minutes; a batch read here would hold the rest of it pending behind that
    # sync instead of letting another container take it.
    read_count = 1

    def __init__(
        self,
        *args,
        job: MarketSyncJob | None = None,
        schedule: MarketSyncSchedule | None = None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self._job = job
        self._schedule = schedule

    def _handle(self, entries: list) -> None:
        for entry_id, fields in entries:
            try:
                close_old_connections()
                self._serve(fields or {})
            except Exception:
                logger.exception("Plugin market sync entry {} failed", entry_id)
            finally:
                self._acknowledge([entry_id])

    def _serve(self, fields: dict) -> None:
        if PLUGIN_MARKET_SYNC_SOURCE_ID_FIELD in fields:
            requested_by = fields.get(PLUGIN_MARKET_SYNC_REQUESTED_BY_FIELD)
            job = self._job if self._job is not None else MarketSyncJob()
            job.run(
                int(fields[PLUGIN_MARKET_SYNC_SOURCE_ID_FIELD]),
                requested_by=int(requested_by) if requested_by is not None else None,
            )
        elif PLUGIN_MARKET_SYNC_TICK_REQUESTED_AT_FIELD in fields:
            schedule = self._schedule if self._schedule is not None else MarketSyncSchedule()
            tick = schedule.queue_due()
            if tick.queued or tick.requeued or tick.released:
                logger.info(
                    "Market sync tick: {} sources queued, {} lost entries added again, {} "
                    "stopped syncs released",
                    tick.queued,
                    tick.requeued,
                    tick.released,
                )
        else:
            logger.warning("Plugin market sync entry without a source or a tick: {}", fields)
