import asyncio
import hashlib
import types
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

import pandas
import pytest
from application.commands import RunIndex
from application.orchestrators.indexing.strategies import graph_indexer
from application.orchestrators.indexing.strategies.graph_indexer import GraphIndexOrchestrator
from domain.enums import DocumentStatusEnum, IndexStatusEnum, KnowledgeErrorCode, SlotEnum
from domain.errors import (
    ContentStorageUnavailableError,
    DocumentContentMissingError,
    DocumentNotFoundError,
    EmbeddingError,
    GraphRagConfigNotFoundError,
    InvalidChunkingConfigError,
    RagNotFoundError,
    SecretDecryptError,
)
from domain.models import EmbeddingConfig, GraphDocument, GraphPricingConfig, IndexingFailure, Rag
from domain.usage import IndexingRunUsage
from graphrag.config.models.graph_rag_config import GraphRagConfig
from graphrag_llm.config import ModelConfig
from graphrag_llm.types import LLMEmbeddingResponse
from infrastructure.graphrag import vector_stores
from infrastructure.graphrag.vector_stores import create_vector_store_config
from loguru import logger
from tests.fakes.document_content_reader import FakeDocumentContentReader
from tests.orchestrators.conftest import CRYPTOGRAPHER, seal, sealed_marker

# Files of the documents `_text_document` builds, under keys unique to each call.
_STORED_FILES: dict[str, bytes] = {}
CONTENT_READER = FakeDocumentContentReader(_STORED_FILES)


def _result(workflow: str, error: BaseException | None = None) -> types.SimpleNamespace:
    """Minimal stand-in for PipelineRunResult — only .workflow and .error are used."""
    return types.SimpleNamespace(workflow=workflow, error=error)


def _new_rag(rag_id: int = 1) -> Rag:
    return Rag(id=rag_id, status=IndexStatusEnum.NEW, indexing_document_ids=set())


def _embedding_model() -> ModelConfig:
    return ModelConfig(
        model_provider="openai", model="text-embedding-3-small", api_key="set-by-request"
    )


def _completion_model() -> ModelConfig:
    return ModelConfig(model_provider="openai", model="gpt-4o", api_key="set-by-request")


def _graphrag_config() -> GraphRagConfig:
    """A real GraphRagConfig shaped as the repository loads it, before a request reaches it.

    graphrag's own validator fills `vector_store.index_schema` with one schema per embedded
    field, each sized from the stored vector store config.
    """
    return GraphRagConfig(
        completion_models={"default_completion_model": _completion_model()},
        embedding_models={"default_embedding_model": _embedding_model()},
        vector_store=create_vector_store_config(rag_id=1, subdir="a"),
    )


class _FakeEmbeddingModel:
    """Stands in for a graphrag_llm embedding model: every vector it returns has `size` floats.

    Given an `error`, every call raises it instead, as a provider that refuses the call.
    """

    def __init__(self, model_config: ModelConfig, size: int, error: Exception | None = None):
        self.model_config = model_config
        self._size = size
        self._error = error

    async def embedding_async(self, *, input: list[str], **kwargs) -> LLMEmbeddingResponse:
        if self._error is not None:
            raise self._error
        return LLMEmbeddingResponse(
            object="list",
            model=self.model_config.model,
            data=[
                {"object": "embedding", "index": index, "embedding": [0.5] * self._size}
                for index, _ in enumerate(input)
            ],
            usage={"prompt_tokens": len(input), "total_tokens": len(input)},
        )


def _embedding_provider_returning(
    monkeypatch, size: int, error: Exception | None = None
) -> list[_FakeEmbeddingModel]:
    """Make the embedding models the vector store is sized from return `size`-long vectors.

    Given an `error`, the models raise it instead. Returns the models created, so a test can
    see which model config was asked.
    """
    created: list[_FakeEmbeddingModel] = []

    def create_embedding(model_config: ModelConfig, *args, **kwargs) -> _FakeEmbeddingModel:
        created.append(_FakeEmbeddingModel(model_config, size, error))
        return created[-1]

    monkeypatch.setattr(vector_stores, "create_embedding", create_embedding)
    return created


@pytest.fixture(autouse=True)
def _embedding_provider(monkeypatch) -> None:
    """No test in this file reaches a real embedding provider."""
    _embedding_provider_returning(monkeypatch, 1536)


def _make_config(
    *,
    input_storage=None,
    output_storage=None,
    update_output_storage=None,
    chunk_size: int = 1200,
    chunk_overlap: int = 100,
) -> types.SimpleNamespace:
    """Build a fake GraphRagConfig-like object with real models, as the repository loads it."""
    embedding_model = _embedding_model()
    completion_model = _completion_model()
    return types.SimpleNamespace(
        input_storage=input_storage,
        output_storage=output_storage,
        update_output_storage=update_output_storage,
        vector_store=_graphrag_config().vector_store,
        chunking=types.SimpleNamespace(size=chunk_size, overlap=chunk_overlap),
        embedding_models={"default_embedding_model": embedding_model},
        completion_models={"default_completion_model": completion_model},
    )


def _completed_rag(rag_id: int = 1) -> Rag:
    return Rag(id=rag_id, status=IndexStatusEnum.COMPLETED, indexing_document_ids=set())


def _text_document(doc_id: int, *, status: str = "new", text: str = "hello world") -> GraphDocument:
    """A text file of the RAG, stored for the content reader, with a controllable status."""
    content_key = f"documents/test/{uuid4().hex}"
    _STORED_FILES[content_key] = text.encode()
    return GraphDocument(
        id=doc_id,
        name=f"doc_{doc_id}.txt",
        extension=".txt",
        content_key=content_key,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status=status,
    )


