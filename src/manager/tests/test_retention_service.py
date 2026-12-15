import asyncio
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from apscheduler.triggers.cron import CronTrigger
from helpers.logger import logger

from repositories.retention_repository import OrgRetentionRow, RetentionInterruptedError
from services.retention_service import RetentionService
from src.shared.retention import DataType, RetentionPolicy, RetentionRule

NOW = datetime(2026, 10, 20, 3, 30, tzinfo=UTC)
THIRTY_DAYS_AGO = datetime(2026, 9, 20, 3, 30, tzinfo=UTC)
NINETY_DAYS_AGO = datetime(2026, 7, 22, 3, 30, tzinfo=UTC)
ONE_HUNDRED_EIGHTY_DAYS_AGO = datetime(2026, 4, 23, 3, 30, tzinfo=UTC)


class FakeRetentionRepository:
    """In-memory stand-in: records each purge and returns or raises what the test configured."""

    def __init__(
        self, orgs, deleted_by_org=None, errors_by_org=None, list_error=None, get_error=None
    ):
        self.orgs = orgs
        self.get_error = get_error
        self.deleted_by_org = deleted_by_org or {}
        self.errors_by_org = errors_by_org or {}
        self.list_error = list_error
        self.calls: list[tuple[int | None, datetime]] = []

    async def list_org_retention(self):
        if self.list_error:
            raise self.list_error
        return self.orgs

    async def get_org_retention(self, org_id):
        if self.get_error and org_id in self.get_error:
            raise self.get_error[org_id]
        return next((row for row in self.orgs if row.org_id == org_id), None)

    async def delete_expired_sessions(self, org_id, cutoff, batch_size=200):
        self.calls.append((org_id, cutoff))
        if org_id in self.errors_by_org:
            raise self.errors_by_org[org_id]
        return self.deleted_by_org.get(org_id, 0)


class FakeChatClient:
    def __init__(self, deleted_by_org=None, errors_by_org=None):
        self.deleted_by_org = deleted_by_org or {}
        self.errors_by_org = errors_by_org or {}
        self.calls: list[tuple[int, datetime]] = []

    async def purge(self, org_id, older_than):
        self.calls.append((org_id, older_than))
        if org_id in self.errors_by_org:
            raise self.errors_by_org[org_id]
        return self.deleted_by_org.get(org_id, 0)


def _interrupted(deleted: int, cause: Exception) -> RetentionInterruptedError:
    try:
        raise RetentionInterruptedError(deleted) from cause
    except RetentionInterruptedError as error:
        return error


def _policy(
    sessions_default=30, sessions_max=None, conversations_default=180, conversations_max=None
):
    return RetentionPolicy(
        rules={
            DataType.SESSIONS: RetentionRule(sessions_default, sessions_max),
            DataType.CONVERSATIONS: RetentionRule(conversations_default, conversations_max),
            DataType.AUDIT: RetentionRule(0, None),
        }
    )


def _org(org_id, sessions_days=None, conversations_days=None, timezone=None):
    return OrgRetentionRow(
        org_id=org_id,
        sessions_days=sessions_days,
        conversations_days=conversations_days,
        timezone=timezone,
    )


def _service(repository, chat_client=None, policy=None, now=NOW):
    return RetentionService(
        repository=repository,
        chat_client=chat_client,
        policy=policy or _policy(),
        timezone=ZoneInfo("UTC"),
        clock=lambda: now,
    )


async def _run(service):
    """One night's purge for the organizations due at the service's clock."""
    await service.check()
    return await service.drain()


def _utc(*args):
    return datetime(*args, tzinfo=UTC)


@pytest.fixture
def log_messages():
    messages: list[str] = []
    handler_id = logger.add(lambda message: messages.append(message.record["message"]))
    yield messages
    logger.remove(handler_id)


@pytest.mark.asyncio
async def test_uses_org_override_and_default():
    repository = FakeRetentionRepository(
        orgs=[
            _org(1),
            _org(org_id=2, sessions_days=90, conversations_days=None),
            _org(org_id=3, sessions_days=0, conversations_days=None),
        ]
    )

    await _run(_service(repository))

    assert repository.calls == [(1, THIRTY_DAYS_AGO), (2, NINETY_DAYS_AGO), (None, THIRTY_DAYS_AGO)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("org_days", "expected_cutoff"),
    [
        (365, NINETY_DAYS_AGO),
        (0, NINETY_DAYS_AGO),
        (90, NINETY_DAYS_AGO),
        (30, THIRTY_DAYS_AGO),
        (None, THIRTY_DAYS_AGO),
    ],
)
async def test_effective_value_clamped_by_cap(org_days, expected_cutoff):
    repository = FakeRetentionRepository(
        orgs=[_org(org_id=7, sessions_days=org_days, conversations_days=None)]
    )

    await _run(_service(repository, policy=_policy(sessions_default=30, sessions_max=90)))

    assert repository.calls[0] == (7, expected_cutoff)


