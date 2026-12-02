"""Manager asks django for the incomplete-upload check every five minutes, on a stream of its own.

The requests never land on the recycle-bin purge stream: that stream is capped, and a check
every five minutes would push the daily purge request out of it before it is read.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from fakeredis import FakeAsyncRedis

from helpers.logger import logger
from services.incomplete_upload_check_service import (
    IncompleteUploadCheckService,
    request_incomplete_upload_check,
)
from services.redis_service import RedisService
from src.shared.redis_streams import (
    INCOMPLETE_UPLOAD_CHECK_REQUESTED_AT_FIELD,
    INCOMPLETE_UPLOAD_CHECK_STREAM,
    INCOMPLETE_UPLOAD_CHECK_STREAM_MAXLEN,
    RECYCLE_BIN_PURGE_STREAM,
)

TIMEZONE = ZoneInfo("Europe/Kyiv")


@pytest_asyncio.fixture
async def redis_service():
    service = RedisService(host="unused", port=0)
    service.aioredis_client = FakeAsyncRedis(decode_responses=True)
    yield service
    await service.aioredis_client.aclose()


@pytest_asyncio.fixture
async def check_service(redis_service):
    service = IncompleteUploadCheckService(redis_service=redis_service, timezone=TIMEZONE)
    yield service
    service.stop()


@pytest.mark.asyncio
async def test_a_request_adds_one_entry_with_a_timestamp_to_its_own_stream(redis_service):
    await request_incomplete_upload_check(redis_service)

    entries = await redis_service.aioredis_client.xrange(INCOMPLETE_UPLOAD_CHECK_STREAM)
    assert len(entries) == 1
    fields = entries[0][1]
    assert set(fields) == {INCOMPLETE_UPLOAD_CHECK_REQUESTED_AT_FIELD}
    requested_at = datetime.fromisoformat(fields[INCOMPLETE_UPLOAD_CHECK_REQUESTED_AT_FIELD])
    assert abs(datetime.now(UTC) - requested_at) < timedelta(minutes=1)
    assert await redis_service.aioredis_client.xlen(RECYCLE_BIN_PURGE_STREAM) == 0


@pytest.mark.asyncio
async def test_repeated_requests_keep_the_stream_bounded(redis_service):
    for _ in range(INCOMPLETE_UPLOAD_CHECK_STREAM_MAXLEN * 3):
        await request_incomplete_upload_check(redis_service)

    length = await redis_service.aioredis_client.xlen(INCOMPLETE_UPLOAD_CHECK_STREAM)
    assert length <= INCOMPLETE_UPLOAD_CHECK_STREAM_MAXLEN * 2


@pytest.mark.asyncio
async def test_the_job_fires_every_five_minutes(check_service):
    await check_service.start()

    job = check_service.scheduler.get_job("incomplete_upload_check")
    first_fire = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
    second_fire = job.trigger.get_next_fire_time(first_fire, first_fire + timedelta(seconds=1))
    assert second_fire - first_fire == timedelta(minutes=5)


@pytest.mark.asyncio
async def test_missed_fires_are_coalesced_never_overlap_and_expire_after_one_interval(
    check_service,
):
    await check_service.start()

    job = check_service.scheduler.get_job("incomplete_upload_check")
    assert (job.coalesce, job.max_instances) == (True, 1)
    assert job.misfire_grace_time == 300


@pytest.mark.asyncio
async def test_start_does_not_request_a_check_immediately(check_service, redis_service):
    await check_service.start()

    assert await redis_service.aioredis_client.xlen(INCOMPLETE_UPLOAD_CHECK_STREAM) == 0


@pytest.mark.asyncio
async def test_the_scheduled_job_requests_a_check_when_run(check_service, redis_service):
    await check_service.start()

    job = check_service.scheduler.get_job("incomplete_upload_check")
    await job.func(*job.args, **job.kwargs)

    assert await redis_service.aioredis_client.xlen(INCOMPLETE_UPLOAD_CHECK_STREAM) == 1


@pytest.mark.asyncio
async def test_the_scheduled_job_logs_a_failing_request_and_does_not_raise(
    check_service, redis_service, monkeypatch
):
    async def failing_xadd(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(redis_service.aioredis_client, "xadd", failing_xadd)
    await check_service.start()
    job = check_service.scheduler.get_job("incomplete_upload_check")

    messages = []
    sink_id = logger.add(messages.append, level="ERROR")
    try:
        await job.func(*job.args, **job.kwargs)
    finally:
        logger.remove(sink_id)

    assert any("redis is down" in str(message) for message in messages)
