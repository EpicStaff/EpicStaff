"""A knowledge search spends the organisation's money, and is refused once its limit is reached."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
import httpx
import pytest
from application.ports import AbstractUnitOfWork
from domain.models import EmbeddingConfig
from foundation.cryptographer import AbstractCryptographer
from infrastructure.naive.embedders.strategies import litellm_embedder
from litestar import Litestar
from litestar.di import Provide
from presentation.rest.controllers.rag import RagController
from presentation.rest.error_handlers import get_error_handlers

from src.shared.redis_keys import (
    org_spend_by_source_key,
    org_spend_limits_key,
    org_spend_period_key,
    session_token_usage_key,
)
from src.shared.spend import counter_usd
from tests.orchestrators.conftest import CRYPTOGRAPHER, seal

ORG_ID = 7
SESSION_ID = 3
# text-embedding-ada-002 costs $0.0000001 per token in litellm's price map: 20000 tokens = $0.002.
EMBEDDING_CONFIG = EmbeddingConfig(provider="openai", model="text-embedding-ada-002")
EMBEDDED_TOKENS = 20_000
SEARCH_PATH = "/rags/naive/1/search/"


def _search_body() -> dict:
    return {
        "query": "what is indexed",
        "search_config": {"rag_strategy": "naive", "search_limit": 3, "similarity_threshold": 0.2},
        "embedding_api_key": seal("sk-embedding"),
        "org_id": ORG_ID,
        "session_id": SESSION_ID,
    }


def _client(app: Litestar) -> httpx.AsyncClient:
    # In the test's event loop, so the fake Redis and the background tasks share it.
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://knowledge")


class _NaiveRagRepo:
    async def get_embedding_config(self, rag_id: int) -> EmbeddingConfig:
        return EMBEDDING_CONFIG

    async def search_chunks(self, **kwargs) -> list:
        return []


class _UnitOfWork(AbstractUnitOfWork):
    naive_rag_repo = _NaiveRagRepo()
    graph_rag_repo = None

    async def commit(self): ...

    async def rollback(self): ...


@pytest.fixture
def redis():
    return fakeredis.FakeAsyncRedis(decode_responses=True)


@pytest.fixture
def embedding_api():
    """litellm's embedding call, the boundary to the provider's HTTP API."""
    usage = MagicMock(prompt_tokens=EMBEDDED_TOKENS)
    response = MagicMock(data=[{"embedding": [0.1, 0.2]}], usage=usage)
    mock = AsyncMock(return_value=response)
    with patch.object(litellm_embedder.litellm, "aembedding", mock):
        yield mock


def _app(redis) -> Litestar:
    return Litestar(
        route_handlers=[RagController],
        signature_types=[AbstractUnitOfWork, AbstractCryptographer],
        dependencies={
            "uow": Provide(_UnitOfWork, sync_to_thread=False),
            "cryptographer": Provide(lambda: CRYPTOGRAPHER, sync_to_thread=False),
            "redis": Provide(lambda: redis, sync_to_thread=False),
        },
        exception_handlers=get_error_handlers(),
    )


async def _search(redis):
    async with _client(_app(redis)) as client:
        return await client.post(SEARCH_PATH, json=_search_body())


async def test_a_search_under_the_limit_records_its_cost_for_the_organisation_and_the_session(
    redis, embedding_api
):
    now = datetime.now(UTC)
    await redis.hset(org_spend_limits_key(ORG_ID), mapping={"day": "1.00"})
    await redis.set(org_spend_period_key(ORG_ID, "day", now), "0.5")

    response = await _search(redis)

    assert response.status_code == 200
    assert counter_usd(await redis.get(org_spend_period_key(ORG_ID, "day", now))) == Decimal(
        "0.502"
    )
    assert counter_usd(
        await redis.hget(org_spend_by_source_key(ORG_ID, now), "knowledge_search")
    ) == Decimal("0.002")
    session_usage = await redis.hgetall(session_token_usage_key(SESSION_ID))
    assert counter_usd(session_usage["total_cost_usd"]) == Decimal("0.002")
    assert int(session_usage["prompt_tokens"]) == EMBEDDED_TOKENS


async def test_a_search_at_the_limit_is_refused_with_429_before_the_embedding_call(
    redis, embedding_api
):
    now = datetime.now(UTC)
    await redis.hset(org_spend_limits_key(ORG_ID), mapping={"day": "1.00"})
    await redis.set(org_spend_period_key(ORG_ID, "day", now), "1.0")

    response = await _search(redis)

    assert response.status_code == 429
    body = response.json()
    assert body["type"] == "client_error"
    (error,) = body["errors"]
    assert (error["code"], error["attr"]) == ("spend_limit_reached", None)
    assert {key: error["context"][key] for key in ("period", "limit_usd", "spent_usd")} == {
        "period": "day",
        "limit_usd": "1.00",
        "spent_usd": "1.000000",
    }
    assert datetime.fromisoformat(error["context"]["resets_at"]) == datetime(
        now.year, now.month, now.day, tzinfo=UTC
    ) + timedelta(days=1)
    embedding_api.assert_not_awaited()
    assert await redis.hget(org_spend_by_source_key(ORG_ID, now), "knowledge_search") is None
