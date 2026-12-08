from uuid import uuid4

import pytest
from application.commands import GetIndexEstimate
from application.orchestrators.estimating import build_estimator
from application.orchestrators.estimating.strategies import NaiveEstimateOrchestrator
from domain.enums import (
    ChunkStrategyEnum,
    DocumentStatusEnum,
    IndexStatusEnum,
    RAGStrategy,
)
from domain.errors import (
    ContentStorageUnavailableError,
    DocumentNotFoundError,
    RagNotFoundError,
    UnsupportedError,
)
from domain.models import (
    ChunkingConfig,
    Document,
    EmbeddingConfig,
    PreviewChunk,
    Rag,
)
from infrastructure import token_estimation

from tests.fakes.document_content_reader import FakeDocumentContentReader

OPENAI_EMBEDDING = EmbeddingConfig(
    provider="openai", model="text-embedding-3-small"
)
UNPRICED_EMBEDDING = EmbeddingConfig(provider="gemini", model="no-such-model-x")
CHUNKING = ChunkingConfig(
    chunk_strategy=ChunkStrategyEnum.CHARACTER,
    chunk_size=50,
    chunk_overlap=0,
    extra={"character": {"regex": r"\n\n"}},
)


# Files of the documents `_document` builds, under keys unique to each call.
_STORED_FILES: dict[str, bytes] = {}


def _rag(status: IndexStatusEnum = IndexStatusEnum.NEW) -> Rag:
    return Rag(id=1, status=status, indexing_document_ids=set())


def _document(
    doc_id: int,
    content: bytes = b"alpha beta\n\ngamma delta",
    status: DocumentStatusEnum = DocumentStatusEnum.NEW,
    **kwargs,
) -> Document:
    content_key = f"documents/test/{uuid4().hex}"
    _STORED_FILES[content_key] = content
    return Document(
        id=doc_id,
        name=f"doc_{doc_id}.txt",
        content_key=content_key,
        config=CHUNKING,
        status=status,
        **kwargs,
    )


class FakeNaiveRepo:
    def __init__(self, documents: list[Document], embedding: EmbeddingConfig = OPENAI_EMBEDDING):
        self.documents = documents
        self.embedding = embedding
        self.writes: list[str] = []

    async def get_rag(self, rag_id: int):
        return _rag()

    async def get_embedding_config(self, rag_id: int):
        return self.embedding

    async def get_documents(self, rag_id: int, ids: frozenset[int]):
        return [d for d in self.documents if d.id in ids]

    async def save_preview_chunks(self, *args, **kwargs):
        self.writes.append("save_preview_chunks")

    async def update_document(self, *args, **kwargs):
        self.writes.append("update_document")


class FakeUoW:
    def __init__(self, naive_rag_repo=None, graph_rag_repo=None):
        self.naive_rag_repo = naive_rag_repo
        self.graph_rag_repo = graph_rag_repo

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _naive(documents: list[Document], **kwargs) -> tuple[NaiveEstimateOrchestrator, FakeNaiveRepo]:
    repo = FakeNaiveRepo(documents, **kwargs)
    reader = FakeDocumentContentReader(_STORED_FILES)
    return NaiveEstimateOrchestrator(FakeUoW(naive_rag_repo=repo), reader), repo


async def test_naive_uses_preview_chunks_when_they_exist():
    document = _document(
        1,
        content=b"never read",
        preview_chunks=[PreviewChunk(text="hello world"), PreviewChunk(text="second chunk here")],
    )
    orchestrator, repo = _naive([document])

    result = await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1})))

    model = "openai/text-embedding-3-small"
    expected_tokens = token_estimation.count_tokens(
        model, "hello world"
    ) + token_estimation.count_tokens(model, "second chunk here")
    assert result.rag_type == RAGStrategy.NAIVE
    assert (result.document_count, result.chunk_count) == (1, 2)
    assert result.embedding.tokens == expected_tokens
    assert result.embedding.exact is True
    assert result.embedding.cost_usd == pytest.approx(expected_tokens * 0.02 / 1_000_000)
    assert repo.writes == []


async def test_naive_chunks_in_memory_without_preview_chunks():
    orchestrator, repo = _naive([_document(1)])

    result = await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1})))

    assert (result.document_count, result.chunk_count) == (1, 2)
    assert result.embedding.tokens > 0
    assert repo.writes == []


