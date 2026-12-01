import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
import settings
from fakeredis import FakeAsyncRedis
from redis.exceptions import ConnectionError as RedisConnectionError

from services.redis_service import RedisService
from services.schedule_service import ScheduleService, ScheduleSyncError
from src.shared.models import ScheduleTriggerNodePayload


class FakeScheduleRepository:
    """Stands in for the database: one result per call, the last one repeating.

    None as a result means the DB could not be read, as the real repository reports it.
    """

    def __init__(self, *results, on_call=None):
        self.results = list(results)
        self.on_call = on_call
        self.calls = 0

    async def get_all_active_schedule_nodes(self):
        self.calls += 1
        if self.on_call is not None:
            await self.on_call()
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


class FlakyPubSubRedis(FakeAsyncRedis):
    """Fake Redis whose first pub/sub subscriptions break, like a Redis restart would."""

    def __init__(self, *args, failing_subscriptions: int = 1, **kwargs):
        super().__init__(*args, **kwargs)
        self.failing_subscriptions = failing_subscriptions
        self.subscription_count = 0

    def pubsub(self, **kwargs):
        pubsub = super().pubsub(**kwargs)
        self.subscription_count += 1
        if self.subscription_count <= self.failing_subscriptions:

            async def broken_listen():
                raise RedisConnectionError("Connection closed by server.")
                yield  # pragma: no cover - makes this an async generator

            pubsub.listen = broken_listen
        return pubsub