def _make_request(document_ids: frozenset[int], rag_id: int = 1, **command_fields) -> RunIndex:
    return RunIndex(
        **{
            "rag_id": rag_id,
            "document_ids": document_ids,
            "embedding_api_key": seal("sk-test"),
            "llm_api_key": seal("sk-llm"),
            **command_fields,
        }
    )


_PRICING = GraphPricingConfig(
    embedding=EmbeddingConfig(provider="openai", model="text-embedding-3-small"),
    llm_provider="openai",
    llm_model="gpt-4o-mini",
)


class FakeGraphRagRepo:
    """In-memory repo for the GraphIndexer flow."""

    def __init__(
        self,
        *,
        rag: Rag | None,
        config: object | None,
        documents: list[GraphDocument],
        has_indexed_db: bool = False,
        other_document_statuses: dict[int, str] | None = None,
        get_rag_raises: BaseException | None = None,
        get_documents_raises: BaseException | None = None,
        pricing: GraphPricingConfig | None = None,
    ):
        self._pricing = pricing or _PRICING
        self.usage_runs: list[IndexingRunUsage] = []
        self._rag = rag
        self._config = config
        self._documents = documents
        self._has_indexed_db = has_indexed_db
        self._get_rag_raises = get_rag_raises
        self._get_documents_raises = get_documents_raises

        self.rag_status_log: list[IndexStatusEnum] = []
        self.rag_slot_log: list[SlotEnum | None] = []
        self.status_updates: list[tuple[frozenset[int], str]] = []
        self.indexed_content_hashes: dict[int, str | None] = {}
        self.build_index_call_count: int = 0
        self._document_statuses: dict[int, str] = dict(other_document_statuses or {})
        self.get_config_calls: list[tuple[int, SlotEnum | None]] = []
        # What the run did, in order, with the unit of work's begin/commit/end.
        self.events: list = []

    async def get_rag(self, rag_id: int, *, for_update: bool = False) -> Rag | None:
        self.events.append(("get_rag", for_update))
        if self._get_rag_raises is not None:
            raise self._get_rag_raises
        return self._rag

    async def get_pricing_config(self, rag_id: int) -> GraphPricingConfig:
        return self._pricing

    async def add_indexing_usage(self, rag_id: int, run: IndexingRunUsage) -> None:
        self.usage_runs.append(run)

    async def get_config(self, rag_id: int, slot: SlotEnum | None = None) -> object | None:
        self.get_config_calls.append((rag_id, slot))
        return self._config

    async def get_documents(self, rag_id: int, ids: frozenset[int]) -> list[GraphDocument]:
        if self._get_documents_raises is not None:
            raise self._get_documents_raises
        return [d for d in self._documents if d.id in ids]

    async def has_indexed_document(self, rag_id: int) -> bool:
        return self._has_indexed_db

    async def get_indexed_documents_excluding(
        self, rag_id: int, ids: frozenset[int]
    ) -> list[GraphDocument]:
        return [d for d in self._documents if d.id not in ids]

    async def update_rag(self, rag: Rag) -> None:
        self.events.append(("update_rag", rag.status, frozenset(rag.indexing_document_ids)))
        if not self.rag_status_log or self.rag_status_log[-1] != rag.status:
            self.rag_status_log.append(rag.status)
        self.rag_slot_log.append(rag.slot)

    async def update_status_of_documents(
        self,
        rag_id: int,
        ids: frozenset[int],
        status: Literal["new", "completed", "failed"],
    ) -> None:
        self.events.append(("update_status_of_documents", status))
        self.status_updates.append((frozenset(ids), status))
        for doc_id in ids:
            self._document_statuses[doc_id] = status

    async def record_indexed_content_hashes(
        self, rag_id: int, content_hashes: dict[int, str | None]
    ) -> None:
        self.events.append(("record_indexed_content_hashes", frozenset(content_hashes)))
        self.indexed_content_hashes.update(content_hashes)

    async def has_completed_document(self, rag_id: int) -> bool:
        return any(s == DocumentStatusEnum.COMPLETED for s in self._document_statuses.values())

    async def has_failed_document(self, rag_id: int) -> bool:
        return any(s == DocumentStatusEnum.FAILED for s in self._document_statuses.values())

    async def has_outdated_document(self, rag_id: int) -> bool:
        return any(s == DocumentStatusEnum.OUTDATED for s in self._document_statuses.values())


class FakeUoW:
    """In-memory unit of work — re-enterable (GraphIndexer opens it many times)."""

    def __init__(self, repo: FakeGraphRagRepo):
        self.graph_rag_repo = repo

    async def __aenter__(self):
        self.graph_rag_repo.events.append("begin")
        return self

    async def __aexit__(self, *exc):
        self.graph_rag_repo.events.append("end")
        return False

    async def commit(self):
        self.graph_rag_repo.events.append("commit")


async def test_index_builds_the_graph_from_the_documents_and_completes_the_rag(monkeypatch):
    rag = _new_rag()
    doc_a = _text_document(1, text="first document text")
    doc_b = _text_document(2, text="second document text")
    config = _make_config()
    repo = FakeGraphRagRepo(rag=rag, config=config, documents=[doc_a, doc_b])
    uow = FakeUoW(repo)

    captured: dict = {}

    async def fake_build_index(**kwargs):
        captured.update(kwargs)
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    request = _make_request(frozenset({1, 2}))
    await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)

    assert captured["config"] is config
    assert config.embedding_models["default_embedding_model"].api_key == "sk-test"
    assert config.completion_models["default_completion_model"].api_key == "sk-llm"
    assert repo.rag_status_log == [IndexStatusEnum.PROCESSING, IndexStatusEnum.COMPLETED]
    assert repo.status_updates == [(frozenset({1, 2}), DocumentStatusEnum.COMPLETED)]
    # The graph remembers the content it was built from, so an edit undone can undo the outdating.
    assert repo.indexed_content_hashes == {1: doc_a.content_hash, 2: doc_b.content_hash}
    assert rag.indexing_document_ids == set()

    df: pandas.DataFrame = captured["input_documents"]
    assert isinstance(df, pandas.DataFrame)
    assert len(df) == 2
    row_ids = set(df["id"].tolist())
    assert row_ids == {"1", "2"}
    row_texts = set(df["text"].tolist())
    assert row_texts == {"first document text", "second document text"}


