"""A graph RAG run that reaches the spend limit part way through stops, though graphrag hides it.

graphrag catches every exception inside its entity extractor and its global-search map
step, so a completion call refused at the limit leaves no error in the pipeline result or
the search answer. The refusal must still fail the index run and refuse the search.

The model calls are real graphrag completion models answering with litellm's
`mock_response`, so the spend is metered and checked by the service's own code. Only the
pipeline (`build_index`) and the searcher are stand-ins, built from graphrag's own
extractor and global search so the refusal is swallowed where graphrag swallows it.
"""

import asyncio
import types
from datetime import UTC, datetime

import fakeredis
import httpx
import pandas
from application.orchestrators.indexing.strategies import graph_indexer
from application.orchestrators.searching.strategies.graph_search import (
    GraphSearchOrchestrator,
    SearchSpecification,
)
from application.ports import AbstractDocumentContentReader, AbstractUnitOfWork
from application.ports.task_register import AbstractTaskRegister
from domain.enums import DocumentStatusEnum, GraphSearchMethodEnum, IndexStatusEnum
from domain.models import EmbeddingConfig, GraphPricingConfig
from foundation.cryptographer import AbstractCryptographer
from graphrag.index.operations.extract_graph.graph_extractor import GraphExtractor
from graphrag.prompts.index.extract_graph import GRAPH_EXTRACTION_PROMPT
from graphrag.query.context_builder.builders import ContextBuilderResult
from graphrag.query.structured_search.global_search.search import GlobalSearch
from graphrag_cache import CacheConfig
from graphrag_llm.completion import create_completion
from infrastructure.database.mappers.stored_failure import stored_error_message
from infrastructure.task_register import TaskRegister
from litestar import Litestar
from litestar.di import Provide
from presentation.rest.controllers.rag import RagController
from presentation.rest.error_handlers import get_error_handlers

from src.shared.redis_keys import org_spend_limits_key, org_spend_period_key
from tests.orchestrators.conftest import CRYPTOGRAPHER, seal
from tests.orchestrators.graph_output_fakes import FakeGraphRagRepo as GraphOutputRepo
from tests.orchestrators.graph_output_fakes import write_table
from tests.orchestrators.indexing.test_graph_indexer import (
    CONTENT_READER,
    FakeGraphRagRepo,
    FakeUoW,
    _embedding_provider_returning,
    _make_config,
    _new_rag,
    _text_document,
)

ORG_ID = 7
# Priced in litellm's map, so every mocked completion costs a little.
PRICING = GraphPricingConfig(
    embedding=EmbeddingConfig(provider="openai", model="text-embedding-3-small"),
    llm_provider="openai",
    llm_model="gpt-4o-mini",
)


def _client(app: Litestar) -> httpx.AsyncClient:
    # In the test's event loop, so the fake Redis and the background tasks share it.
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://knowledge")


async def _organisation_just_under_its_daily_limit():
    """A Redis where the organisation can afford one more completion call, not two."""
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    await redis.hset(org_spend_limits_key(ORG_ID), mapping={"day": "1.00"})
    await redis.set(org_spend_period_key(ORG_ID, "day", datetime.now(UTC)), "0.999995")
    return redis


def _answering(model_config, mock_response: str):
    model_config.call_args = {"mock_response": mock_response}
    return model_config


class _TaskRegister(TaskRegister):
    """The service's register, keeping the runs it starts so the test can await them."""

    def __init__(self):
        super().__init__()
        self.tasks: list[asyncio.Task] = []

    def start(self, key, work):
        task = super().start(key, work)
        self.tasks.append(task)
        return task


class _IndexUnitOfWork(FakeUoW, AbstractUnitOfWork):
    naive_rag_repo = None
    graph_rag_repo = None  # set per instance by FakeUoW

    async def rollback(self): ...


async def _extract_each_document_like_graphrag(*, config, input_documents, **kwargs):
    """graphrag's pipeline cut down to entity extraction: one completion call per document.

    graphrag's extractor logs a failed call and returns no entities, so the run reports
    every workflow as succeeded.
    """
    model = create_completion(config.completion_models["default_completion_model"])
    extractor = GraphExtractor(model=model, prompt=GRAPH_EXTRACTION_PROMPT, max_gleanings=0)
    for row in input_documents.itertuples():
        await extractor(row.text, ["person"], source_id=row.id)
    return [types.SimpleNamespace(workflow="extract_graph", error=None)]