@pytest.mark.asyncio
async def test_operator_default_of_zero_deletes_nothing():
    repository = FakeRetentionRepository(
        orgs=[_org(1)]
    )
    chat_client = FakeChatClient()

    result = await _run(
        _service(repository, chat_client, _policy(sessions_default=0, conversations_default=0))
    )

    assert repository.calls == []
    assert chat_client.calls == []
    assert result == {"sessions": 0, "conversations": 0}


@pytest.mark.asyncio
async def test_calls_chat_only_when_enabled():
    orgs = [
        _org(1),
        _org(org_id=2, sessions_days=None, conversations_days=30),
        _org(org_id=3, sessions_days=None, conversations_days=0),
    ]
    chat_client = FakeChatClient(deleted_by_org={1: 4, 2: 6})

    enabled = await _run(_service(FakeRetentionRepository(orgs), chat_client))
    disabled = await _run(_service(FakeRetentionRepository(orgs), chat_client=None))

    # Conversations always belong to an organization: there is no org-less chat purge.
    assert chat_client.calls == [(1, ONE_HUNDRED_EIGHTY_DAYS_AGO), (2, THIRTY_DAYS_AGO)]
    assert enabled["conversations"] == 10
    assert disabled["conversations"] == 0


@pytest.mark.asyncio
async def test_one_org_failure_does_not_stop_others(log_messages):
    repository = FakeRetentionRepository(
        orgs=[
            _org(1),
            _org(org_id=2, sessions_days=None, conversations_days=None),
        ],
        deleted_by_org={2: 5, None: 1},
        errors_by_org={1: RuntimeError("database went away")},
    )
    chat_client = FakeChatClient(
        deleted_by_org={1: 3}, errors_by_org={2: RuntimeError("chat unreachable")}
    )

    result = await _run(_service(repository, chat_client))

    assert [org_id for org_id, _ in repository.calls] == [1, 2, None]
    assert [org_id for org_id, _ in chat_client.calls] == [1, 2]
    assert result == {"sessions": 6, "conversations": 3}
    assert any("sessions org=1" in line and "database went away" in line for line in log_messages)
    assert any("conversations org=2" in line and "chat unreachable" in line for line in log_messages)


@pytest.mark.asyncio
async def test_logs_one_line_per_org_and_type(log_messages):
    repository = FakeRetentionRepository(
        orgs=[
            _org(1),
            _org(org_id=2, sessions_days=0, conversations_days=0),
        ],
        deleted_by_org={1: 12, None: 0},
    )
    chat_client = FakeChatClient(deleted_by_org={1: 7})

    await _run(_service(repository, chat_client))

    retention_lines = [line for line in log_messages if line.startswith("Retention ")]
    assert len(retention_lines) == 5
    assert any("sessions org=1 " in line and "deleted 12" in line for line in retention_lines)
    assert any("conversations org=1 " in line and "deleted 7" in line for line in retention_lines)
    assert any("sessions org=2 " in line and "kept forever" in line for line in retention_lines)
    assert any("conversations org=2 " in line and "kept forever" in line for line in retention_lines)
    assert any("sessions org=None " in line and "deleted 0" in line for line in retention_lines)


@pytest.mark.asyncio
async def test_partial_failure_logs_and_counts_what_was_deleted(log_messages):
    repository = FakeRetentionRepository(
        orgs=[_org(org_id=4, sessions_days=None, conversations_days=None)],
        errors_by_org={4: _interrupted(400, RuntimeError("lock timeout"))},
    )

    result = await _run(_service(repository))

    assert result["sessions"] == 400
    assert any(
        "sessions org=4 " in line and "deleted 400" in line and "lock timeout" in line
        for line in log_messages
    )


@pytest.mark.asyncio
async def test_failure_to_list_orgs_still_purges_sessions_without_a_flow(log_messages):
    repository = FakeRetentionRepository(
        orgs=[], deleted_by_org={None: 2}, list_error=RuntimeError("connection refused")
    )

    result = await _run(_service(repository, FakeChatClient()))

    assert repository.calls == [(None, THIRTY_DAYS_AGO)]
    assert result == {"sessions": 2, "conversations": 0}
    assert any("connection refused" in line for line in log_messages)