@pytest.mark.parametrize("embedding_size", [768, 1024])
async def test_the_vector_store_is_sized_to_the_vectors_the_embedding_model_returns(
    monkeypatch, embedding_size
):
    """A model whose vectors are not the stored size must not fail graphrag's vector load."""
    probed_models = _embedding_provider_returning(monkeypatch, embedding_size)
    config = _graphrag_config()
    repo = FakeGraphRagRepo(rag=_new_rag(), config=config, documents=[_text_document(7)])
    sizes_seen_by_build_index: list[tuple[int, dict[str, int]]] = []

    async def fake_build_index(*, config, **kwargs):
        # Copied now: graphrag creates the vector tables during build_index, so the sizes
        # it sees when called are the ones that count, not what the config holds afterwards.
        vector_store = config.vector_store
        sizes_seen_by_build_index.append(
            (
                vector_store.vector_size,
                {name: schema.vector_size for name, schema in vector_store.index_schema.items()},
            )
        )
        return [_result("generate_text_embeddings")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
        _make_request(frozenset({7}))
    )

    assert sizes_seen_by_build_index == [
        (
            embedding_size,
            {
                "text_unit_text": embedding_size,
                "community_full_content": embedding_size,
                "entity_description": embedding_size,
            },
        )
    ]
    # The size is asked of the model with the request's key, as graphrag will call it.
    assert {model.model_config.api_key for model in probed_models} == {"sk-test"}


@pytest.mark.parametrize(
    ("probe_size", "probe_error"),
    [
        (1536, Exception("Incorrect API key provided: sk-test")),
        (0, None),
    ],
    ids=["probe-call-raises", "probe-returns-empty-vector"],
)
async def test_an_embedding_model_that_cannot_be_sized_fails_the_rag_without_the_key(
    monkeypatch, probe_size, probe_error
):
    _embedding_provider_returning(monkeypatch, probe_size, probe_error)
    rag = _new_rag()
    repo = FakeGraphRagRepo(rag=rag, config=_graphrag_config(), documents=[_text_document(7)])
    build_index_calls = []

    async def fake_build_index(**kwargs):
        build_index_calls.append(kwargs)
        return [_result("generate_text_embeddings")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    with pytest.raises(EmbeddingError):
        await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
            _make_request(frozenset({7}))
        )

    assert build_index_calls == []
    assert repo.rag_status_log == [IndexStatusEnum.PROCESSING, IndexStatusEnum.FAILED]
    assert rag.failure.code == KnowledgeErrorCode.EMBEDDING_FAILED
    assert "sk-test" not in repr(rag.failure.fields)


async def test_reindex_claims_its_documents_and_reads_every_file_in_one_transaction(
    monkeypatch,
):
    """Files of documents the run reads but does not take are read before the claim commits.

    Once it commits, an edit in django_app may replace those files.
    """
    _rag, _config, repo, uow, request = _make_full_reindex_setup()
    _make_slot_monkeypatches(monkeypatch)

    async def fake_build_index(**kwargs):
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)
    reader = FakeDocumentContentReader(_STORED_FILES, events=repo.events)

    await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, reader).execute(request)

    claim = repo.events[: repo.events.index("end") + 1]
    assert claim == [
        "begin",
        ("get_rag", True),
        "read",
        "read",
        ("update_rag", IndexStatusEnum.PROCESSING, frozenset({10})),
        "commit",
        "end",
    ]


@pytest.mark.parametrize(
    "rag_completed, request_has_completed_doc, expected_is_update_run",
    [
        (True, False, True),
        (True, True, False),
        (False, False, False),
        (False, True, False),
    ],
    ids=[
        "rag_completed_request_new_docs_expect_update",
        "rag_completed_request_has_completed_doc_expect_no_update",
        "rag_new_request_new_docs_expect_no_update",
        "rag_new_request_has_completed_doc_expect_no_update",
    ],
)
async def test_is_update_run_computed_correctly(
    monkeypatch,
    rag_completed: bool,
    request_has_completed_doc: bool,
    expected_is_update_run: bool,
):
    rag = _completed_rag() if rag_completed else _new_rag()
    rag.slot = SlotEnum.A
    doc_status = "completed" if request_has_completed_doc else "new"
    document = _text_document(10, status=doc_status)
    config = _make_config()
    repo = FakeGraphRagRepo(rag=rag, config=config, documents=[document])
    uow = FakeUoW(repo)
    _make_slot_monkeypatches(monkeypatch)

    captured_is_update_run: list[bool] = []

    async def fake_build_index(**kwargs):
        captured_is_update_run.append(kwargs["is_update_run"])
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    request = _make_request(frozenset({10}))
    await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)

    assert captured_is_update_run == [expected_is_update_run]


