"""Tests for `TriggerConfigListener`, which applies the trigger config sets Django publishes.

Redis is fakeredis on a shared `FakeServer`; flipping `server.connected` takes it down and
brings it back for every client at once, the way a Redis restart does.
"""

import asyncio
import json
import uuid

import pytest
from fakeredis import FakeAsyncRedis, FakeServer
from loguru import logger
from redis.exceptions import ConnectionError as RedisConnectionError
from src.shared.models import (
    TRIGGER_CONFIG_CHANNEL,
    WebhookConfigData,
    WebhookTriggerAuthData,
    WebhookTriggerConfigData,
)

from app.core.settings import settings
from app.services import trigger_config_listener as listener_module
from app.services.redis_service import RedisService
from app.services.trigger_config_listener import TriggerConfigListener
from app.services.trigger_registry import UnregisteredWebhookPathError
from transport_secrets import seal, sealing_cryptographer


def _public_id(path: str) -> str:
    """A distinct public id per webhook path, as every trigger has its own."""
    return uuid.uuid5(uuid.NAMESPACE_URL, path).hex


POLL_SECONDS = 0.02
# Enough polls that the listener has certainly read from the dropped connection.
OUTAGE_SECONDS = 10 * POLL_SECONDS


@pytest.fixture(autouse=True)
def fast_listener_timing(monkeypatch):
    monkeypatch.setattr(listener_module, "INITIAL_RECONNECT_DELAY_SECONDS", 0.01)
    monkeypatch.setattr(listener_module, "MAX_RECONNECT_DELAY_SECONDS", 0.05)
    monkeypatch.setattr(listener_module, "INITIAL_SYNC_REQUEST_RETRY_SECONDS", 0.01)
    monkeypatch.setattr(listener_module, "MAX_SYNC_REQUEST_RETRY_SECONDS", 0.05)
    monkeypatch.setattr(listener_module, "MESSAGE_POLL_SECONDS", POLL_SECONDS)


@pytest.fixture
def fake_server():
    return FakeServer()


def _stop_redis(server: FakeServer) -> None:
    """Take Redis down the way a restart without persistence does: every client is cut off,
    every subscription and every key is gone. fakeredis keeps the subscriptions of cut-off
    clients by itself."""
    server.connected = False
    server.subscribers.clear()
    with server.lock:
        for database in server.dbs.values():
            database.clear()


@pytest.fixture
async def redis_service(fake_server):
    """The real RedisService, on a fake Redis the test can take down and bring back."""
    service = RedisService(
        host="unused", port=0, webhook_channel=settings.WEBHOOK_MESSAGE_CHANNEL, password=""
    )
    service.client = FakeAsyncRedis(server=fake_server, decode_responses=True)
    yield service
    await service.client.aclose()


class _FakeDjango:
    """Stands in for Django's Redis listener: answers every sync request by publishing the
    full set in `configs`, and resubscribes after a Redis drop like Django does.

    With `answers` False it receives requests but publishes nothing, the way Django's
    handler drops a request it fails on (Postgres still starting, say). With `raw_answer`
    set it publishes that text instead of `configs`, as a Django of another version would.
    """

    def __init__(self, server: FakeServer):
        self.configs = WebhookConfigData(triggers=[])
        self.answers = True
        self.raw_answer: str | None = None
        self.requests_received = 0
        self._client = FakeAsyncRedis(server=server, decode_responses=True)
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._serve())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.wait([self._task])
        await self._client.aclose()

    async def _serve(self) -> None:
        while True:
            pubsub = self._client.pubsub()
            try:
                await pubsub.subscribe(settings.REQUEST_WEBHOOK_UPDATE_CHANNEL)
                while True:
                    request = await pubsub.get_message(
                        ignore_subscribe_messages=True, timeout=POLL_SECONDS
                    )
                    if request is None:
                        continue
                    self.requests_received += 1
                    if self.answers:
                        await self._client.publish(
                            TRIGGER_CONFIG_CHANNEL,
                            self.raw_answer or self.configs.model_dump_json(),
                        )
            except RedisConnectionError:
                await asyncio.sleep(POLL_SECONDS)
            finally:
                await pubsub.aclose()


