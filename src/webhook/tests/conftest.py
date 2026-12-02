import asyncio
import json
import os
from collections import Counter
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fakeredis import FakeAsyncRedis

# app.core.settings reads the process environment when it is imported and exits
# when a required variable is missing, so these must be set before that import.
# The service gets them from docker compose; setdefault leaves a developer's own
# values (or an exported src/.env) in charge.
for _variable, _value in {
    "WEBHOOK_PORT": "8009",
    "WEBHOOK_LOG_LEVEL": "DEBUG",
    "REDIS_HOST": "redis",
    "REDIS_PORT": "6379",
    "REDIS_USER": "root_user",
    "REDIS_PASSWORD": "root_password",
    "DJANGO_CORS_ALLOWED_ORIGINS": "",
    "WEBHOOK_EMPTY_JSON_PATHS": "none",
    "WEBHOOK_TRUSTED_PROXY_HOST": "localhost",
    "SECRETS_TRANSPORT_KEY": "webhook-tests-transport-key",
    "SECRETS_TRANSPORT_PREVIOUS_KEYS": "none",
    "SECRETS_TRANSPORT_HKDF_INFO": "epicstaff.secrets.transport.v1",
}.items():
    os.environ.setdefault(_variable, _value)

from app.core.settings import settings
from app.main import create_app
from app.providers.provider_factory import get_provider
from app.providers.tunnels.base import AbstractTunnelProvider
from app.services.redis_service import RedisService, get_redis_service
from app.services.tunnel_config_listener import TunnelConfigListener, get_tunnel_config_listener
from app.services.tunnel_registry import TunnelRegistry, get_tunnel_registry
from src.shared.models import WebhookConfigData
from transport_secrets import TRANSPORT_KEY, sealing_cryptographer


@pytest.fixture(autouse=True)
def transport_settings(monkeypatch):
    """Point the transport settings at the key the tests seal secrets with.

    Patched on ``settings`` rather than left to the environment, so a developer's own key
    cannot leak in. ``create_app`` reads these when it builds the app's cryptographer; a
    sealed value is made with ``transport_secrets.seal``.
    """
    monkeypatch.setattr(settings, "SECRETS_TRANSPORT_KEY", TRANSPORT_KEY)
    monkeypatch.setattr(settings, "SECRETS_TRANSPORT_PREVIOUS_KEYS", [])


@pytest.fixture
async def redis_service():
    """The real RedisService, on an in-memory Redis."""
    service = RedisService(
        host="unused", port=0, webhook_channel=settings.WEBHOOK_MESSAGE_CHANNEL, password=""
    )
    service.client = FakeAsyncRedis(decode_responses=True)
    yield service
    await service.client.aclose()


@pytest.fixture
async def received_events(redis_service):
    """Stands in for Django's webhook listener: subscribes to the webhook channel and
    returns `received()`, which collects every event published within `timeout` seconds."""
    pubsub = redis_service.client.pubsub()
    await pubsub.subscribe(settings.WEBHOOK_MESSAGE_CHANNEL)
    await pubsub.get_message(timeout=1)

    async def received(timeout: float = 0.2) -> list[dict]:
        events = []
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.02)
            if message is not None:
                events.append(json.loads(message["data"]))
        return events

    yield received
    await pubsub.aclose()


@pytest.fixture
def tunnel_registry():
    return TunnelRegistry(sealing_cryptographer())


@pytest.fixture
def tunnel_config_listener(redis_service, tunnel_registry):
    """A listener that is never run: healthy until it has been unsynced too long."""
    return TunnelConfigListener(redis_service, tunnel_registry)


@pytest.fixture
async def unsynced_client(redis_service, tunnel_registry, tunnel_config_listener):
    """HTTP client for the app before Django's first config set reached the registry.

    No lifespan runs, so no tunnel or listener starts.
    """
    app = create_app()
    app.dependency_overrides[get_redis_service] = lambda: redis_service
    app.dependency_overrides[get_tunnel_registry] = lambda: tunnel_registry
    app.dependency_overrides[get_tunnel_config_listener] = lambda: tunnel_config_listener
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://webhook") as http_client:
        yield http_client


@pytest.fixture
async def client(unsynced_client, tunnel_registry):
    """HTTP client for the app once Django's first config set, an empty one, was applied;
    tests register their webhooks on `tunnel_registry` themselves."""
    await tunnel_registry.register_many(WebhookConfigData())
    return unsynced_client


@pytest.fixture
def lifespan_dependencies(redis_service):
    """Hand `lifespan` the in-memory `redis_service` and stub the listener, for running
    `lifespan` directly.

    Yields the `close_redis_connection` mock: the `redis_service` fixture closes the fake Redis.
    """
    close_redis_connection = AsyncMock()
    with (
        patch("app.main.get_redis_service", new=AsyncMock(return_value=redis_service)),
        patch("app.main.close_redis_connection", new=close_redis_connection),
        patch("app.main.TunnelConfigListener.run", new=AsyncMock()),
    ):
        yield close_redis_connection


class _ControlledTunnel(AbstractTunnelProvider):
    """A tunnel whose start fails or hangs when the test says so."""

    def __init__(self, failure: Exception | None, hold: tuple[asyncio.Event, asyncio.Event] | None):
        super().__init__()
        self._failure = failure
        self._hold = hold

    async def connect(self):
        if self._hold is not None:
            started, release = self._hold
            started.set()
            await release.wait()
        if self._failure is not None:
            raise self._failure
        self._is_running = True

    async def disconnect(self):
        self._is_running = False


class TunnelProviders:
    """Stands in for the provider factory, keyed by config id.

    A config gets its real provider unless the test made its starts fail (`fail`) or hang
    until released (`hold`). Counts every start and every disconnect per config id, so a
    test can tell a tunnel that kept running from one that was restarted.
    """

    def __init__(self):
        self.starts: Counter[str] = Counter()
        self.disconnects: Counter[str] = Counter()
        self._failing: set[str] = set()
        self._held: dict[str, tuple[asyncio.Event, asyncio.Event]] = {}

    def fail(self, unique_id: str) -> None:
        """From now on, starting this config's tunnel raises."""
        self._failing.add(unique_id)

    def succeed(self, unique_id: str) -> None:
        """From now on, this config's tunnel starts again."""
        self._failing.discard(unique_id)

    def hold(self, unique_id: str) -> tuple[asyncio.Event, asyncio.Event]:
        """From now on, starting this config's tunnel hangs until the returned `release`
        is set; `started` is set once it hangs."""
        self._held[unique_id] = (asyncio.Event(), asyncio.Event())
        return self._held[unique_id]

    def release_all(self) -> None:
        for _, release in self._held.values():
            release.set()

    def __call__(self, config):
        unique_id = config.unique_id
        self.starts[unique_id] += 1
        failure = (
            RuntimeError(f"tunnel for {unique_id} failed to start")
            if unique_id in self._failing
            else None
        )
        hold = self._held.get(unique_id)
        if failure is None and hold is None:
            tunnel = get_provider(config)
        else:
            tunnel = _ControlledTunnel(failure, hold)
        disconnect = tunnel.disconnect

        async def counted_disconnect():
            self.disconnects[unique_id] += 1
            await disconnect()

        tunnel.disconnect = counted_disconnect
        return tunnel


@pytest.fixture
def tunnel_providers():
    """The provider factory every registry in the test uses; see `TunnelProviders`."""
    providers = TunnelProviders()
    with patch("app.services.tunnel_registry.get_provider", new=providers):
        yield providers
    providers.release_all()