async def test_indexing_errors_raise_exception_group_and_mark_rag_failed(monkeypatch):
    rag = _new_rag()
    document = _text_document(7)
    config = _make_config()
    repo = FakeGraphRagRepo(rag=rag, config=config, documents=[document])
    uow = FakeUoW(repo)

    async def fake_build_index(**kwargs):
        return [
            _result("extract_graph", ValueError("boom")),
            _result("cluster_graph"),  # success — only the error one matters
        ]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    request = _make_request(frozenset({7}))

    with pytest.raises(ExceptionGroup):
        await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)

    assert repo.status_updates == [(frozenset({7}), DocumentStatusEnum.FAILED)]
    assert repo.indexed_content_hashes == {}
    assert repo.rag_status_log == [IndexStatusEnum.PROCESSING, IndexStatusEnum.FAILED]


async def test_failed_workflows_store_a_fixed_fact_and_log_every_raw_error(monkeypatch):
    rag = _new_rag()
    repo = FakeGraphRagRepo(rag=rag, config=_make_config(), documents=[_text_document(7)])

    async def fake_build_index(**kwargs):
        return [
            _result("extract_graph", ValueError("LLM answered 429: quota for org-abc exceeded")),
            _result("embed_text", OSError("lancedb path /srv/rag_1 is read-only")),
        ]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)
    logged: list[str] = []
    sink_id = logger.add(logged.append, level="DEBUG", diagnose=False)
    try:
        with pytest.raises(ExceptionGroup):
            await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
                _make_request(frozenset({7}))
            )
    finally:
        logger.remove(sink_id)

    assert rag.status == IndexStatusEnum.FAILED
    assert rag.failure == IndexingFailure(code=KnowledgeErrorCode.UNEXPECTED_ERROR)
    log = "".join(logged)
    assert "RunIndex(rag_id=1, document_ids=frozenset({7})," in log
    assert "ValueError: LLM answered 429: quota for org-abc exceeded" in log
    assert "OSError: lancedb path /srv/rag_1 is read-only" in log


async def test_missing_rag_raises_and_marks_nothing(monkeypatch):
    repo = FakeGraphRagRepo(rag=None, config=object(), documents=[])
    uow = FakeUoW(repo)

    build_index_called = []

    async def fake_build_index(**kwargs):
        build_index_called.append(True)
        return []

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    request = _make_request(frozenset({1}))

    with pytest.raises(RagNotFoundError):
        await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)

    assert repo.rag_status_log == []
    assert build_index_called == []


async def test_missing_config_marks_rag_failed_and_reraises(monkeypatch):
    rag = _new_rag()
    document = _text_document(5)
    repo = FakeGraphRagRepo(rag=rag, config=None, documents=[document])
    uow = FakeUoW(repo)

    build_index_called = []

    async def fake_build_index(**kwargs):
        build_index_called.append(True)
        return []

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    request = _make_request(frozenset({5}))

    with pytest.raises(GraphRagConfigNotFoundError):
        await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)

    assert repo.rag_status_log == [IndexStatusEnum.FAILED]
    assert build_index_called == []
    assert repo.status_updates == []


async def test_no_documents_marks_rag_failed_and_reraises(monkeypatch):
    rag = _new_rag()
    repo = FakeGraphRagRepo(rag=rag, config=object(), documents=[])
    uow = FakeUoW(repo)

    build_index_called = []

    async def fake_build_index(**kwargs):
        build_index_called.append(True)
        return []

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)
    request = _make_request(frozenset({99}))

    with pytest.raises(DocumentNotFoundError):
        await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)

    assert repo.rag_status_log == [IndexStatusEnum.FAILED]
    assert build_index_called == []


async def test_cancellation_while_building_marks_rag_cancelled(monkeypatch):
    rag = _new_rag()
    repo = FakeGraphRagRepo(rag=rag, config=_make_config(), documents=[_text_document(7)])

    async def cancelled_build_index(**kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(graph_indexer, "build_index", cancelled_build_index)

    with pytest.raises(asyncio.CancelledError):
        await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
            _make_request(frozenset({7}))
        )

    assert repo.rag_status_log == [IndexStatusEnum.PROCESSING, IndexStatusEnum.CANCELLED]
    assert repo.status_updates == []
    assert rag.indexing_document_ids == set()


async def test_successful_run_stamps_the_rag_as_indexed(monkeypatch):
    rag = _new_rag()
    repo = FakeGraphRagRepo(rag=rag, config=_make_config(), documents=[_text_document(7)])

    async def fake_build_index(**kwargs):
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)
    started = datetime.now(UTC)

    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
        _make_request(frozenset({7}))
    )

    assert started <= rag.indexed_at <= datetime.now(UTC)


EARLIER_INDEX = datetime(2026, 1, 15, 9, 30, tzinfo=UTC)


async def _failing_build_index(**kwargs):
    return [_result("extract_graph", ValueError("boom"))]


async def _cancelled_build_index(**kwargs):
    raise asyncio.CancelledError()


@pytest.mark.parametrize(
    ("build_index", "raised"),
    [
        (_failing_build_index, ExceptionGroup),
        (_cancelled_build_index, asyncio.CancelledError),
    ],
    ids=["failed", "cancelled"],
)
async def test_unfinished_run_keeps_the_rag_indexed_at_of_the_earlier_index(
    monkeypatch, build_index, raised
):
    """A run that adds a document and does not finish leaves the earlier index usable."""
    rag = Rag(
        id=1,
        status=IndexStatusEnum.COMPLETED,
        indexing_document_ids=set(),
        indexed_at=EARLIER_INDEX,
    )
    repo = FakeGraphRagRepo(rag=rag, config=_make_config(), documents=[_text_document(7)])
    monkeypatch.setattr(graph_indexer, "build_index", build_index)

    with pytest.raises(raised):
        await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
            _make_request(frozenset({7}))
        )

    assert rag.indexed_at == EARLIER_INDEX


