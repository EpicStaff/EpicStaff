"""Each incomplete-upload check request manager adds runs the check once, on its own stream.

Requests that piled up are served by one check, and every one is acknowledged even when the
check failed, so a failing check is not retried in a loop. The check and the daily
recycle-bin purge travel on separate streams: a check request never runs the purge, and a
purge request never runs the check.
"""

import fakeredis
import pytest
from src.shared.redis_streams import (
    INCOMPLETE_UPLOAD_CHECK_CONSUMER_GROUP,
    INCOMPLETE_UPLOAD_CHECK_REQUESTED_AT_FIELD,
    INCOMPLETE_UPLOAD_CHECK_STREAM,
    RECYCLE_BIN_PURGE_REQUESTED_AT_FIELD,
    RECYCLE_BIN_PURGE_STREAM,
)
from tables.services.recycle_bin.purge_request_consumer import RecycleBinPurgeRequestConsumer
from tables.services.recycle_bin.purge_service import PurgeService
from tables.services.storage_service import incomplete_upload_check_consumer as consumer_module
from tables.services.storage_service.incomplete_upload_check_consumer import (
    IncompleteUploadCheckRequestConsumer,
)
from utils.logger import logger

# The consumer closes stale database connections around each check.
pytestmark = pytest.mark.django_db


@pytest.fixture
def redis_client():
    client = fakeredis.FakeRedis(decode_responses=True)
    yield client
    client.close()


@pytest.fixture
def check_calls(monkeypatch):
    """Replaces the check itself (tested in test_incomplete_upload_quota.py) and records each run."""
    calls = []
    monkeypatch.setattr(consumer_module, "check_incomplete_uploads", lambda: calls.append(1))
    return calls


@pytest.fixture
def purge_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(PurgeService, "purge_expired", lambda *args, **kwargs: calls.append(1) or {})
    return calls


@pytest.fixture
def logged():
    records = []
    sink_id = logger.add(lambda message: records.append(message.record), level="INFO")
    yield records
    logger.remove(sink_id)


def _request_check(redis_client):
    redis_client.xadd(
        INCOMPLETE_UPLOAD_CHECK_STREAM,
        {INCOMPLETE_UPLOAD_CHECK_REQUESTED_AT_FIELD: "2026-01-01T03:05:00+00:00"},
    )


def _pending_count(redis_client) -> int:
    return redis_client.xpending(
        INCOMPLETE_UPLOAD_CHECK_STREAM, INCOMPLETE_UPLOAD_CHECK_CONSUMER_GROUP
    )["pending"]


def _consumer(redis_client, name="host-a") -> IncompleteUploadCheckRequestConsumer:
    consumer = IncompleteUploadCheckRequestConsumer(redis_client, name, sleep=lambda _seconds: None)
    consumer.start()
    return consumer


def test_one_request_runs_one_check_and_is_acknowledged(redis_client, check_calls):
    consumer = _consumer(redis_client)
    _request_check(redis_client)

    assert consumer.process_new(block_milliseconds=None) == 1
    assert len(check_calls) == 1
    assert _pending_count(redis_client) == 0


def test_a_backlog_of_requests_runs_one_check_and_acknowledges_all(redis_client, check_calls):
    consumer = _consumer(redis_client)
    for _ in range(3):
        _request_check(redis_client)

    assert consumer.process_new(block_milliseconds=None) == 3
    assert len(check_calls) == 1
    assert _pending_count(redis_client) == 0


def test_a_failing_check_is_logged_and_its_requests_are_still_acknowledged(
    redis_client, monkeypatch, logged
):
    def failing_check():
        raise RuntimeError("storage is down")

    monkeypatch.setattr(consumer_module, "check_incomplete_uploads", failing_check)
    consumer = _consumer(redis_client)
    _request_check(redis_client)

    consumer.process_new(block_milliseconds=None)

    assert _pending_count(redis_client) == 0
    assert any(
        record["level"].name == "ERROR" and "check failed" in record["message"]
        for record in logged
    )
    assert consumer.process_new(block_milliseconds=None) == 0


def test_two_consumers_in_one_group_run_one_check_for_one_request(redis_client, check_calls):
    first = _consumer(redis_client, name="host-a")
    second = _consumer(redis_client, name="host-b")
    _request_check(redis_client)

    handled = first.process_new(block_milliseconds=None) + second.process_new(
        block_milliseconds=None
    )

    assert handled == 1
    assert len(check_calls) == 1


def test_a_check_request_never_runs_the_purge(redis_client, check_calls, purge_calls):
    purge_consumer = RecycleBinPurgeRequestConsumer(redis_client, "host-a")
    purge_consumer.start()
    _request_check(redis_client)

    assert purge_consumer.process_new(block_milliseconds=None) == 0
    assert purge_calls == []


def test_a_purge_request_never_runs_the_check(redis_client, check_calls):
    consumer = _consumer(redis_client)
    redis_client.xadd(
        RECYCLE_BIN_PURGE_STREAM, {RECYCLE_BIN_PURGE_REQUESTED_AT_FIELD: "2026-01-01T03:00:00+00:00"}
    )

    assert consumer.process_new(block_milliseconds=None) == 0
    assert check_calls == []