class UnreachableAtFirstRedis(FakeAsyncRedis):
    """Fake Redis whose first subscribe call fails, as when Redis is still starting."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.subscribe_attempts = 0

    def pubsub(self, **kwargs):
        pubsub = super().pubsub(**kwargs)
        real_subscribe = pubsub.subscribe

        async def subscribe(*channels):
            self.subscribe_attempts += 1
            if self.subscribe_attempts == 1:
                raise RedisConnectionError("Connection refused.")
            return await real_subscribe(*channels)

        pubsub.subscribe = subscribe
        return pubsub


def _repeat_node(node_id: int, every: int = 1) -> ScheduleTriggerNodePayload:
    return ScheduleTriggerNodePayload(
        id=node_id,
        node_name=f"schedule-{node_id}",
        graph=1,
        is_active=True,
        run_mode="repeat",
        start_date_time=datetime.now(UTC) - timedelta(hours=1),
        every=every,
        unit="hours",
        end_type="never",
    )


def _once_node(node_id: int, start: datetime) -> ScheduleTriggerNodePayload:
    return ScheduleTriggerNodePayload(
        id=node_id,
        node_name=f"once-{node_id}",
        graph=1,
        is_active=True,
        run_mode="once",
        start_date_time=start,
    )


def _node_update_message(action: str, node: ScheduleTriggerNodePayload) -> str:
    return json.dumps(
        {
            "action": "node_update",
            "data": {"action": action, "node": node.model_dump(mode="json")},
        }
    )


def _redis_service_with(client) -> RedisService:
    service = RedisService(host="unused", port=0)
    service.aioredis_client = client
    return service


@pytest_asyncio.fixture
async def redis_service():
    service = _redis_service_with(FakeAsyncRedis())
    yield service
    await service.aioredis_client.aclose()


@pytest_asyncio.fixture
async def schedule_channel_subscription(redis_service):
    pubsub = redis_service.aioredis_client.pubsub()
    await pubsub.subscribe(settings.SCHEDULE_CHANNEL)
    await pubsub.get_message(timeout=1)
    yield pubsub
    await pubsub.aclose()


@pytest_asyncio.fixture
async def schedule_service(redis_service):
    service = ScheduleService(redis_service=redis_service)
    # Paused: jobs are registered and inspectable but never fire during a test.
    service.scheduler.start(paused=True)
    yield service
    service.scheduler.shutdown(wait=False)


@pytest_asyncio.fixture
async def running_schedule_service(redis_service):
    service = ScheduleService(redis_service=redis_service)
    service.scheduler.start()
    yield service
    service.scheduler.shutdown(wait=False)


@pytest.fixture
def no_reconnect_delay(monkeypatch):
    monkeypatch.setattr(settings, "SCHEDULE_LISTENER_RECONNECT_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "SYNC_RETRY_DELAY", 0)


def _scheduled_nodes(service: ScheduleService) -> dict[int, ScheduleTriggerNodePayload]:
    return {job.args[0].id: job.args[0] for job in service.scheduler.get_jobs()}


async def _stop_listener_and_scheduler(service: ScheduleService):
    service.listener_task.cancel()
    await asyncio.gather(service.listener_task, return_exceptions=True)
    service.scheduler.shutdown(wait=False)


async def _published_actions(pubsub, timeout: float = 0.3) -> list[dict]:
    messages = []
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.05)
        if message is not None:
            messages.append(json.loads(message["data"]))
    return messages


async def _wait_until_subscribed(client, timeout: float = 2.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while dict(await client.pubsub_numsub(settings.SCHEDULE_CHANNEL)).get(
        settings.SCHEDULE_CHANNEL.encode(), 0
    ) == 0:
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("listener did not subscribe in time")
        await asyncio.sleep(0.01)


async def _wait_until(condition, timeout: float = 2.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_reconcile_removes_vanished_node_and_adds_new_one_without_deactivate(
    schedule_service, schedule_channel_subscription
):
    await schedule_service.add_schedule(_repeat_node(1))
    await schedule_service.add_schedule(_repeat_node(2))
    schedule_service.repository = FakeScheduleRepository([_repeat_node(2), _repeat_node(3)])

    await schedule_service.reconcile_schedules_with_db()

    assert 1 not in _scheduled_nodes(schedule_service)
    assert 2 in _scheduled_nodes(schedule_service)
    assert 3 in _scheduled_nodes(schedule_service)
    assert await _published_actions(schedule_channel_subscription) == []


@pytest.mark.asyncio
async def test_reconcile_replaces_job_whose_node_changed(schedule_service):
    await schedule_service.add_schedule(_repeat_node(1, every=1))
    schedule_service.repository = FakeScheduleRepository([_repeat_node(1, every=6)])

    await schedule_service.reconcile_schedules_with_db()

    assert _scheduled_nodes(schedule_service)[1].every == 6


@pytest.mark.asyncio
async def test_reconcile_does_not_re_add_once_node_that_already_fired(
    running_schedule_service, schedule_channel_subscription
):
    once_node = _once_node(7, start=datetime.now(UTC) - timedelta(seconds=1))
    await running_schedule_service.add_schedule(once_node)
    first_fire = await _published_actions(schedule_channel_subscription, timeout=1.5)
    assert first_fire == [
        {"action": "run_session", "node_id": 7},
        {"action": "deactivate", "node_id": 7},
    ]
    # Django has not processed the 'deactivate' yet, so the node is still active.
    future_once_node = _once_node(8, start=datetime.now(UTC) + timedelta(hours=1))
    running_schedule_service.repository = FakeScheduleRepository([once_node, future_once_node])

    await running_schedule_service.reconcile_schedules_with_db()

    assert 7 not in _scheduled_nodes(running_schedule_service)
    assert 8 in _scheduled_nodes(running_schedule_service)
    assert await _published_actions(schedule_channel_subscription, timeout=1.5) == []


@pytest.mark.asyncio
async def test_reconcile_fires_never_seen_once_node_within_misfire_grace(
    running_schedule_service, schedule_channel_subscription
):
    # Its create message was lost during the outage; the start passed 5 s ago,
    # inside APScheduler's 30 s misfire grace, so the live path would have fired it.
    missed_once_node = _once_node(9, start=datetime.now(UTC) - timedelta(seconds=5))
    running_schedule_service.repository = FakeScheduleRepository([missed_once_node])

    await running_schedule_service.reconcile_schedules_with_db()

    published = await _published_actions(schedule_channel_subscription, timeout=1.5)
    assert {"action": "run_session", "node_id": 9} in published


@pytest.mark.asyncio
async def test_reconcile_retries_once_node_whose_registration_failed(
    running_schedule_service, schedule_channel_subscription, monkeypatch
):
    once_node = _once_node(10, start=datetime.now(UTC) - timedelta(seconds=5))
    real_add_job = running_schedule_service.scheduler.add_job

    def failing_add_job(*args, **kwargs):
        raise RuntimeError("job store unavailable")

    monkeypatch.setattr(running_schedule_service.scheduler, "add_job", failing_add_job)
    await running_schedule_service.add_schedule(once_node)
    monkeypatch.setattr(running_schedule_service.scheduler, "add_job", real_add_job)
    running_schedule_service.repository = FakeScheduleRepository([once_node])

    await running_schedule_service.reconcile_schedules_with_db()

    published = await _published_actions(schedule_channel_subscription, timeout=1.5)
    assert {"action": "run_session", "node_id": 10} in published


@pytest.mark.asyncio
async def test_reconcile_leaves_jobs_untouched_when_db_unreadable(schedule_service):
    await schedule_service.add_schedule(_repeat_node(1))
    schedule_service.repository = FakeScheduleRepository(None)

    with pytest.raises(ScheduleSyncError):
        await schedule_service.reconcile_schedules_with_db()

    assert 1 in _scheduled_nodes(schedule_service)


@pytest.mark.asyncio
async def test_listener_resubscribes_after_pubsub_error_and_reconciles(no_reconnect_delay):
    flaky_client = FlakyPubSubRedis(failing_subscriptions=1)
    service = ScheduleService(redis_service=_redis_service_with(flaky_client))
    # Node 1 was deleted and node 2 created while the subscription was down.
    service.repository = FakeScheduleRepository([_repeat_node(1)], [_repeat_node(2)])

    await service.start()
    try:
        await _wait_until(lambda: 2 in _scheduled_nodes(service))
        assert 1 not in _scheduled_nodes(service)

        # The new subscription receives live updates again.
        await flaky_client.publish(
            settings.SCHEDULE_CHANNEL, _node_update_message("create", _repeat_node(3))
        )
        await _wait_until(lambda: 3 in _scheduled_nodes(service))
    finally:
        await _stop_listener_and_scheduler(service)
        await flaky_client.aclose()


@pytest.mark.asyncio
async def test_start_buffers_update_published_during_initial_load(redis_service):
    async def django_creates_node_2_during_load():
        await redis_service.aioredis_client.publish(
            settings.SCHEDULE_CHANNEL, _node_update_message("create", _repeat_node(2))
        )

    service = ScheduleService(redis_service=redis_service)
    # The empty second result would remove node 1 if the listener reconciled
    # needlessly on its first, already-synced subscription.
    service.repository = FakeScheduleRepository(
        [_repeat_node(1)], [], on_call=django_creates_node_2_during_load
    )

    await service.start()
    try:
        await _wait_until(lambda: 2 in _scheduled_nodes(service))
        assert 1 in _scheduled_nodes(service)
    finally:
        await _stop_listener_and_scheduler(service)


@pytest.mark.asyncio
async def test_start_reconciles_once_listener_subscribes_after_initial_subscribe_failed(
    no_reconnect_delay,
):
    client = UnreachableAtFirstRedis()
    service = ScheduleService(redis_service=_redis_service_with(client))
    # Node 2 was created after the initial load, before anything was subscribed.
    service.repository = FakeScheduleRepository(
        [_repeat_node(1)], [_repeat_node(1), _repeat_node(2)]
    )

    await service.start()
    try:
        await _wait_until(lambda: 2 in _scheduled_nodes(service))
        assert 1 in _scheduled_nodes(service)
    finally:
        await _stop_listener_and_scheduler(service)
        await client.aclose()


@pytest.mark.asyncio
async def test_listener_retries_reconcile_while_db_is_down(no_reconnect_delay):
    flaky_client = FlakyPubSubRedis(failing_subscriptions=1)
    service = ScheduleService(redis_service=_redis_service_with(flaky_client))
    service.repository = FakeScheduleRepository([_repeat_node(1)], None, [_repeat_node(2)])

    await service.start()
    try:
        await _wait_until(lambda: 2 in _scheduled_nodes(service))
    finally:
        await _stop_listener_and_scheduler(service)
        await flaky_client.aclose()


@pytest.mark.asyncio
async def test_initial_load_retries_until_db_is_readable(redis_service, no_reconnect_delay):
    service = ScheduleService(redis_service=redis_service)
    service.repository = FakeScheduleRepository(None, None, [_repeat_node(1)])

    await service.load_schedules_from_django()

    assert 1 in _scheduled_nodes(service)


@pytest.mark.asyncio
async def test_live_updates_from_django_add_pause_and_delete_schedules(
    redis_service, schedule_channel_subscription
):
    service = ScheduleService(redis_service=redis_service)
    service.repository = FakeScheduleRepository([])
    client = redis_service.aioredis_client
    await service.start()
    try:
        await client.publish(settings.SCHEDULE_CHANNEL, _node_update_message("create", _repeat_node(1)))
        await client.publish(settings.SCHEDULE_CHANNEL, _node_update_message("create", _repeat_node(2)))
        await _wait_until(lambda: set(_scheduled_nodes(service)) == {1, 2})

        paused_node = _repeat_node(1).model_copy(update={"is_active": False})
        await client.publish(settings.SCHEDULE_CHANNEL, _node_update_message("update", paused_node))
        await client.publish(
            settings.SCHEDULE_CHANNEL,
            json.dumps({"action": "node_update", "data": {"action": "delete", "node": {"id": 2}}}),
        )
        await _wait_until(lambda: _scheduled_nodes(service) == {})
    finally:
        await _stop_listener_and_scheduler(service)

    # Django already knows these nodes are inactive or deleted: no 'deactivate' back.
    published = await _published_actions(schedule_channel_subscription)
    assert [message for message in published if message.get("action") == "deactivate"] == []


@pytest.mark.asyncio
async def test_repeat_schedule_publishes_deactivate_once_its_end_date_passes(
    running_schedule_service, schedule_channel_subscription
):
    now = datetime.now(UTC)
    ending_node = ScheduleTriggerNodePayload(
        id=11,
        node_name="ending",
        graph=1,
        is_active=True,
        run_mode="repeat",
        start_date_time=now,
        every=1,
        unit="seconds",
        end_type="on_date",
        end_date_time=now + timedelta(seconds=1.5),
    )

    await running_schedule_service.add_schedule(ending_node)

    published = await _published_actions(schedule_channel_subscription, timeout=3)
    assert {"action": "run_session", "node_id": 11} in published
    assert published[-1] == {"action": "deactivate", "node_id": 11}
    assert published.count({"action": "deactivate", "node_id": 11}) == 1


def _repeat_node_with(node_id: int, **overrides) -> ScheduleTriggerNodePayload:
    return _repeat_node(node_id).model_copy(update=overrides)


# Configurations stored before the API bounded them; APScheduler refuses to build a
# trigger for each of them, or the shared builder refuses them first.
UNBUILDABLE_CONFIGURATIONS = [
    pytest.param({"every": 1_000_000_000, "unit": "days"}, id="days-beyond-timedelta-range"),
    pytest.param({"every": 53, "unit": "weeks"}, id="weeks-beyond-one-year"),
    pytest.param({"every": 13, "unit": "months"}, id="months-beyond-one-year"),
    pytest.param(
        {"every": 1, "unit": "days", "weekdays": ["someday"]}, id="weekday-apscheduler-refuses"
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("configuration", UNBUILDABLE_CONFIGURATIONS)
async def test_initial_load_skips_node_whose_trigger_cannot_be_built(
    redis_service, no_reconnect_delay, configuration
):
    service = ScheduleService(redis_service=redis_service)
    service.repository = FakeScheduleRepository(
        [_repeat_node(1), _repeat_node_with(2, **configuration), _repeat_node(3)]
    )

    await asyncio.wait_for(service.load_schedules_from_django(), timeout=2)

    assert set(_scheduled_nodes(service)) == {1, 3}
    assert service.repository.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("configuration", UNBUILDABLE_CONFIGURATIONS)
async def test_live_update_with_unbuildable_trigger_keeps_listener_applying_updates(
    redis_service, no_reconnect_delay, configuration
):
    service = ScheduleService(redis_service=redis_service)
    service.repository = FakeScheduleRepository([])

    await service.start()
    try:
        await _wait_until_subscribed(redis_service.aioredis_client)
        await redis_service.aioredis_client.publish(
            settings.SCHEDULE_CHANNEL,
            _node_update_message("update", _repeat_node_with(2, **configuration)),
        )
        await redis_service.aioredis_client.publish(
            settings.SCHEDULE_CHANNEL, _node_update_message("update", _repeat_node(3))
        )
        await _wait_until(lambda: 3 in _scheduled_nodes(service))

        assert 2 not in _scheduled_nodes(service)
        # The bad message must not have broken the subscription: no reconcile ran.
        assert service.repository.calls == 1
    finally:
        await _stop_listener_and_scheduler(service)


@pytest.mark.asyncio
@pytest.mark.parametrize("configuration", UNBUILDABLE_CONFIGURATIONS)
async def test_reconcile_skips_node_whose_trigger_cannot_be_built(
    schedule_service, configuration
):
    schedule_service.repository = FakeScheduleRepository(
        [_repeat_node_with(1, **configuration), _repeat_node(2)]
    )

    await schedule_service.reconcile_schedules_with_db()

    assert set(_scheduled_nodes(schedule_service)) == {2}


@pytest.mark.asyncio
@pytest.mark.parametrize("configuration", UNBUILDABLE_CONFIGURATIONS)
async def test_update_to_unbuildable_configuration_removes_the_previous_job(
    schedule_service, schedule_channel_subscription, configuration
):
    await schedule_service.add_schedule(_repeat_node(1))

    await schedule_service.add_schedule(_repeat_node_with(1, **configuration))

    assert _scheduled_nodes(schedule_service) == {}
    # The node is still active in Django; Manager only stops firing it.
    assert await _published_actions(schedule_channel_subscription) == []


@pytest.mark.asyncio
async def test_every_n_weeks_job_first_runs_on_the_grid_counted_from_the_start(schedule_service):
    # Wednesday 2030-11-27 09:00 Kyiv: the Monday of that week has passed, so the first run
    # is two weeks on, 2030-12-09, not 2030-12-02 (an odd ISO week number).
    node = _repeat_node_with(
        1,
        timezone="Europe/Kyiv",
        start_date_time=datetime(2030, 11, 27, 7, 0, tzinfo=UTC),
        every=2,
        unit="weeks",
        weekdays=["mon"],
    )

    await schedule_service.add_schedule(node)

    job = schedule_service.scheduler.get_job("schedule_1")
    assert job.next_run_time == datetime(2030, 12, 9, 7, 0, tzinfo=UTC)