async def test_graph_rag_never_resolves_to_partial_when_failed_doc_exists(monkeypatch):
    rag = _new_rag()
    document = _text_document(7)
    config = _make_config()
    repo = FakeGraphRagRepo(
        rag=rag,
        config=config,
        documents=[document],
        other_document_statuses={99: DocumentStatusEnum.FAILED},
    )
    uow = FakeUoW(repo)

    async def fake_build_index(**kwargs):
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    request = _make_request(frozenset({7}))
    await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)
    assert rag.status == IndexStatusEnum.COMPLETED
    assert IndexStatusEnum.PARTIAL not in repo.rag_status_log


async def test_outdated_doc_keeps_rag_outdated_and_preserves_reasons(monkeypatch):
    rag = _new_rag()
    rag.outdated_reasons = {"doc_99": "source_changed"}
    document = _text_document(7)
    config = _make_config()
    repo = FakeGraphRagRepo(
        rag=rag,
        config=config,
        documents=[document],
        other_document_statuses={99: DocumentStatusEnum.OUTDATED},
    )
    uow = FakeUoW(repo)

    async def fake_build_index(**kwargs):
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    request = _make_request(frozenset({7}))
    await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)

    assert rag.status == IndexStatusEnum.OUTDATED
    assert rag.outdated_reasons == {"doc_99": "source_changed"}


async def test_outdated_reasons_cleared_when_no_outdated_document_remains(monkeypatch):
    rag = _new_rag()
    rag.outdated_reasons = {"x": "y"}
    document = _text_document(7)
    config = _make_config()
    repo = FakeGraphRagRepo(rag=rag, config=config, documents=[document])
    uow = FakeUoW(repo)

    async def fake_build_index(**kwargs):
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    request = _make_request(frozenset({7}))
    await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)

    assert rag.outdated_reasons == {}
    assert rag.status == IndexStatusEnum.COMPLETED


def _make_slot_monkeypatches(monkeypatch) -> list[str]:
    """Replace graphrag's S3 storage; returns the prefixes of every storage cleared."""
    cleared_prefixes: list[str] = []

    class FakeStorage:
        def __init__(self, config):
            self.prefix = config.prefix

        async def clear(self):
            cleared_prefixes.append(self.prefix)

    monkeypatch.setattr(graph_indexer, "create_storage", FakeStorage)
    return cleared_prefixes


def _make_full_reindex_setup(*, rag_slot: SlotEnum = SlotEnum.A):
    """
    Return (rag, config, repo, uow, request) for a full-reindex scenario:
    - rag is COMPLETED with rag.slot = rag_slot
    - request contains a single doc (id=10) whose status is 'completed'
    This combination triggers the full-reindex branch in on_execute.

    The config is a sentinel that the fake repo returns; the orchestrator no longer
    mutates it — instead it requests a fresh config for the target slot via get_config.
    """
    rag = _completed_rag(rag_id=1)
    rag.slot = rag_slot
    config = _make_config()
    completed_doc = _text_document(10, status="completed")
    extra_doc = _text_document(20, status="new")
    repo = FakeGraphRagRepo(rag=rag, config=config, documents=[completed_doc, extra_doc])
    uow = FakeUoW(repo)
    request = _make_request(frozenset({10}))

    return rag, config, repo, uow, request


@pytest.mark.parametrize(
    ("current_slot", "target_slot"),
    [(SlotEnum.A, SlotEnum.B), (SlotEnum.B, SlotEnum.A)],
    ids=["a-to-b", "b-to-a"],
)
async def test_full_reindex_builds_into_the_other_slot_then_switches_and_clears_the_old_one(
    monkeypatch, current_slot, target_slot
):
    rag, config, repo, uow, request = _make_full_reindex_setup(rag_slot=current_slot)
    cleared_prefixes = _make_slot_monkeypatches(monkeypatch)
    captured: dict = {}

    async def fake_build_index(**kwargs):
        captured.update(kwargs)
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)

    assert repo.get_config_calls == [(rag.id, target_slot)]
    assert captured["config"] is config
    assert captured["is_update_run"] is False
    # Already-indexed documents outside the request are rebuilt into the new slot too.
    assert set(captured["input_documents"]["id"]) == {"10", "20"}
    assert rag.slot == target_slot
    assert repo.rag_slot_log[-1] == target_slot
    assert cleared_prefixes == [f"graphrag/rag_1/{current_slot}"]


async def test_full_reindex_cancelled_clears_target_and_keeps_slot(monkeypatch):
    rag, _config, _repo, uow, request = _make_full_reindex_setup(rag_slot=SlotEnum.A)
    cleared_prefixes = _make_slot_monkeypatches(monkeypatch)

    async def fake_build_index(**kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    with pytest.raises(asyncio.CancelledError):
        await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)
    assert rag.slot == SlotEnum.A
    assert rag.status == IndexStatusEnum.CANCELLED
    assert cleared_prefixes == ["graphrag/rag_1/b"]


async def test_full_reindex_error_clears_target_and_keeps_slot(monkeypatch):
    rag, _config, repo, uow, request = _make_full_reindex_setup(rag_slot=SlotEnum.A)
    cleared_prefixes = _make_slot_monkeypatches(monkeypatch)

    async def fake_build_index(**kwargs):
        return [_result("extract_graph", ValueError("boom"))]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    with pytest.raises(ExceptionGroup):
        await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)

    assert rag.slot == SlotEnum.A
    assert rag.status == IndexStatusEnum.FAILED
    assert any(
        ids == frozenset({10}) and status == DocumentStatusEnum.FAILED
        for ids, status in repo.status_updates
    )
    assert cleared_prefixes == ["graphrag/rag_1/b"]