async def test_naive_does_not_count_preview_chunks_of_a_config_outside_the_limits():
    one_unit_step = CHUNKING.model_copy(update={"chunk_size": 1001, "chunk_overlap": 1000})
    outside = _document(
        1, content=b"never read", preview_chunks=[PreviewChunk(text="hello world")]
    ).model_copy(update={"config": one_unit_step})
    orchestrator, _ = _naive([outside, _document(2)])

    result = await orchestrator.execute(
        GetIndexEstimate(rag_id=1, document_ids=frozenset({1, 2}))
    )

    assert result.chunk_count == 2


async def test_naive_skips_and_does_not_count_a_document_that_fails_to_chunk(monkeypatch):
    def failing_extractor(extension):
        raise ValueError("corrupt file")

    monkeypatch.setattr(
        "application.orchestrators.estimating.strategies.naive_estimator."
        "build_file_text_extractor",
        failing_extractor,
    )
    good = _document(1, preview_chunks=[PreviewChunk(text="hello world")])
    bad = _document(2)
    orchestrator, _ = _naive([good, bad])

    result = await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1, 2})))

    assert (result.document_count, result.chunk_count) == (1, 1)


async def test_naive_excludes_unchanged_completed_documents():
    completed = _document(1, status=DocumentStatusEnum.COMPLETED, last_indexing_config=CHUNKING)
    new = _document(2)
    orchestrator, _ = _naive([completed, new])

    result = await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1, 2})))

    assert result.document_count == 1
    assert result.chunk_count == 2


async def test_naive_includes_completed_document_whose_config_changed():
    changed_config = CHUNKING.model_copy(update={"chunk_size": 999})
    document = _document(
        1,
        status=DocumentStatusEnum.COMPLETED,
        last_indexing_config=changed_config,
        preview_chunks=[PreviewChunk(text="stale preview")],
    )
    orchestrator, _ = _naive([document])

    result = await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1})))

    # Preview chunks are stale once the config changed, so the text is re-chunked.
    assert (result.document_count, result.chunk_count) == (1, 2)


async def test_naive_all_unchanged_completed_documents_estimate_nothing_to_index():
    """The indexer skips every one of them, so the run spends no tokens."""
    documents = [
        _document(1, status=DocumentStatusEnum.COMPLETED, last_indexing_config=CHUNKING),
        _document(2, status=DocumentStatusEnum.COMPLETED, last_indexing_config=CHUNKING),
    ]
    orchestrator, _ = _naive(documents)

    result = await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1, 2})))

    assert (result.document_count, result.chunk_count, result.embedding.tokens) == (0, 0, 0)


@pytest.mark.parametrize("status", [DocumentStatusEnum.OUTDATED, DocumentStatusEnum.FAILED])
async def test_naive_counts_outdated_and_failed_documents_even_with_unchanged_config(status):
    """Only a COMPLETED document is skipped; an outdated one is re-embedded."""
    document = _document(1, status=status, last_indexing_config=CHUNKING)
    orchestrator, _ = _naive([document])

    result = await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1})))

    assert (result.document_count, result.chunk_count) == (1, 2)
    assert result.embedding.tokens > 0


async def test_naive_override_equal_to_the_last_indexed_config_is_still_skipped():
    document = _document(1, status=DocumentStatusEnum.COMPLETED, last_indexing_config=CHUNKING)
    orchestrator, _ = _naive([document])

    result = await orchestrator.execute(
        GetIndexEstimate(
            rag_id=1,
            document_ids=frozenset({1}),
            chunking_overrides={1: CHUNKING.model_copy()},
        )
    )

    assert (result.document_count, result.chunk_count, result.embedding.tokens) == (0, 0, 0)


async def test_naive_override_that_changes_a_completed_document_is_counted_and_rechunked():
    # No blank line, so the stored character config yields one chunk.
    document = _document(
        1,
        content=b"word " * 100,
        status=DocumentStatusEnum.COMPLETED,
        last_indexing_config=CHUNKING,
    )
    orchestrator, _ = _naive([document])
    token_override = ChunkingConfig(
        chunk_strategy=ChunkStrategyEnum.TOKEN, chunk_size=20, chunk_overlap=0
    )

    result = await orchestrator.execute(
        GetIndexEstimate(
            rag_id=1, document_ids=frozenset({1}), chunking_overrides={1: token_override}
        )
    )

    assert result.document_count == 1
    assert result.chunk_count > 1
    assert result.embedding.tokens > 0