@pytest.fixture
async def django(fake_server):
    """Django's side of the sync, not yet started."""
    fake_django = _FakeDjango(fake_server)
    yield fake_django
    await fake_django.stop()


@pytest.fixture
async def start_listener(redis_service, trigger_registry):
    """Returns `start()`, which runs a listener in a task and returns (listener, task)."""
    tasks = []

    def start():
        listener = TriggerConfigListener(redis_service, trigger_registry)
        task = asyncio.create_task(listener.run())
        tasks.append(task)
        return listener, task

    yield start
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def _hook(path: str, secret: str = "secret") -> WebhookTriggerConfigData:
    auth = WebhookTriggerAuthData(kind="webhook", header_name="X-Key", secret=seal(secret))
    return WebhookTriggerConfigData(path=path, org_id=1, public_id=_public_id(path), auth=auth)


# A full config set as Django published it before triggers had a contract of their own:
# keyed `direct_configs`, each trigger's path under `name`.
_OLD_SHAPE_SEALED_SECRET = seal("secret")
_OLD_SHAPE_MESSAGE = json.dumps(
    {
        "direct_configs": [
            {
                "name": "hook",
                "org_id": 1,
                "public_id": _public_id("hook"),
                "legacy_path_route": False,
                "source_mode": "any",
                "allowed_source_cidrs": [],
                "auth": {
                    "kind": "webhook",
                    "header_name": "X-Key",
                    "secret": _OLD_SHAPE_SEALED_SECRET,
                },
            }
        ]
    }
)


def _secret_for(trigger_registry, path: str) -> str | None:
    """The plaintext secret a request to `path` is checked against; None if unrouted."""
    try:
        _, config = trigger_registry.resolve_by_path(f"{_public_id(path)}/{path}")
    except UnregisteredWebhookPathError:
        return None
    return sealing_cryptographer().decrypt(config.auth.secret)


