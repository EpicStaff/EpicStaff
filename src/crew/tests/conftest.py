from __future__ import annotations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Generator

from dataclasses import dataclass, field

import pytest
import fakeredis
import httpx
import litellm
from litellm.caching.llm_caching_handler import LLMClientCache
from unittest.mock import patch
from services.redis_service import RedisService


fakeredis_client = fakeredis.FakeStrictRedis


@pytest.fixture
def fake_redis_service() -> Generator[RedisService, None, None]:
    with patch("services.redis_service.Redis", fakeredis_client):
        service = RedisService(
            host="127.0.0.1", port=6379, user="default", password="redis_password"
        )
        yield service


@dataclass
class FakeProviderHttp:
    """Every HTTP request a provider call sends, answered with `reply`: a response, or an
    exception the connection fails with."""

    reply: httpx.Response | Exception | None = None
    requests: list[httpx.Request] = field(default_factory=list)


@pytest.fixture
def provider_http(monkeypatch) -> FakeProviderHttp:
    """Fake the provider's HTTP reply; LiteLLM builds the request and reads the reply for real."""
    fake = FakeProviderHttp()

    async def answer(transport, request: httpx.Request) -> httpx.Response:
        fake.requests.append(request)
        if isinstance(fake.reply, Exception):
            raise fake.reply
        return httpx.Response(
            fake.reply.status_code,
            headers=fake.reply.headers,
            content=fake.reply.content,
            request=request,
        )

    # LiteLLM keeps its clients between calls and sends through aiohttp unless told not to.
    monkeypatch.setattr(litellm, "in_memory_llm_clients_cache", LLMClientCache())
    monkeypatch.setattr(litellm, "disable_aiohttp_transport", True)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", answer)
    return fake
