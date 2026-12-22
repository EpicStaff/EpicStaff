"""Indexing spends the organisation's money, and stops once the organisation reaches its limit."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
import httpx
from application.ports import (
    AbstractDocumentContentReader,
    AbstractUnitOfWork,
)
from application.ports.task_register import AbstractTaskRegister
from domain.enums import DocumentStatusEnum, IndexStatusEnum
from domain.models import Document, EmbeddingConfig, Rag
from foundation.cryptographer import AbstractCryptographer
from infrastructure.database.mappers.stored_failure import stored_error_message
from infrastructure.naive.embedders.strategies import litellm_embedder
from infrastructure.task_register import TaskRegister
from litestar import Litestar
from litestar.di import Provide
from presentation.rest.controllers.rag import RagController
from presentation.rest.error_handlers import get_error_handlers

from src.shared.redis_keys import org_spend_by_source_key, org_spend_limits_key
from src.shared.spend import counter_usd
from tests.fakes.document_content_reader import FakeDocumentContentReader
from tests.orchestrators.conftest import CRYPTOGRAPHER, seal
from tests.orchestrators.indexing.test_naive_indexer import (
    PARAGRAPH_CONFIG,
    FakeNaiveRagRepo,
    FakeUoW,
)

ORG_ID = 7
# text-embedding-ada-002 costs $0.0000001 per token in litellm's price map: 20000 tokens = $0.002.
EMBEDDING_CONFIG = EmbeddingConfig(provider="openai", model="text-embedding-ada-002")
EMBEDDED_TOKENS = 20_000



def _client(app: Litestar) -> httpx.AsyncClient:
    # In the test's event loop, so the fake Redis and the background tasks share it.
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://knowledge")


class _UnitOfWork(FakeUoW, AbstractUnitOfWork):
    naive_rag_repo = None  # set per instance by FakeUoW
    graph_rag_repo = None

    async def rollback(self): ...


class _CapturingTaskRegister(TaskRegister):
    """The service's register, keeping the runs it starts so the test can await them."""

    def __init__(self):
        super().__init__()
        self.tasks: list[asyncio.Task] = []

    def start(self, key, work):
        task = super().start(key, work)
        self.tasks.append(task)
        return task


async def test_indexing_stops_at_the_limit_and_fails_the_rag_with_the_spend_already_recorded():
    # Three chunks at $0.002 each; the day limit is reached once two are embedded.
    document = Document(
        id=11,
        name="doc.txt",
        content_key="documents/11",
        status=DocumentStatusEnum.NEW,
        config=PARAGRAPH_CONFIG,
    )
    rag = Rag(id=1, status=IndexStatusEnum.NEW, indexing_document_ids=set())
    repo = FakeNaiveRagRepo(documents=[document], rag=rag, embedding_config=EMBEDDING_CONFIG)
    content_reader = FakeDocumentContentReader({"documents/11": b"alpha\n\nbeta\n\ngamma"})
    task_register = _CapturingTaskRegister()
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    await redis.hset(org_spend_limits_key(ORG_ID), mapping={"day": "0.004"})
    embedding_api = AsyncMock(
        return_value=MagicMock(
            data=[{"embedding": [0.1, 0.2]}], usage=MagicMock(prompt_tokens=EMBEDDED_TOKENS)
        )
    )
    app = Litestar(
        route_handlers=[RagController],
        signature_types=[
            AbstractUnitOfWork,
            AbstractCryptographer,
            AbstractDocumentContentReader,
            AbstractTaskRegister,
        ],
        dependencies={
            "uow": Provide(lambda: _UnitOfWork(repo), sync_to_thread=False),
            "cryptographer": Provide(lambda: CRYPTOGRAPHER, sync_to_thread=False),
            "content_reader": Provide(lambda: content_reader, sync_to_thread=False),
            "task_register": Provide(lambda: task_register, sync_to_thread=False),
            "redis": Provide(lambda: redis, sync_to_thread=False),
        },
        exception_handlers=get_error_handlers(),
    )

    with patch.object(litellm_embedder.litellm, "aembedding", embedding_api):
        async with _client(app) as client:
            response = await client.post(
                "/rags/naive/1/index/",
                json={
                    "document_ids": [11],
                    "embedding_api_key": seal("sk-embedding"),
                    "org_id": ORG_ID,
                },
            )
            await asyncio.gather(*task_register.tasks, return_exceptions=True)

    assert response.status_code == 202
    assert embedding_api.await_count == 2
    spent = await redis.hget(org_spend_by_source_key(ORG_ID, datetime.now(UTC)), "knowledge_indexing")
    assert counter_usd(spent) == Decimal("0.004")
    # The text django_app stores in the RAG's error_message column and shows the user.
    assert (rag.status, stored_error_message(rag)) == (IndexStatusEnum.FAILED, "Spend limit reached")