async def _wait_for_routes(trigger_registry, expected: dict[str, str | None], timeout=3.0):
    """Wait until each path routes with the given secret (None: not routed at all)."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        actual = {path: _secret_for(trigger_registry, path) for path in expected}
        if actual == expected:
            return
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"routes are {actual}, expected {expected}")
        await asyncio.sleep(0.01)


async def test_startup_registers_the_full_config_set_django_sends(
    django, start_listener, trigger_registry
):
    django.configs = WebhookConfigData(triggers=[_hook("hook", "secret")])
    django.start()

    listener, _ = start_listener()

    await _wait_for_routes(trigger_registry, {"hook": "secret"})
    assert listener.is_healthy()


async def test_configs_changed_during_a_redis_outage_are_applied_after_reconnecting(
    fake_server, django, start_listener, trigger_registry
):
    django.configs = WebhookConfigData(
        triggers=[_hook("rotated", "old-secret"), _hook("deleted")]
    )
    django.start()
    start_listener()
    await _wait_for_routes(trigger_registry, {"rotated": "old-secret", "deleted": "secret"})

    _stop_redis(fake_server)
    # Changed while Redis is down: whatever Django publishes about it reaches no one.
    django.configs = WebhookConfigData(
        triggers=[_hook("rotated", "new-secret"), _hook("added")]
    )
    await asyncio.sleep(OUTAGE_SECONDS)
    fake_server.connected = True

    await _wait_for_routes(
        trigger_registry, {"rotated": "new-secret", "deleted": None, "added": "secret"}
    )


async def test_listener_started_while_redis_is_down_syncs_once_redis_and_django_are_up(
    fake_server, django, start_listener, trigger_registry, monkeypatch
):
    monkeypatch.setattr(listener_module, "UNHEALTHY_AFTER_UNSYNCED_SECONDS", 0.1)
    _stop_redis(fake_server)

    listener, task = start_listener()
    await asyncio.sleep(OUTAGE_SECONDS)
    assert not listener.is_healthy()

    fake_server.connected = True
    # Redis is back but no Django is subscribed yet: the sync request is retried.
    await asyncio.sleep(OUTAGE_SECONDS)
    assert not listener.is_healthy()

    django.configs = WebhookConfigData(triggers=[_hook("hook")])
    django.start()

    await _wait_for_routes(trigger_registry, {"hook": "secret"})
    assert listener.is_healthy()
    assert not task.done()


async def _wait_until(condition, timeout=3.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not await condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


async def test_listener_stays_unhealthy_and_asks_again_while_django_drops_the_request(
    django, start_listener, trigger_registry, monkeypatch
):
    monkeypatch.setattr(listener_module, "UNHEALTHY_AFTER_UNSYNCED_SECONDS", 0.1)
    django.answers = False
    django.configs = WebhookConfigData(triggers=[_hook("hook")])
    django.start()

    listener, task = start_listener()

    async def asked_again():
        return django.requests_received >= 3

    await _wait_until(asked_again)
    await asyncio.sleep(0.1)
    assert not listener.is_healthy()
    assert not trigger_registry.has_full_config_set()

    django.answers = True

    await _wait_for_routes(trigger_registry, {"hook": "secret"})
    await _wait_until(_is_healthy(listener))
    assert not task.done()


def _is_healthy(listener):
    async def check():
        return listener.is_healthy()

    return check


async def test_sync_requests_back_off_while_django_does_not_answer(
    django, start_listener, monkeypatch
):
    monkeypatch.setattr(listener_module, "INITIAL_SYNC_REQUEST_RETRY_SECONDS", 0.02)
    monkeypatch.setattr(listener_module, "MAX_SYNC_REQUEST_RETRY_SECONDS", 10.0)
    monkeypatch.setattr(listener_module, "MESSAGE_POLL_SECONDS", 0.005)
    django.answers = False
    django.start()

    start_listener()
    await asyncio.sleep(0.6)

    # Doubling from 0.02s fits about 5 requests into 0.6s; a fixed interval would send 30.
    assert 2 <= django.requests_received <= 8


async def test_unexpected_error_is_logged_and_the_listener_recovers(
    django, start_listener, trigger_registry, monkeypatch
):
    apply_config_set = trigger_registry.apply_config_set
    calls = 0

    def apply_config_set_failing_once(config_set):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("bug while applying configs")
        apply_config_set(config_set)

    monkeypatch.setattr(trigger_registry, "apply_config_set", apply_config_set_failing_once)
    logged = []
    sink_id = logger.add(logged.append, level="ERROR", format="{message}")
    django.configs = WebhookConfigData(triggers=[_hook("hook")])
    django.start()
    try:
        listener, task = start_listener()

        await _wait_for_routes(trigger_registry, {"hook": "secret"})
        await _wait_until(_is_healthy(listener))
    finally:
        logger.remove(sink_id)

    assert not task.done()
    errors = [message for message in logged if message.record["exception"] is not None]
    assert len(errors) == 1
    assert "bug while applying configs" in str(errors[0].record["exception"].value)


async def test_malformed_messages_are_skipped_without_stopping_the_listener(
    redis_service, django, start_listener, trigger_registry
):
    django.configs = WebhookConfigData(triggers=[_hook("initial")])
    django.start()
    start_listener()
    await _wait_for_routes(trigger_registry, {"initial": "secret"})

    for raw_message in [
        "not-json",
        json.dumps({"triggers": [{"org_id": 1}]}),
        _OLD_SHAPE_MESSAGE,
        WebhookConfigData(triggers=[_hook("hook")]).model_dump_json(),
    ]:
        await redis_service.client.publish(TRIGGER_CONFIG_CHANNEL, raw_message)

    await _wait_for_routes(trigger_registry, {"initial": None, "hook": "secret"})


@pytest.mark.parametrize(
    "answer", [_OLD_SHAPE_MESSAGE, json.dumps({})], ids=["old-shape", "no-triggers-key"]
)
async def test_a_config_set_in_another_shape_leaves_the_service_unsynced_and_answering_503(
    django, start_listener, trigger_registry, unsynced_client, monkeypatch, answer
):
    """During a rolling deploy Django may still publish the old shape: read as an empty
    set it would answer 404 to every live trigger, so the service stays unsynced instead,
    asks again, and keeps asking senders to retry. Its log does not echo the message, which
    holds the triggers' sealed secrets."""
    monkeypatch.setattr(listener_module, "UNHEALTHY_AFTER_UNSYNCED_SECONDS", 0.1)
    django.raw_answer = answer
    logged = []
    sink_id = logger.add(logged.append, format="{message}")
    try:
        django.start()
        listener, task = start_listener()

        async def asked_again():
            return django.requests_received >= 3

        await _wait_until(asked_again)
        await asyncio.sleep(0.1)
    finally:
        logger.remove(sink_id)

    assert not trigger_registry.has_full_config_set()
    assert not listener.is_healthy()
    assert not task.done()
    response = await unsynced_client.post(
        f"/webhooks/{_public_id('hook')}/hook", json={"a": 1}, headers={"X-Key": "secret"}
    )
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"
    assert any("cannot read" in line for line in logged)
    assert all(_OLD_SHAPE_SEALED_SECRET not in line for line in logged)


