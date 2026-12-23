"""Fixtures shared by the infrastructure tests."""

import functools
from collections.abc import Iterator
from types import SimpleNamespace

import httpx
import pytest

from infrastructure.providers.elevenlabs import elevenlabs_agent_provisioner as provisioner_module
from infrastructure.providers.elevenlabs.elevenlabs_agent_provisioner import ElevenLabsAgentProvisioner
from tests.infrastructure.providers.elevenlabs_fakes import FakeElevenLabs, FakeRedis
from utils.singleton_meta import SingletonMeta


@pytest.fixture
def fake_api(monkeypatch) -> FakeElevenLabs:
    api = FakeElevenLabs()
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        provisioner_module.httpx,
        "AsyncClient",
        functools.partial(real_async_client, transport=httpx.MockTransport(api.handle)),
    )
    return api


@pytest.fixture
def provisioner() -> Iterator[ElevenLabsAgentProvisioner]:
    # The provisioner is a process-wide singleton; drop it so each test gets an empty cache.
    SingletonMeta._instances.pop(ElevenLabsAgentProvisioner, None)
    redis_service = SimpleNamespace(aioredis_client=FakeRedis())
    yield ElevenLabsAgentProvisioner(redis_service)
    SingletonMeta._instances.pop(ElevenLabsAgentProvisioner, None)
