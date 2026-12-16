import asyncio
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from fakeredis import FakeAsyncRedis

from helpers.logger import logger
from services.plugin_market_sync_tick_service import (
    PluginMarketSyncTickService,
    request_plugin_market_sync_tick,
)
from services.redis_service import RedisService
from src.shared.redis_streams import (
    PLUGIN_MARKET_SYNC_STREAM,
    PLUGIN_MARKET_SYNC_TICK_REQUESTED_AT_FIELD,
)

TIMEZONE = ZoneInfo("Europe/Kyiv")


@pytest_asyncio.fixture
async def redis_service():
    service = RedisService(host="unused", port=0)
    service.aioredis_client = FakeAsyncRedis(decode_responses=True)
    yield service
    await service.aioredis_client.aclose()


@pytest_asyncio.fixture
async def tick_service(redis_service):
    service = PluginMarketSyncTickService(redis_service=redis_service, timezone=TIMEZONE)
    yield service
    service.stop()


# The request on its own, as any scheduler (APScheduler today, Celery beat later) calls it.


@pytest.mark.asyncio
async def test_request_adds_exactly_one_tick_entry_with_timestamp(redis_service):
    await request_plugin_market_sync_tick(redis_service)

    entries = await redis_service.aioredis_client.xrange("plugin_market.sync_requests")
    assert len(entries) == 1
    fields = entries[0][1]
    assert set(fields) == {"tick_requested_at"}
    requested_at = datetime.fromisoformat(fields[PLUGIN_MARKET_SYNC_TICK_REQUESTED_AT_FIELD])
    assert abs(datetime.now(UTC) - requested_at) < timedelta(minutes=1)


@pytest.mark.asyncio
async def test_repeated_requests_keep_the_stream_bounded(redis_service, monkeypatch):
    # A small cap keeps the test fast; approximate trimming still has to hold the stream near it.
    stream_cap = 100
    monkeypatch.setattr(
        "services.plugin_market_sync_tick_service.PLUGIN_MARKET_SYNC_STREAM_MAXLEN", stream_cap
    )
    for _ in range(stream_cap * 3):
        await request_plugin_market_sync_tick(redis_service)

    length = await redis_service.aioredis_client.xlen(PLUGIN_MARKET_SYNC_STREAM)
    assert length <= stream_cap * 2


@pytest.mark.asyncio
async def test_redis_error_propagates_so_the_caller_can_retry(redis_service, monkeypatch):
    async def failing_xadd(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(redis_service.aioredis_client, "xadd", failing_xadd)

    with pytest.raises(ConnectionError, match="redis is down"):
        await request_plugin_market_sync_tick(redis_service)


# The APScheduler wiring.


@pytest.mark.asyncio
async def test_job_fires_every_five_minutes(tick_service):
    await tick_service.start()

    job = tick_service.scheduler.get_job("plugin_market_sync_tick")
    first_fire = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
    second_fire = job.trigger.get_next_fire_time(first_fire, first_fire + timedelta(seconds=1))
    assert second_fire - first_fire == timedelta(minutes=5)


@pytest.mark.asyncio
async def test_job_options_coalesce_and_never_overlap(tick_service):
    await tick_service.start()

    jobs = tick_service.scheduler.get_jobs()
    assert len(jobs) == 1
    job = jobs[0]
    assert (job.id, job.name) == ("plugin_market_sync_tick", "PluginMarketSyncTick")
    assert (job.coalesce, job.max_instances) == (True, 1)
    assert job.misfire_grace_time == 120


@pytest.mark.asyncio
async def test_start_does_not_tick_immediately(tick_service, redis_service):
    await tick_service.start()

    assert await redis_service.aioredis_client.xlen(PLUGIN_MARKET_SYNC_STREAM) == 0


@pytest.mark.asyncio
async def test_scheduled_job_requests_a_tick_when_run(tick_service, redis_service):
    await tick_service.start()

    job = tick_service.scheduler.get_job("plugin_market_sync_tick")
    await job.func(*job.args, **job.kwargs)

    entries = await redis_service.aioredis_client.xrange(PLUGIN_MARKET_SYNC_STREAM)
    assert len(entries) == 1
    assert PLUGIN_MARKET_SYNC_TICK_REQUESTED_AT_FIELD in entries[0][1]


@pytest.mark.asyncio
async def test_scheduled_job_logs_a_failing_request_and_does_not_raise(
    tick_service, redis_service, monkeypatch
):
    async def failing_xadd(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(redis_service.aioredis_client, "xadd", failing_xadd)
    await tick_service.start()
    job = tick_service.scheduler.get_job("plugin_market_sync_tick")

    messages = []
    sink_id = logger.add(messages.append, level="ERROR")
    try:
        await job.func(*job.args, **job.kwargs)
    finally:
        logger.remove(sink_id)

    assert any("redis is down" in str(message) for message in messages)


@pytest.mark.asyncio
async def test_stop_shuts_the_scheduler_down(tick_service):
    await tick_service.start()

    tick_service.stop()
    # AsyncIOScheduler runs shutdown on the event loop, so let the loop take one turn.
    await asyncio.sleep(0)

    assert not tick_service.scheduler.running