@pytest.mark.parametrize("redis_up", [True, False], ids=["while-subscribed", "while-reconnecting"])
async def test_cancellation_stops_the_listener(fake_server, django, start_listener, redis_up):
    django.start()
    if not redis_up:
        _stop_redis(fake_server)
    _, task = start_listener()
    await asyncio.sleep(OUTAGE_SECONDS)

    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)


class _SilenceablePubSub:
    """A real fakeredis subscription that can go silent the way a half-open connection does:
    no error is raised, nothing published arrives, and a ping gets no reply."""

    def __init__(self, pubsub, silent: bool):
        self._pubsub = pubsub
        self.silent = silent

    async def subscribe(self, *channels):
        return await self._pubsub.subscribe(*channels)

    async def get_message(self, ignore_subscribe_messages=False, timeout=0.0):
        if self.silent:
            await asyncio.sleep(timeout)
            return None
        message = await self._pubsub.get_message(
            ignore_subscribe_messages=ignore_subscribe_messages, timeout=timeout
        )
        # A read already waiting when the link went silent gets nothing either.
        return None if self.silent else message

    async def ping(self):
        if not self.silent:
            await self._pubsub.ping()

    async def aclose(self):
        await self._pubsub.aclose()


class _SubscriptionLink:
    """The network path of the listener's subscriptions, which the test can cut silently."""

    def __init__(self, open_pubsub):
        self._open_pubsub = open_pubsub
        self._subscriptions: list[_SilenceablePubSub] = []
        self.new_subscriptions_silent = False

    def pubsub(self) -> _SilenceablePubSub:
        subscription = _SilenceablePubSub(self._open_pubsub(), self.new_subscriptions_silent)
        self._subscriptions.append(subscription)
        return subscription

    def go_silent(self) -> None:
        """Make every subscription opened so far silent; Redis itself stays reachable."""
        for subscription in self._subscriptions:
            subscription.silent = True


@pytest.fixture
def subscription_link(redis_service, monkeypatch):
    link = _SubscriptionLink(redis_service.client.pubsub)
    monkeypatch.setattr(redis_service.client, "pubsub", link.pubsub)
    return link


@pytest.fixture
def fast_subscription_pings(monkeypatch):
    monkeypatch.setattr(listener_module, "SUBSCRIPTION_PING_INTERVAL_SECONDS", 0.1)
    monkeypatch.setattr(listener_module, "SUBSCRIPTION_PONG_TIMEOUT_SECONDS", 0.1)