async def test_first_index_touches_no_slot_storage(monkeypatch):
    rag = _new_rag()  # status=NEW, slot=None
    document = _text_document(5, status="new")
    config = _make_config()
    repo = FakeGraphRagRepo(rag=rag, config=config, documents=[document])
    uow = FakeUoW(repo)

    cleared_prefixes = _make_slot_monkeypatches(monkeypatch)

    async def fake_build_index(**kwargs):
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)
    await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(_make_request(frozenset({5})))
    assert rag.slot is None
    assert cleared_prefixes == []


async def test_request_headers_connection_and_settings_reach_both_graphrag_models(monkeypatch):
    config = _make_config()
    config.embedding_models["default_embedding_model"].call_args = {}
    config.completion_models["default_completion_model"].call_args = {}
    repo = FakeGraphRagRepo(rag=_new_rag(), config=config, documents=[_text_document(7)])
    captured: dict = {}

    async def fake_build_index(**kwargs):
        captured.update(kwargs)
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    request = _make_request(
        frozenset({7}),
        embedding_extra_headers={"X-Emb": sealed_marker("emb-resolved")},
        llm_extra_headers={"X-Llm": f"Bearer {sealed_marker('llm-resolved')}"},
        embedding_connection={"api_base": "http://emb-gateway/v1"},
        llm_connection={
            "aws_region_name": "eu-west-1",
            "aws_secret_access_key": sealed_marker("aws-secret"),
        },
        embedding_parameters={"task_type": "retrieval_document"},
        llm_parameters={"temperature": 0.1, "stop": ["Observation:"]},
    )
    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(request)

    sent = captured["config"]
    embedding_model = sent.embedding_models["default_embedding_model"]
    completion_model = sent.completion_models["default_completion_model"]
    assert embedding_model.api_base == "http://emb-gateway/v1"
    assert embedding_model.call_args == {
        "task_type": "RETRIEVAL_DOCUMENT",
        "extra_headers": {"X-Emb": "emb-resolved"},
    }
    assert completion_model.call_args == {
        "temperature": 0.1,
        "aws_region_name": "eu-west-1",
        "aws_secret_access_key": "aws-secret",
        "extra_headers": {"X-Llm": "Bearer llm-resolved"},
    }


async def _cache_prefix_of_run(monkeypatch, **command_fields) -> str:
    config = _make_config()
    repo = FakeGraphRagRepo(rag=_new_rag(), config=config, documents=[_text_document(7)])

    async def fake_build_index(**kwargs):
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)
    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
        _make_request(frozenset({7}), **command_fields)
    )
    return config.cache.storage.prefix


async def test_the_run_names_its_cache_by_the_settings_it_runs_with(monkeypatch):
    cooler = await _cache_prefix_of_run(monkeypatch, llm_parameters={"temperature": 0.1})
    warmer = await _cache_prefix_of_run(monkeypatch, llm_parameters={"temperature": 0.9})
    other_key = await _cache_prefix_of_run(
        monkeypatch, llm_parameters={"temperature": 0.1}, llm_api_key=seal("sk-rotated")
    )

    assert cooler != warmer
    assert other_key == cooler


async def test_a_key_sent_under_its_own_argument_rotates_without_a_new_cache(monkeypatch):
    oci = {"embedding_main_secret_argument": "oci_key", "llm_main_secret_argument": "oci_key"}
    first = await _cache_prefix_of_run(monkeypatch, **oci)
    rotated = await _cache_prefix_of_run(monkeypatch, llm_api_key=seal("sk-rotated"), **oci)

    assert rotated == first


async def test_the_main_secret_arguments_name_the_keys_both_graphrag_models_send(monkeypatch):
    config = _make_config()
    repo = FakeGraphRagRepo(rag=_new_rag(), config=config, documents=[_text_document(7)])

    async def fake_build_index(**kwargs):
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
        _make_request(
            frozenset({7}),
            embedding_main_secret_argument="oci_key",
            llm_main_secret_argument="oci_key",
        )
    )

    embedding_model = config.embedding_models["default_embedding_model"]
    completion_model = config.completion_models["default_completion_model"]
    assert (embedding_model.api_key, embedding_model.call_args["oci_key"]) == (None, "sk-test")
    assert (completion_model.api_key, completion_model.call_args["oci_key"]) == (None, "sk-llm")


async def test_absent_llm_api_key_reaches_the_completion_model_as_none(monkeypatch):
    config = _make_config()
    repo = FakeGraphRagRepo(rag=_new_rag(), config=config, documents=[_text_document(7)])

    async def fake_build_index(**kwargs):
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
        _make_request(frozenset({7}), llm_api_key=None)
    )

    assert config.embedding_models["default_embedding_model"].api_key == "sk-test"
    assert config.completion_models["default_completion_model"].api_key is None
    assert repo.rag_status_log == [IndexStatusEnum.PROCESSING, IndexStatusEnum.COMPLETED]