async def test_naive_override_ignores_preview_chunks_made_with_the_stored_config():
    document = _document(
        1,
        content=b"alpha beta\n\ngamma delta",
        preview_chunks=[PreviewChunk(text="stale preview")],
    )
    orchestrator, _ = _naive([document])
    override = CHUNKING.model_copy(update={"chunk_size": 60})

    result = await orchestrator.execute(
        GetIndexEstimate(rag_id=1, document_ids=frozenset({1}), chunking_overrides={1: override})
    )

    # The two paragraphs, not the single stored preview chunk.
    assert (result.document_count, result.chunk_count) == (1, 2)


async def test_naive_documents_without_an_override_are_unaffected_by_other_overrides():
    completed = _document(1, status=DocumentStatusEnum.COMPLETED, last_indexing_config=CHUNKING)
    previewed = _document(2, preview_chunks=[PreviewChunk(text="hello world")])
    changed = _document(3)
    orchestrator, _ = _naive([completed, previewed, changed])

    result = await orchestrator.execute(
        GetIndexEstimate(
            rag_id=1,
            document_ids=frozenset({1, 2, 3}),
            chunking_overrides={3: CHUNKING.model_copy(update={"chunk_size": 60})},
        )
    )

    # Document 1 skipped, document 2 keeps its single preview chunk, document 3 is chunked.
    assert (result.document_count, result.chunk_count) == (2, 3)


async def test_naive_unpriced_model_has_null_cost_and_inexact_tokens():
    orchestrator, _ = _naive([_document(1)], embedding=UNPRICED_EMBEDDING)

    result = await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1})))

    assert result.embedding.cost_usd is None
    assert result.embedding.exact is False
    assert result.embedding.tokens > 0


@pytest.mark.parametrize(
    ("provider", "model"),
    [
        ("gemini", "gemini-embedding-001"),
        # Prefixed as the catalog stores it: not prefixed a second time.
        ("gemini", "gemini/gemini-embedding-001"),
        # A row stored under an alias prices as the provider it names.
        ("google_ai", "gemini/gemini-embedding-001"),
    ],
    ids=["bare", "prefixed", "alias-row"],
)
async def test_naive_prices_a_model_by_its_litellm_name(provider, model):
    orchestrator, _ = _naive(
        [_document(1)], embedding=EmbeddingConfig(provider=provider, model=model)
    )

    result = await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1})))

    assert result.embedding.cost_usd is not None


async def test_naive_unknown_documents_raise():
    orchestrator, _ = _naive([_document(1)])

    with pytest.raises(DocumentNotFoundError):
        await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({99})))


async def test_naive_unknown_rag_raises():
    orchestrator, repo = _naive([_document(1)])

    async def no_rag(rag_id: int):
        return None

    repo.get_rag = no_rag
    with pytest.raises(RagNotFoundError):
        await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1})))


def test_build_estimator_supports_only_naive():
    uow = FakeUoW()
    reader = FakeDocumentContentReader()
    assert isinstance(
        build_estimator(RAGStrategy.NAIVE, uow, reader), NaiveEstimateOrchestrator
    )
    with pytest.raises(UnsupportedError):
        build_estimator(RAGStrategy.GRAPH, uow, reader)
    with pytest.raises(UnsupportedError):
        build_estimator("other", uow, reader)


async def test_naive_skips_a_document_whose_file_is_missing():
    readable = _document(1)
    missing = _document(2)
    del _STORED_FILES[missing.content_key]
    orchestrator, _ = _naive([readable, missing])

    result = await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1, 2})))

    assert result.document_count == 1


async def test_naive_fails_when_storage_is_unreachable():
    repo = FakeNaiveRepo([_document(1)])
    orchestrator = NaiveEstimateOrchestrator(
        FakeUoW(naive_rag_repo=repo), FakeDocumentContentReader(unavailable=True)
    )

    with pytest.raises(ContentStorageUnavailableError):
        await orchestrator.execute(GetIndexEstimate(rag_id=1, document_ids=frozenset({1})))