async def test_a_subscription_gone_silent_is_noticed_and_the_change_it_lost_is_applied(
    redis_service, django, start_listener, trigger_registry, subscription_link,
    fast_subscription_pings,
):
    """A half-open subscription raises no error; a rotation Django publishes over it is lost,
    and the old secret must not stay accepted for longer than the ping deadline."""
    django.configs = WebhookConfigData(triggers=[_hook("hook", "old-secret")])
    django.start()
    listener, task = start_listener()
    await _wait_for_routes(trigger_registry, {"hook": "old-secret"})
    requests_before_silence = django.requests_received

    subscription_link.go_silent()
    django.configs = WebhookConfigData(triggers=[_hook("hook", "new-secret")])
    await redis_service.client.publish(
        TRIGGER_CONFIG_CHANNEL, django.configs.model_dump_json()
    )

    # Silent for 0.1s, then 0.1s without a pong: well inside a second.
    await _wait_for_routes(trigger_registry, {"hook": "new-secret"}, timeout=1.0)
    assert django.requests_received > requests_before_silence
    assert listener.is_healthy()
    assert not task.done()


async def test_a_quiet_subscription_that_answers_pings_is_kept(
    django, start_listener, trigger_registry, subscription_link, monkeypatch
):
    monkeypatch.setattr(listener_module, "SUBSCRIPTION_PING_INTERVAL_SECONDS", 0.05)
    monkeypatch.setattr(listener_module, "SUBSCRIPTION_PONG_TIMEOUT_SECONDS", 0.05)
    django.configs = WebhookConfigData(triggers=[_hook("hook")])
    django.start()
    listener, _ = start_listener()
    await _wait_for_routes(trigger_registry, {"hook": "secret"})
    # Let a sync request still in flight (e.g. one sent before the fake Django subscribed)
    # be counted before taking the baseline.
    await asyncio.sleep(2 * POLL_SECONDS)
    requests_once_synced = django.requests_received

    # Ten ping intervals with nothing published.
    await asyncio.sleep(0.5)

    # A resubscribe would have asked Django for the set again.
    assert django.requests_received == requests_once_synced
    assert listener.is_healthy()


async def test_the_listener_turns_unhealthy_while_its_subscriptions_stay_silent(
    django, start_listener, trigger_registry, subscription_link, fast_subscription_pings,
    monkeypatch,
):
    monkeypatch.setattr(listener_module, "UNHEALTHY_AFTER_UNSYNCED_SECONDS", 0.3)
    django.configs = WebhookConfigData(triggers=[_hook("hook", "old-secret")])
    django.start()
    listener, task = start_listener()
    await _wait_for_routes(trigger_registry, {"hook": "old-secret"})

    subscription_link.new_subscriptions_silent = True
    subscription_link.go_silent()

    async def unhealthy():
        return not listener.is_healthy()

    await _wait_until(unhealthy, timeout=2.0)

    subscription_link.new_subscriptions_silent = False
    django.configs = WebhookConfigData(triggers=[_hook("hook", "new-secret")])

    await _wait_for_routes(trigger_registry, {"hook": "new-secret"})
    await _wait_until(_is_healthy(listener))
    assert not task.done()


async def test_a_change_whose_publish_never_arrived_is_applied_by_the_periodic_full_sync(
    django, start_listener, trigger_registry, monkeypatch
):
    """Django publishes a change once and only logs a failed publish; the subscription itself
    stays healthy, so only the periodic full sync brings the change in."""
    monkeypatch.setattr(listener_module, "FULL_SYNC_INTERVAL_SECONDS", 0.2)
    django.configs = WebhookConfigData(triggers=[_hook("hook", "old-secret")])
    django.start()
    listener, _ = start_listener()
    await _wait_for_routes(trigger_registry, {"hook": "old-secret"})

    # Rotated in Django; its publish never reached Redis.
    django.configs = WebhookConfigData(triggers=[_hook("hook", "new-secret")])

    await _wait_for_routes(trigger_registry, {"hook": "new-secret"}, timeout=1.0)
    assert listener.is_healthy()
