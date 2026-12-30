import asyncio
import json
import os
import sys
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fakeredis import FakeAsyncRedis
from loguru import logger

# app.core.settings reads the process environment when it is imported and exits
# when a required variable is missing, so these must be set before that import.
# The service gets them from docker compose; setdefault leaves a developer's own
# values (or an exported src/.env) in charge.
for _variable, _value in {
    "WEBHOOK_PORT": "8009",
    "WEBHOOK_MONITORING_PORT": "29107",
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
from app.services.redis_service import RedisService, get_redis_service
from app.services.trigger_config_listener import (
    TriggerConfigListener,
    get_trigger_config_listener,
)
from app.services.trigger_registry import TriggerRegistry, get_trigger_registry
from transport_secrets import TRANSPORT_KEY
from trigger_sets import serve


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
def trigger_registry():
    return TriggerRegistry()


@pytest.fixture
def trigger_config_listener(redis_service, trigger_registry):
    """A listener that is never run: healthy until it has been unsynced too long."""
    return TriggerConfigListener(redis_service, trigger_registry)


@pytest.fixture
async def unsynced_client(redis_service, trigger_registry, trigger_config_listener):
    """HTTP client for the app before Django's first config set reached the registry.

    No lifespan runs, so no listener starts.
    """
    app = create_app()
    app.dependency_overrides[get_redis_service] = lambda: redis_service
    app.dependency_overrides[get_trigger_registry] = lambda: trigger_registry
    app.dependency_overrides[get_trigger_config_listener] = lambda: trigger_config_listener
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://webhook") as http_client:
        yield http_client


@pytest.fixture
async def client(unsynced_client, trigger_registry):
    """HTTP client for the app once Django's first config set, an empty one, was applied;
    tests serve their triggers on `trigger_registry` themselves (see `trigger_sets.serve`)."""
    serve(trigger_registry)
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
        patch("app.main.TriggerConfigListener.run", new=AsyncMock()),
    ):
        yield close_redis_connection


@pytest.fixture
async def logging_as_run_configures_it():
    """Configure the global loguru logger by running `run.main()` with the server stubbed,
    so tests log through the production configuration.

    Yields the list of formatted log lines a capturing sink receives. Teardown removes every
    sink, replaces the escaping patcher `main()` installed with a no-op one, and adds back a
    plain stderr sink, so later tests log unescaped as with loguru's default setup.
    `configure(patcher=None)` would not do it: loguru skips a `None` patcher and keeps the
    previous one.
    """
    import run

    with patch.object(run.uvicorn, "Server") as server:
        server.return_value.serve = AsyncMock()
        await run.main()
    logged: list[str] = []
    logger.add(logged.append, format="{message}")
    try:
        yield logged
    finally:
        logger.remove()
        logger.configure(patcher=lambda record: None)
        logger.add(sys.stderr)