@pytest.mark.parametrize(
    ("field", "command_fields"),
    [
        ("embedding API key", {"embedding_api_key": "sk-never-sealed"}),
        ("LLM API key", {"llm_api_key": "sk-never-sealed"}),
        (
            "embedding request headers",
            {"embedding_extra_headers": {"X-Key": "epicstaff_secret(sk-never-sealed)"}},
        ),
        (
            "LLM request headers",
            {"llm_extra_headers": {"X-Key": "epicstaff_secret(sk-never-sealed)"}},
        ),
        (
            "llm_connection",
            {"llm_connection": {"aws_secret_access_key": "epicstaff_secret(sk-never-sealed)"}},
        ),
    ],
    ids=[
        "embedding-api-key",
        "llm-api-key",
        "embedding-header-marker",
        "llm-header-marker",
        "llm-connection-marker",
    ],
)
async def test_secret_that_cannot_be_decrypted_fails_the_rag_without_its_value(
    monkeypatch, field, command_fields
):
    rag = _new_rag()
    repo = FakeGraphRagRepo(rag=rag, config=_make_config(), documents=[_text_document(7)])
    build_index_calls = []

    async def fake_build_index(**kwargs):
        build_index_calls.append(kwargs)
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    with pytest.raises(SecretDecryptError):
        await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
            _make_request(frozenset({7}), **command_fields)
        )

    assert build_index_calls == []
    assert repo.rag_status_log == [IndexStatusEnum.FAILED]
    assert rag.failure == IndexingFailure(
        code=KnowledgeErrorCode.SECRET_DECRYPT_FAILED, fields={"field": field}
    )


def _metered_config() -> types.SimpleNamespace:
    """A config whose models are real graphrag_llm models answering from litellm's mock."""
    return types.SimpleNamespace(
        input_storage=None,
        output_storage=None,
        update_output_storage=None,
        vector_store=_graphrag_config().vector_store,
        chunking=types.SimpleNamespace(size=1200, overlap=100),
        embedding_models={
            "default_embedding_model": ModelConfig(
                model_provider="openai",
                model="text-embedding-3-small",
                api_key="x",
                call_args={"mock_response": [0.1, 0.2]},
            )
        },
        completion_models={
            "default_completion_model": ModelConfig(
                model_provider="openai",
                model="gpt-4o-mini",
                api_key="x",
                call_args={"mock_response": "an answer"},
            )
        },
    )


def _calling_build_index(*, embeddings: int, completions: int, error: BaseException | None = None):
    """A `build_index` stand-in that makes real graphrag_llm calls through `config`."""
    from graphrag_llm.completion import create_completion
    from graphrag_llm.embedding import create_embedding

    async def build_index(*, config, **_):
        completion = create_completion(config.completion_models["default_completion_model"])
        embedding = create_embedding(config.embedding_models["default_embedding_model"])
        for _ in range(completions):
            await completion.completion_async(messages="say something")
        for _ in range(embeddings):
            await embedding.embedding_async(input=["some text"])
        if error is not None:
            raise error
        return [_result("workflow_a")]

    return build_index


async def test_run_records_usage_reported_by_graphrag_models(monkeypatch):
    repo = FakeGraphRagRepo(rag=_new_rag(), config=_metered_config(), documents=[_text_document(7)])
    monkeypatch.setattr(
        graph_indexer, "build_index", _calling_build_index(embeddings=2, completions=3)
    )

    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
        _make_request(frozenset({7}))
    )

    (run,) = repo.usage_runs
    assert run.embedding_tokens > 0
    assert run.llm_input_tokens > 0
    assert run.llm_output_tokens > 0
    assert run.cost_usd is not None


async def test_run_prefers_custom_llm_prices_over_the_price_map(monkeypatch):
    pricing = _PRICING.model_copy(
        update={"input_cost_per_token": 1.0, "output_cost_per_token": 2.0}
    )
    repo = FakeGraphRagRepo(
        rag=_new_rag(), config=_metered_config(), documents=[_text_document(7)], pricing=pricing
    )
    monkeypatch.setattr(
        graph_indexer, "build_index", _calling_build_index(embeddings=1, completions=1)
    )
    monkeypatch.setattr(graph_indexer, "embedding_cost", lambda model, tokens: 0.0)

    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
        _make_request(frozenset({7}))
    )

    (run,) = repo.usage_runs
    assert run.cost_usd == run.llm_input_tokens * 1.0 + run.llm_output_tokens * 2.0


async def test_run_records_null_cost_when_the_llm_is_unpriced(monkeypatch):
    pricing = _PRICING.model_copy(update={"llm_model": "no-such-llm"})
    repo = FakeGraphRagRepo(
        rag=_new_rag(), config=_metered_config(), documents=[_text_document(7)], pricing=pricing
    )
    monkeypatch.setattr(
        graph_indexer, "build_index", _calling_build_index(embeddings=1, completions=1)
    )

    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
        _make_request(frozenset({7}))
    )

    (run,) = repo.usage_runs
    assert run.llm_input_tokens > 0
    assert run.cost_usd is None


async def test_failed_run_records_usage_consumed_before_the_failure(monkeypatch):
    repo = FakeGraphRagRepo(rag=_new_rag(), config=_metered_config(), documents=[_text_document(7)])
    monkeypatch.setattr(
        graph_indexer,
        "build_index",
        _calling_build_index(embeddings=1, completions=2, error=RuntimeError("boom")),
    )

    with pytest.raises(RuntimeError):
        await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
            _make_request(frozenset({7}))
        )

    (run,) = repo.usage_runs
    assert run.llm_input_tokens > 0
    assert repo.rag_status_log == [IndexStatusEnum.PROCESSING, IndexStatusEnum.FAILED]


async def test_concurrent_runs_keep_their_usage_apart(monkeypatch):
    first = FakeGraphRagRepo(
        rag=_new_rag(1), config=_metered_config(), documents=[_text_document(7)]
    )
    second = FakeGraphRagRepo(
        rag=_new_rag(2), config=_metered_config(), documents=[_text_document(8)]
    )
    calls_by_document_id = {"7": 1, "8": 4}

    async def build_index(*, config, **kwargs):
        rag_calls = calls_by_document_id[kwargs["input_documents"].iloc[0]["id"]]
        return await _calling_build_index(embeddings=0, completions=rag_calls)(config=config)

    monkeypatch.setattr(graph_indexer, "build_index", build_index)

    await asyncio.gather(
        GraphIndexOrchestrator(FakeUoW(first), CRYPTOGRAPHER, CONTENT_READER).execute(
            _make_request(frozenset({7}), rag_id=1)
        ),
        GraphIndexOrchestrator(FakeUoW(second), CRYPTOGRAPHER, CONTENT_READER).execute(
            _make_request(frozenset({8}), rag_id=2)
        ),
    )

    assert second.usage_runs[0].llm_input_tokens == 4 * first.usage_runs[0].llm_input_tokens