# ---- per-organization schedule ----


def _kyiv_kolkata_and_default():
    return FakeRetentionRepository(
        orgs=[
            _org(1, timezone=None),
            _org(2, timezone="Europe/Kyiv"),
            _org(3, timezone="Asia/Kolkata"),
        ]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("clock_time", "expected"),
    [
        (_utc(2026, 12, 8, 1, 30), [2]),
        (_utc(2026, 12, 8, 3, 30), [1, None]),
        (_utc(2026, 12, 7, 22, 0), [3]),
        (_utc(2026, 12, 8, 12, 0), []),
    ],
    ids=["kyiv-night", "instance-night", "kolkata-night", "nobody-due"],
)
async def test_an_organization_is_due_at_0330_in_its_own_timezone(clock_time, expected):
    service = _service(_kyiv_kolkata_and_default(), now=clock_time)

    assert await service.check() == expected


@pytest.mark.asyncio
async def test_a_quarter_hour_offset_gets_its_slot():
    repository = FakeRetentionRepository(orgs=[_org(1, timezone="Asia/Kathmandu")])

    assert await _service(repository, now=_utc(2026, 12, 7, 21, 45)).check() == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("clock_time", "expected"),
    [
        (_utc(2026, 12, 8, 1, 37, 12), [1]),
        (_utc(2026, 12, 8, 1, 45, 0), []),
    ],
    ids=["rounded-down-into-the-slot", "next-slot"],
)
async def test_the_slot_is_the_time_rounded_down_to_the_quarter_hour(clock_time, expected):
    repository = FakeRetentionRepository(orgs=[_org(1, timezone="Europe/Kyiv")])

    assert await _service(repository, now=clock_time).check() == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("clock_time", "expected"),
    [(_utc(2026, 7, 15, 0, 30), [1]), (_utc(2026, 7, 15, 1, 30), [])],
    ids=["summer-offset", "winter-offset-not-used"],
)
async def test_daylight_saving_is_followed(clock_time, expected):
    repository = FakeRetentionRepository(orgs=[_org(1, timezone="Europe/Kyiv")])

    assert await _service(repository, now=clock_time).check() == expected


@pytest.mark.asyncio
async def test_unknown_timezone_uses_the_instance_zone_and_warns_in_that_slot(log_messages):
    repository = FakeRetentionRepository(orgs=[_org(9, timezone="Mars/Base")])

    not_due = await _service(repository, now=_utc(2026, 12, 8, 1, 30)).check()
    assert not_due == []
    assert not any("unknown timezone" in line for line in log_messages)

    due = await _service(repository, now=_utc(2026, 12, 8, 3, 30)).check()
    assert due == [9, None]
    warnings = [line for line in log_messages if "unknown timezone" in line]
    assert warnings == [
        "Retention: organization 9 has an unknown timezone 'Mars/Base'; "
        "using the instance timezone UTC"
    ]


@pytest.mark.asyncio
async def test_queue_order_is_ascending_org_id_with_orgless_sessions_last():
    repository = FakeRetentionRepository(orgs=[_org(7), _org(3), _org(5)])

    assert await _service(repository).check() == [3, 5, 7, None]


@pytest.mark.asyncio
async def test_an_item_is_not_queued_twice_while_waiting():
    clock_time = [NOW]
    repository = FakeRetentionRepository(orgs=[_org(1), _org(2)])
    service = RetentionService(
        repository=repository,
        chat_client=None,
        policy=_policy(),
        timezone=ZoneInfo("UTC"),
        clock=lambda: clock_time[0],
    )

    first = await service.check()
    second = await service.check()
    await service.drain()
    clock_time[0] = NOW + timedelta(days=1)
    next_day = await service.check()

    assert first == [1, 2, None]
    assert second == []
    assert next_day == [1, 2, None]


@pytest.mark.asyncio
async def test_failed_organization_list_still_queues_orgless_sessions(log_messages):
    repository = FakeRetentionRepository(orgs=[], list_error=RuntimeError("connection refused"))

    queued = await _service(repository).check()

    assert queued == [None]
    assert any("connection refused" in line for line in log_messages)