async def test_index_run_that_reaches_the_limit_inside_graphrag_fails_the_rag(monkeypatch):
    monkeypatch.setattr(graph_indexer, "build_index", _extract_each_document_like_graphrag)
    # The vector store is sized by one embedding call before the pipeline; embedding calls
    # are never refused at the limit, so a fixed-size fake keeps the run on the spend path.
    _embedding_provider_returning(monkeypatch, 1536)
    # The run's cache would live in the S3 bucket; graphrag skips caching with "none".
    monkeypatch.setattr(
        graph_indexer, "graph_rag_cache_config", lambda rag_id, models: CacheConfig(type="none")
    )
    config = _make_config()
    _answering(config.completion_models["default_completion_model"], "<|COMPLETE|>")
    rag = _new_rag()
    documents = [_text_document(1, text="first"), _text_document(2, text="second")]
    repo = FakeGraphRagRepo(rag=rag, config=config, documents=documents, pricing=PRICING)
    redis = await _organisation_just_under_its_daily_limit()
    task_register = _TaskRegister()
    app = Litestar(
        route_handlers=[RagController],
        signature_types=[
            AbstractUnitOfWork,
            AbstractCryptographer,
            AbstractDocumentContentReader,
            AbstractTaskRegister,
        ],
        dependencies={
            "uow": Provide(lambda: _IndexUnitOfWork(repo), sync_to_thread=False),
            "cryptographer": Provide(lambda: CRYPTOGRAPHER, sync_to_thread=False),
            "content_reader": Provide(lambda: CONTENT_READER, sync_to_thread=False),
            "task_register": Provide(lambda: task_register, sync_to_thread=False),
            "redis": Provide(lambda: redis, sync_to_thread=False),
        },
        exception_handlers=get_error_handlers(),
    )

    async with _client(app) as client:
        response = await client.post(
            "/rags/graph/1/index/",
            json={
                "document_ids": [1, 2],
                "embedding_api_key": seal("sk-embedding"),
                "llm_api_key": seal("sk-llm"),
                "org_id": ORG_ID,
            },
        )
        await asyncio.gather(*task_register.tasks, return_exceptions=True)

    assert response.status_code == 202
    # The text django_app stores in the RAG's error_message column and shows the user.
    assert (rag.status, stored_error_message(rag)) == (IndexStatusEnum.FAILED, "Spend limit reached")
    assert DocumentStatusEnum.COMPLETED not in {status for _ids, status in repo.status_updates}


class _TwoReportBatches:
    """Global search's context: two batches of community reports, one map call each."""

    async def build_context(self, **kwargs) -> ContextBuilderResult:
        return ContextBuilderResult(
            context_chunks=["report batch one", "report batch two"], context_records={}
        )


async def _global_search_like_graphrag(*, query, config, **kwargs):
    """graphrag's global search over two report batches, mapped one after the other.

    A failed map call counts as a batch with nothing relevant, so a refused call turns
    into graphrag's canned no-data answer.
    """
    model = create_completion(config.completion_models["default_completion_model"])
    search = GlobalSearch(
        model=model,
        context_builder=_TwoReportBatches(),
        tokenizer=model.tokenizer,
        json_mode=False,  # as graphrag's own search factory builds it
        concurrent_coroutines=1,
    )
    answer = "".join([text async for text in search.stream_search(query)])
    return answer, {}


class _AnsweringGraphOutputRepo(GraphOutputRepo):
    async def get_config(self, rag_id: int):
        config = await super().get_config(rag_id)
        # Every map call finds no relevant points.
        _answering(config.completion_models["default_completion_model"], '{"points": []}')
        return config


class _SearchUnitOfWork(AbstractUnitOfWork):
    def __init__(self, repo):
        self._repo = repo

    @property
    def graph_rag_repo(self):
        return self._repo

    @property
    def naive_rag_repo(self):
        return None

    async def __aenter__(self):
        return self

    async def commit(self): ...

    async def rollback(self): ...


async def test_graph_search_that_reaches_the_limit_inside_graphrag_is_refused_with_429(
    monkeypatch, tmp_path
):
    method = GraphSearchMethodEnum.GLOBAL
    real_spec = GraphSearchOrchestrator._SEARCH_MAP[method]
    monkeypatch.setitem(
        GraphSearchOrchestrator._SEARCH_MAP,
        method,
        SearchSpecification(
            searcher=_global_search_like_graphrag,
            config_field=real_spec.config_field,
            config_model=real_spec.config_model,
            # The stand-in searcher builds its own context, so no index table is read.
            required_files=[],
            extra_kwargs={},
        ),
    )
    # The index exists: graph search refuses a RAG without its entities table.
    write_table(tmp_path, "entities", pandas.DataFrame({"id": [1]}))
    repo = _AnsweringGraphOutputRepo(tmp_path, PRICING)
    redis = await _organisation_just_under_its_daily_limit()
    app = Litestar(
        route_handlers=[RagController],
        signature_types=[AbstractUnitOfWork, AbstractCryptographer],
        dependencies={
            "uow": Provide(lambda: _SearchUnitOfWork(repo), sync_to_thread=False),
            "cryptographer": Provide(lambda: CRYPTOGRAPHER, sync_to_thread=False),
            "redis": Provide(lambda: redis, sync_to_thread=False),
        },
        exception_handlers=get_error_handlers(),
    )

    async with _client(app) as client:
        response = await client.post(
            "/rags/graph/1/search/",
            json={
                "query": "what is indexed",
                "search_config": {"rag_strategy": "graph", "method": "global"},
                "embedding_api_key": seal("sk-embedding"),
                "llm_api_key": seal("sk-llm"),
                "org_id": ORG_ID,
            },
        )

    assert response.status_code == 429
    (error,) = response.json()["errors"]
    assert error["code"] == "spend_limit_reached"