async def test_missing_pricing_config_leaves_cost_null_and_does_not_fail_the_run(monkeypatch):
    repo = FakeGraphRagRepo(rag=_new_rag(), config=_metered_config(), documents=[_text_document(7)])

    async def no_pricing(rag_id: int):
        return None

    monkeypatch.setattr(repo, "get_pricing_config", no_pricing)
    monkeypatch.setattr(
        graph_indexer, "build_index", _calling_build_index(embeddings=1, completions=1)
    )

    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
        _make_request(frozenset({7}))
    )

    (run,) = repo.usage_runs
    assert run.llm_input_tokens > 0
    assert run.cost_usd is None
    assert repo.rag_status_log[-1] == IndexStatusEnum.COMPLETED


async def test_run_without_model_calls_records_no_usage(monkeypatch):
    repo = FakeGraphRagRepo(rag=_new_rag(), config=_make_config(), documents=[_text_document(7)])

    async def fake_build_index(**kwargs):
        return [_result("workflow_a")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
        _make_request(frozenset({7}))
    )

    assert repo.usage_runs == []


async def test_build_index_never_enables_graphrag_verbose_logging(monkeypatch):
    rag = _new_rag()
    doc = _text_document(1, text="test")
    config = _make_config()
    repo = FakeGraphRagRepo(rag=rag, config=config, documents=[doc])
    uow = FakeUoW(repo)

    captured = {}

    async def fake_build_index(**kwargs):
        captured.update(kwargs)
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    request = _make_request(frozenset({1}))
    await GraphIndexOrchestrator(uow, CRYPTOGRAPHER, CONTENT_READER).execute(request)

    assert captured.get("verbose", False) is False


async def test_missing_files_fail_the_run_before_graphrag_starts(monkeypatch):
    rag = _new_rag()
    present = _text_document(1)
    missing = [_text_document(2), _text_document(3)]
    for document in missing:
        del _STORED_FILES[document.content_key]
    repo = FakeGraphRagRepo(rag=rag, config=_make_config(), documents=[present, *missing])
    build_index_calls = []

    async def fake_build_index(**kwargs):
        build_index_calls.append(kwargs)
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    with pytest.raises(DocumentContentMissingError) as raised:
        await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
            _make_request(frozenset({1, 2, 3}))
        )

    assert build_index_calls == []
    assert "'doc_2.txt', 'doc_3.txt'" in str(raised.value)
    assert rag.status == IndexStatusEnum.FAILED


async def test_unreachable_storage_fails_the_run_before_graphrag_starts(monkeypatch):
    rag = _new_rag()
    repo = FakeGraphRagRepo(rag=rag, config=_make_config(), documents=[_text_document(1)])
    build_index_calls = []

    async def fake_build_index(**kwargs):
        build_index_calls.append(kwargs)
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    with pytest.raises(ContentStorageUnavailableError):
        await GraphIndexOrchestrator(
            FakeUoW(repo), CRYPTOGRAPHER, FakeDocumentContentReader(unavailable=True)
        ).execute(_make_request(frozenset({1})))

    assert build_index_calls == []
    assert rag.status == IndexStatusEnum.FAILED


@pytest.mark.parametrize(
    ("chunk_size", "chunk_overlap", "expected_reason"),
    [
        (5001, 5000, "chunk_overlap 5000 is more than half of chunk_size 5001"),
        (10001, 0, "chunk_size 10001 is not between 100 and 10000"),
        (1000, 501, "chunk_overlap 501 is more than half of chunk_size 1000"),
    ],
    ids=["one-token-step", "size-above-maximum", "overlap-just-over-half"],
)
async def test_chunking_outside_the_limits_fails_the_rag_before_any_llm_call(
    monkeypatch, chunk_size, chunk_overlap, expected_reason
):
    rag = _new_rag()
    config = _make_config(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    repo = FakeGraphRagRepo(rag=rag, config=config, documents=[_text_document(7)])
    build_index_called = []

    async def fake_build_index(**kwargs):
        build_index_called.append(True)
        return []

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    with pytest.raises(InvalidChunkingConfigError):
        await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
            _make_request(frozenset({7}))
        )

    assert build_index_called == []
    assert repo.rag_status_log == [IndexStatusEnum.FAILED]
    assert rag.failure == IndexingFailure(
        code=KnowledgeErrorCode.INVALID_CHUNKING_CONFIG, fields={"reason": expected_reason}
    )
    assert repo.status_updates == []


async def test_chunking_at_the_limits_is_indexed(monkeypatch):
    repo = FakeGraphRagRepo(
        rag=_new_rag(),
        config=_make_config(chunk_size=10000, chunk_overlap=5000),
        documents=[_text_document(7)],
    )

    async def fake_build_index(**kwargs):
        return [_result("extract_graph")]

    monkeypatch.setattr(graph_indexer, "build_index", fake_build_index)

    await GraphIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, CONTENT_READER).execute(
        _make_request(frozenset({7}))
    )

    assert repo.status_updates == [(frozenset({7}), DocumentStatusEnum.COMPLETED)]