@pytest.mark.asyncio
async def test_start_schedules_the_check_every_quarter_hour():
    service = _service(FakeRetentionRepository(orgs=[]))
    tasks_before = asyncio.all_tasks()

    await service.start()
    jobs = service.scheduler.get_jobs()
    service.stop()
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert len(jobs) == 1
    job = jobs[0]
    assert isinstance(job.trigger, CronTrigger)
    assert {field.name: str(field) for field in job.trigger.fields}["minute"] == "0,15,30,45"
    assert job.coalesce is True
    assert job.misfire_grace_time == 600
    assert all(task.done() for task in asyncio.all_tasks() - tasks_before)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("clock_time", "expected"),
    [
        (_utc(2026, 3, 29, 0, 45), []),
        (_utc(2026, 3, 29, 1, 0), [1]),
        (_utc(2026, 3, 29, 1, 15), []),
        (_utc(2026, 10, 25, 0, 30), [1]),
        (_utc(2026, 10, 25, 1, 30), []),
    ],
    ids=[
        "spring-before-the-jump",
        "spring-first-slot-after-the-skipped-0330",
        "spring-slot-after-that",
        "autumn-first-0330",
        "autumn-repeated-0330",
    ],
)
async def test_a_daylight_saving_jump_over_0330_still_gives_one_slot_a_night(
    clock_time, expected
):
    repository = FakeRetentionRepository(orgs=[_org(1, timezone="Europe/Kyiv")])

    assert await _service(repository, now=clock_time).check() == expected


@pytest.mark.asyncio
async def test_a_retention_change_while_waiting_applies_to_the_purge():
    repository = FakeRetentionRepository(orgs=[_org(1, sessions_days=30)])
    service = _service(repository)

    await service.check()
    repository.orgs[0] = _org(1, sessions_days=90)
    await service.drain()

    assert repository.calls[0] == (1, NINETY_DAYS_AGO)


@pytest.mark.asyncio
async def test_a_deleted_organization_is_skipped_and_the_next_item_is_purged():
    repository = FakeRetentionRepository(orgs=[_org(1), _org(2)])
    service = _service(repository)

    await service.check()
    del repository.orgs[0]
    await service.drain()

    assert [org_id for org_id, _ in repository.calls] == [2, None]


async def _wait_for(condition, timeout=2.0):
    for _ in range(int(timeout / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the worker did not get there in time")


@pytest.mark.asyncio
async def test_the_worker_purges_queued_items_and_survives_an_unexpected_failure(log_messages):
    repository = FakeRetentionRepository(
        orgs=[_org(1), _org(2)], get_error={1: RuntimeError("reread exploded")}
    )
    service = _service(repository)

    await service.start()
    try:
        await service.check()
        await _wait_for(lambda: [org_id for org_id, _ in repository.calls] == [2, None])
    finally:
        service.stop()

    assert any("reread exploded" in line for line in log_messages)


@pytest.mark.asyncio
async def test_stop_drops_queued_items():
    repository = FakeRetentionRepository(orgs=[_org(1), _org(2)])
    service = _service(repository)

    await service.start()
    await service.check()
    service.stop()
    await asyncio.sleep(0.05)

    assert repository.calls == []


@pytest.mark.asyncio
async def test_a_second_start_does_not_add_a_second_worker():
    service = _service(FakeRetentionRepository(orgs=[]))
    tasks_before = asyncio.all_tasks()

    await service.start()
    tasks_after_first = asyncio.all_tasks() - tasks_before
    try:
        await service.start()
        tasks_after_second = asyncio.all_tasks() - tasks_before
    finally:
        service.stop()

    assert tasks_after_second == tasks_after_first


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        {"errors_by_org": {1: RuntimeError("database went away")}},
        {"get_error": {1: RuntimeError("reread exploded")}},
    ],
    ids=["purge-fails", "reread-fails"],
)
async def test_a_failed_purge_releases_the_organization_for_the_next_check(failure):
    repository = FakeRetentionRepository(orgs=[_org(1), _org(2)], **failure)
    service = _service(repository)

    first = await service.check()
    await service.drain()
    second = await service.check()

    assert first == [1, 2, None]
    assert second == [1, 2, None]


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [OSError("tzdata unreadable"), ValueError("bad key")])
async def test_a_zone_that_fails_to_load_falls_back_and_does_not_stop_the_check(
    monkeypatch, error
):
    def load_zone(key):
        if key == "Broken/Zone":
            raise error
        return ZoneInfo(key)

    monkeypatch.setattr("services.retention_service.ZoneInfo", load_zone)
    repository = FakeRetentionRepository(
        orgs=[_org(1), _org(2, timezone="Broken/Zone"), _org(3, timezone="Europe/Kyiv")]
    )

    kyiv_night = await _service(repository, now=_utc(2026, 12, 8, 1, 30)).check()
    instance_night = await _service(repository, now=_utc(2026, 12, 8, 3, 30)).check()

    assert kyiv_night == [3]
    assert instance_night == [1, 2, None]
