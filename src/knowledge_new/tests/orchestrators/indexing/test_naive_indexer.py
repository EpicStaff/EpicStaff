import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from application.commands import RunIndex
from application.orchestrators.indexing.strategies import naive_indexer
from application.orchestrators.indexing.strategies.naive_indexer import NaiveIndexOrchestrator
from domain.enums import (
    ChunkStrategyEnum,
    DocumentStatusEnum,
    IndexStatusEnum,
    KnowledgeErrorCode,
)
from domain.errors import (
    ContentStorageUnavailableError,
    EmbeddingConfigNotFoundError,
    RagHasNoDocumentsError,
    RagNotFoundError,
    SecretDecryptError,
)
from domain.models import (
    ChunkingConfig,
    Document,
    EmbeddingConfig,
    IndexedChunk,
    IndexingFailure,
    PreviewChunk,
    Rag,
)
from domain.usage import IndexingRunUsage
from infrastructure.naive.embedders.strategies import litellm_embedder
from loguru import logger
from tests.fakes.document_content_reader import FakeDocumentContentReader
from tests.orchestrators.conftest import CRYPTOGRAPHER, seal, sealed_marker

VECTOR = [0.1, 0.2]
DEFAULT_EMBEDDING_CONFIG = EmbeddingConfig(
    provider="openai", model="text-embedding-3-small"
)


class FakeNaiveRagRepo:
    """In-memory repo for the indexing flow; records every persisted status."""

    def __init__(
        self,
        *,
        documents: list[Document],
        rag: Rag | None,
        embedding_config: EmbeddingConfig | None = DEFAULT_EMBEDDING_CONFIG,
        get_rag_raises: BaseException | None = None,
        get_documents_raises: BaseException | None = None,
    ):
        self._embedding_config = embedding_config
        self._documents = documents
        self._rag = rag
        self._get_rag_raises = get_rag_raises
        self._get_documents_raises = get_documents_raises
        self.doc_status_log: list[DocumentStatusEnum] = []
        self.rag_status_log: list[IndexStatusEnum] = []
        self.saved_indexed_chunks: list[tuple[int, list[IndexedChunk]]] = []
        self.usage_runs: list[IndexingRunUsage] = []
        # What the run did, in order, with the unit of work's begin/commit/end.
        self.events: list = []

    async def add_indexing_usage(self, rag_id: int, run: IndexingRunUsage) -> None:
        self.usage_runs.append(run)

    async def get_embedding_config(self, rag_id: int) -> EmbeddingConfig | None:
        return self._embedding_config

    async def get_rag(self, rag_id: int, *, for_update: bool = False) -> Rag | None:
        self.events.append(("get_rag", for_update))
        if self._get_rag_raises is not None:
            raise self._get_rag_raises
        return self._rag

    async def update_rag(self, rag: Rag) -> None:
        self.events.append(("update_rag", rag.status, frozenset(rag.indexing_document_ids)))
        if not self.rag_status_log or self.rag_status_log[-1] != rag.status:
            self.rag_status_log.append(rag.status)

    async def get_documents(self, rag_id: int, ids: frozenset[int]) -> list[Document]:
        if self._get_documents_raises is not None:
            raise self._get_documents_raises
        return [d for d in self._documents if d.id in ids]

    async def has_completed_document(self, rag_id: int) -> bool:
        return any(d.status == DocumentStatusEnum.COMPLETED for d in self._documents)

    async def has_failed_document(self, rag_id: int) -> bool:
        return any(d.status == DocumentStatusEnum.FAILED for d in self._documents)

    async def has_outdated_document(self, rag_id: int) -> bool:
        return any(d.status == DocumentStatusEnum.OUTDATED for d in self._documents)

    async def update_document(self, rag_id: int, document: Document) -> None:
        self.events.append(("update_document", document.status))
        self.doc_status_log.append(document.status)

    async def save_indexed_chunks(self, document_id: int, chunks: list[IndexedChunk]) -> None:
        self.saved_indexed_chunks.append((document_id, list(chunks)))


class FakeUoW:
    def __init__(self, repo: FakeNaiveRagRepo):
        self.naive_rag_repo = repo

    async def __aenter__(self):
        self.naive_rag_repo.events.append("begin")
        return self

    async def __aexit__(self, *exc):
        self.naive_rag_repo.events.append("end")
        return False

    async def commit(self):
        self.naive_rag_repo.events.append("commit")


def _provider_response(prompt_tokens: int | None = None):
    usage = None if prompt_tokens is None else type("Usage", (), {"prompt_tokens": prompt_tokens})()
    return type("Resp", (), {"data": [{"embedding": VECTOR}], "usage": usage})()


@pytest.fixture
def embedding_api():
    """litellm's embedding call, the boundary to the provider's HTTP API."""
    mock = AsyncMock(return_value=_provider_response())
    with patch.object(litellm_embedder.litellm, "aembedding", mock):
        yield mock


def _embedded_texts(embedding_api) -> list[str]:
    return [call.kwargs["input"][0] for call in embedding_api.await_args_list]


PARAGRAPH_CONFIG = ChunkingConfig(
    chunk_strategy=ChunkStrategyEnum.CHARACTER,
    chunk_size=50,
    chunk_overlap=0,
    extra={"character": {"regex": r"\n\n"}},
)


# Files of the documents the helpers below build, under keys unique to each call.
_STORED_FILES: dict[str, bytes] = {}


def _stored(content: bytes) -> str:
    content_key = f"documents/test/{uuid4().hex}"
    _STORED_FILES[content_key] = content
    return content_key


def _document(doc_id: int = 7, *, content: bytes = b"alpha\n\nbeta", **overrides) -> Document:
    """A text document whose content chunks into "alpha" and "beta"."""
    return Document(
        **{
            "id": doc_id,
            "name": "doc.txt",
            "content_key": _stored(content),
            "status": DocumentStatusEnum.NEW,
            "config": PARAGRAPH_CONFIG,
            **overrides,
        }
    )


def _broken_json_document(doc_id: int) -> Document:
    return Document(
        id=doc_id,
        name="doc.json",
        content_key=_stored(b"{not valid"),
        status=DocumentStatusEnum.NEW,
        config=ChunkingConfig(
            chunk_strategy=ChunkStrategyEnum.JSON, chunk_size=50, chunk_overlap=0
        ),
    )


def _new_rag(**overrides) -> Rag:
    return Rag(
        **{"id": 1, "status": IndexStatusEnum.NEW, "indexing_document_ids": set(), **overrides}
    )


async def _index(
    repo: FakeNaiveRagRepo,
    *document_ids: int,
    content_reader: FakeDocumentContentReader | None = None,
    **command_fields,
):
    request = RunIndex(
        **{
            "rag_id": 1,
            "document_ids": frozenset(document_ids),
            "embedding_api_key": seal("sk-test"),
            **command_fields,
        }
    )
    if content_reader is None:
        content_reader = FakeDocumentContentReader(_STORED_FILES)
    await NaiveIndexOrchestrator(FakeUoW(repo), CRYPTOGRAPHER, content_reader).execute(request)


def _indexed(*texts: str) -> list[IndexedChunk]:
    return [IndexedChunk(text=text, vector=VECTOR) for text in texts]


async def test_new_document_is_chunked_embedded_and_saved(embedding_api):
    document = _document()
    rag = _new_rag()
    repo = FakeNaiveRagRepo(documents=[document], rag=rag)

    await _index(repo, 7)

    assert _embedded_texts(embedding_api) == ["alpha", "beta"]
    assert embedding_api.await_args.kwargs["api_key"] == "sk-test"
    assert repo.saved_indexed_chunks == [(7, _indexed("alpha", "beta"))]
    assert repo.doc_status_log == [DocumentStatusEnum.PROCESSING, DocumentStatusEnum.COMPLETED]
    assert repo.rag_status_log == [IndexStatusEnum.PROCESSING, IndexStatusEnum.COMPLETED]
    assert rag.indexing_document_ids == set()


@pytest.mark.parametrize(
    ("provider", "embedding_parameters", "expected"),
    [
        ("cohere", {}, {"input_type": "search_document"}),
        ("gemini", {"task_type": "semantic_similarity"}, {"task_type": "SEMANTIC_SIMILARITY"}),
        ("gemini", {}, {}),
    ],
    ids=["cohere", "gemini-keeps-its-task-type", "gemini-without-a-task-type"],
)
async def test_chunks_are_embedded_as_documents(
    embedding_api, provider, embedding_parameters, expected
):
    repo = FakeNaiveRagRepo(
        documents=[_document()],
        rag=_new_rag(),
        embedding_config=EmbeddingConfig(provider=provider, model="embed-model"),
    )

    await _index(repo, 7, embedding_parameters=embedding_parameters)

    assert _embedded_texts(embedding_api) == ["alpha", "beta"]
    for call in embedding_api.await_args_list:
        sent = {k: v for k, v in call.kwargs.items() if k in ("input_type", "task_type")}
        assert sent == expected


async def test_an_indexed_document_remembers_the_content_it_was_indexed_from(embedding_api):
    document = _document(content_hash="a" * 64)
    repo = FakeNaiveRagRepo(documents=[document], rag=_new_rag())

    await _index(repo, 7)

    assert document.status == DocumentStatusEnum.COMPLETED
    assert document.indexed_content_hash == "a" * 64


async def test_document_already_indexed_with_the_same_config_is_skipped(embedding_api):
    document = _document(status=DocumentStatusEnum.COMPLETED, last_indexing_config=PARAGRAPH_CONFIG)
    rag = _new_rag()
    repo = FakeNaiveRagRepo(documents=[document], rag=rag)

    await _index(repo, 7)

    assert _embedded_texts(embedding_api) == []
    assert repo.saved_indexed_chunks == []
    assert repo.doc_status_log == []
    assert repo.rag_status_log == [IndexStatusEnum.PROCESSING, IndexStatusEnum.COMPLETED]
    assert rag.indexing_document_ids == set()


async def test_existing_preview_chunks_are_indexed_instead_of_rechunking(embedding_api):
    """Preview chunks the user already reviewed are what gets indexed."""
    document = _document(preview_chunks=[PreviewChunk(text="reviewed chunk")])
    repo = FakeNaiveRagRepo(documents=[document], rag=_new_rag())

    await _index(repo, 7)

    assert _embedded_texts(embedding_api) == ["reviewed chunk"]
    assert repo.saved_indexed_chunks == [(7, _indexed("reviewed chunk"))]


async def test_changed_config_rechunks_despite_existing_preview_chunks(embedding_api):
    document = _document(
        status=DocumentStatusEnum.COMPLETED,
        last_indexing_config=ChunkingConfig(
            chunk_strategy=ChunkStrategyEnum.CHARACTER, chunk_size=10, chunk_overlap=0
        ),
        preview_chunks=[PreviewChunk(text="stale")],
    )
    repo = FakeNaiveRagRepo(documents=[document], rag=_new_rag())

    await _index(repo, 7)

    assert _embedded_texts(embedding_api) == ["alpha", "beta"]
    assert repo.saved_indexed_chunks == [(7, _indexed("alpha", "beta"))]
    assert repo.doc_status_log[-1] == DocumentStatusEnum.COMPLETED


@pytest.mark.parametrize(
    ("cancelled_at", "expected_rag_log", "expected_doc_log"),
    [
        ("loading the rag", [], []),
        ("loading the documents", [IndexStatusEnum.CANCELLED], []),
        (
            "embedding",
            [IndexStatusEnum.PROCESSING, IndexStatusEnum.CANCELLED],
            # The document is put back to the status it had before this run.
            [DocumentStatusEnum.PROCESSING, DocumentStatusEnum.NEW],
        ),
    ],
)
async def test_cancelled_run_marks_rag_cancelled_and_restores_the_document(
    embedding_api, cancelled_at, expected_rag_log, expected_doc_log
):
    if cancelled_at == "embedding":
        embedding_api.side_effect = asyncio.CancelledError()
    repo = FakeNaiveRagRepo(
        documents=[_document()],
        rag=_new_rag(),
        get_rag_raises=asyncio.CancelledError() if cancelled_at == "loading the rag" else None,
        get_documents_raises=(
            asyncio.CancelledError() if cancelled_at == "loading the documents" else None
        ),
    )

    with pytest.raises(asyncio.CancelledError):
        await _index(repo, 7)

    assert repo.rag_status_log == expected_rag_log
    assert repo.doc_status_log == expected_doc_log
    assert repo.saved_indexed_chunks == []


class _UoWFailingAfterTheFinishingCommit(FakeUoW):
    """Raises `error` once, when the unit of work that saved the finished RAG exits after
    its commit: as a cancel or a lost connection while the transaction closes."""

    def __init__(self, repo: FakeNaiveRagRepo, error: BaseException):
        super().__init__(repo)
        self._error: BaseException | None = error
        self._first_event = 0

    async def __aenter__(self):
        self._first_event = len(self.naive_rag_repo.events)
        return await super().__aenter__()

    async def __aexit__(self, *exc):
        events = self.naive_rag_repo.events[self._first_event :]
        await super().__aexit__(*exc)
        saved_completed = any(
            isinstance(event, tuple) and event[:2] == ("update_rag", IndexStatusEnum.COMPLETED)
            for event in events
        )
        if self._error is not None and saved_completed and events[-1] == "commit":
            error, self._error = self._error, None
            raise error
        return False


@pytest.mark.parametrize(
    "error",
    [asyncio.CancelledError(), RuntimeError("connection lost")],
    ids=["cancelled", "failed"],
)
async def test_cancel_or_error_after_the_finishing_commit_leaves_the_rag_finished(
    embedding_api, error
):
    repo = FakeNaiveRagRepo(documents=[_document()], rag=_new_rag())
    request = RunIndex(rag_id=1, document_ids=frozenset({7}), embedding_api_key=seal("sk-test"))
    orchestrator = NaiveIndexOrchestrator(
        _UoWFailingAfterTheFinishingCommit(repo, error),
        CRYPTOGRAPHER,
        FakeDocumentContentReader(_STORED_FILES),
    )

    with pytest.raises(type(error)):
        await orchestrator.execute(request)

    assert repo.rag_status_log == [IndexStatusEnum.PROCESSING, IndexStatusEnum.COMPLETED]
    assert repo.doc_status_log == [DocumentStatusEnum.PROCESSING, DocumentStatusEnum.COMPLETED]
    assert repo.saved_indexed_chunks == [(7, _indexed("alpha", "beta"))]


CSV_CONFIG = ChunkingConfig(chunk_strategy=ChunkStrategyEnum.CSV, chunk_size=50, chunk_overlap=0)
ZERO_ROWS_CSV_CONFIG = ChunkingConfig(
    chunk_strategy=ChunkStrategyEnum.CSV,
    chunk_size=50,
    chunk_overlap=0,
    extra={"csv": {"rows_in_chunk": 0}},
)


@pytest.mark.parametrize(
    ("document", "provider_error", "expected_failure"),
    [
        (
            _document(name="doc.csv", content=b"\xff\xfe", config=CSV_CONFIG),
            None,
            IndexingFailure(
                code=KnowledgeErrorCode.FILE_TEXT_EXTRACTION_FAILED,
                fields={"extractor": "CSVTextExtractor"},
            ),
        ),
        (
            _broken_json_document(7),
            None,
            IndexingFailure(
                code=KnowledgeErrorCode.CHUNKING_FAILED, fields={"chunker": "JSONChunker"}
            ),
        ),
        (
            _document(content=b"\n\n"),
            None,
            IndexingFailure(
                code=KnowledgeErrorCode.NO_CHUNKS_PRODUCED,
                fields={"document_id": 7, "rag_id": 1},
            ),
        ),
        (
            _document(),
            RuntimeError("provider down"),
            IndexingFailure(
                code=KnowledgeErrorCode.EMBEDDING_FAILED,
                fields={
                    "embedder": "LiteLLMEmbedder",
                    "provider": "openai",
                    "model": "text-embedding-3-small",
                },
            ),
        ),
        (
            _document(name="doc.csv", content=b"h\na\nb", config=ZERO_ROWS_CSV_CONFIG),
            None,
            IndexingFailure(
                code=KnowledgeErrorCode.UNSUPPORTED,
                fields={"that": "csv rows_in_chunk (must be an integer of at least 1)", "got": 0},
            ),
        ),
    ],
    ids=[
        "extraction_failure",
        "chunking_failure",
        "no_chunks_produced",
        "embedding_failure",
        "invalid_chunker_params",
    ],
)
async def test_document_failure_marks_document_and_rag_failed(
    embedding_api, document, provider_error, expected_failure
):
    embedding_api.side_effect = provider_error
    rag = _new_rag()
    repo = FakeNaiveRagRepo(documents=[document], rag=rag)

    await _index(repo, 7)

    assert document.status == DocumentStatusEnum.FAILED
    assert document.failure == expected_failure
    assert repo.doc_status_log == [DocumentStatusEnum.PROCESSING, DocumentStatusEnum.FAILED]
    assert repo.saved_indexed_chunks == []
    assert repo.rag_status_log == [IndexStatusEnum.PROCESSING, IndexStatusEnum.FAILED]
    assert rag.failure == IndexingFailure(code=KnowledgeErrorCode.ALL_DOCUMENTS_FAILED)
    # The document's `processed_at` records the moment the last run touched it, success
    # or failure: UI shows it for failed documents too, and migration 0324 backfilled the
    # old `failed_at` into it for the same reason.
    assert document.processed_at is not None
    # The RAG itself never stamped: an all-failed run leaves no new index to search.
    assert rag.processed_at is None


async def test_one_failing_document_does_not_stop_the_others(embedding_api):
    good_document = _document(1)
    bad_document = _broken_json_document(2)
    rag = _new_rag()
    repo = FakeNaiveRagRepo(documents=[good_document, bad_document], rag=rag)
    started = datetime.now(UTC)

    await _index(repo, 1, 2)

    assert good_document.status == DocumentStatusEnum.COMPLETED
    assert bad_document.status == DocumentStatusEnum.FAILED
    assert repo.saved_indexed_chunks == [(1, _indexed("alpha", "beta"))]
    assert repo.rag_status_log == [IndexStatusEnum.PROCESSING, IndexStatusEnum.PARTIAL]
    # PARTIAL means one document was freshly indexed: the RAG has a new index to search,
    # so `processed_at` advances just like on a fully COMPLETED run.
    assert rag.processed_at is not None and started <= rag.processed_at <= datetime.now(UTC)


@pytest.mark.parametrize(
    ("embedding_config", "documents", "expected_error", "expected_failure"),
    [
        (
            None,
            [_document()],
            EmbeddingConfigNotFoundError,
            IndexingFailure(
                code=KnowledgeErrorCode.EMBEDDING_CONFIG_NOT_FOUND, fields={"rag_id": 1}
            ),
        ),
        (
            DEFAULT_EMBEDDING_CONFIG,
            [],
            RagHasNoDocumentsError,
            IndexingFailure(code=KnowledgeErrorCode.RAG_HAS_NO_DOCUMENTS, fields={"rag_id": 1}),
        ),
    ],
    ids=["embedding_config_not_found", "no_documents"],
)
async def test_unusable_rag_is_marked_failed_and_the_error_raised(
    embedding_api, embedding_config, documents, expected_error, expected_failure
):
    rag = _new_rag()
    repo = FakeNaiveRagRepo(documents=documents, rag=rag, embedding_config=embedding_config)

    with pytest.raises(expected_error):
        await _index(repo, 7)

    assert rag.failure == expected_failure
    assert repo.rag_status_log == [IndexStatusEnum.FAILED]
    assert repo.doc_status_log == []
    assert _embedded_texts(embedding_api) == []


@pytest.fixture
def logged():
    messages: list[str] = []
    # diagnose=False as in the service's own sink, which keeps frame values out of tracebacks.
    sink_id = logger.add(messages.append, level="DEBUG", diagnose=False)
    yield messages
    logger.remove(sink_id)


async def test_unexpected_document_failure_stores_a_fixed_fact_and_logs_the_raw_error(
    embedding_api, monkeypatch, logged
):
    def failing_extractor_factory(extension):
        raise RuntimeError("parser crashed reading /tmp/upload-7.bin")

    monkeypatch.setattr(naive_indexer, "build_file_text_extractor", failing_extractor_factory)
    document = _document()
    repo = FakeNaiveRagRepo(documents=[document], rag=_new_rag())

    await _index(repo, 7)

    assert document.status == DocumentStatusEnum.FAILED
    assert document.failure == IndexingFailure(code=KnowledgeErrorCode.UNEXPECTED_ERROR)
    log = "".join(logged)
    assert "document(id=7) in RAG(id=1)" in log
    assert "RuntimeError: parser crashed reading /tmp/upload-7.bin" in log


async def test_unexpected_rag_failure_stores_a_fixed_fact_and_logs_the_raw_error(
    embedding_api, logged
):
    rag = _new_rag()
    repo = FakeNaiveRagRepo(
        documents=[_document()],
        rag=rag,
        get_documents_raises=RuntimeError("connection to db:5432 reset"),
    )

    with pytest.raises(RuntimeError):
        await _index(repo, 7)

    assert rag.status == IndexStatusEnum.FAILED
    assert rag.failure == IndexingFailure(code=KnowledgeErrorCode.UNEXPECTED_ERROR)
    log = "".join(logged)
    assert "RunIndex(rag_id=1, document_ids=frozenset({7})," in log
    assert "RuntimeError: connection to db:5432 reset" in log


async def test_missing_rag_raises_and_marks_nothing(embedding_api):
    repo = FakeNaiveRagRepo(documents=[], rag=None)

    with pytest.raises(RagNotFoundError):
        await _index(repo, 7)

    assert repo.rag_status_log == []


@pytest.mark.parametrize(
    ("other_document_status", "indexed_document", "expected_status"),
    [
        (DocumentStatusEnum.NEW, "completed", IndexStatusEnum.COMPLETED),
        (DocumentStatusEnum.NEW, "failed", IndexStatusEnum.FAILED),
        (DocumentStatusEnum.PROCESSING, "completed", IndexStatusEnum.COMPLETED),
        (DocumentStatusEnum.PROCESSING, "failed", IndexStatusEnum.FAILED),
        (DocumentStatusEnum.COMPLETED, "completed", IndexStatusEnum.COMPLETED),
        (DocumentStatusEnum.COMPLETED, "failed", IndexStatusEnum.PARTIAL),
        (DocumentStatusEnum.FAILED, "completed", IndexStatusEnum.PARTIAL),
        (DocumentStatusEnum.FAILED, "failed", IndexStatusEnum.FAILED),
        (DocumentStatusEnum.OUTDATED, "completed", IndexStatusEnum.OUTDATED),
        (DocumentStatusEnum.OUTDATED, "failed", IndexStatusEnum.OUTDATED),
    ],
)
async def test_rag_status_accounts_for_documents_outside_the_run(
    embedding_api, other_document_status, indexed_document, expected_status
):
    other_document = Document(
        id=1,
        name="other.txt",
        content_key="documents/test/never-read",
        status=other_document_status,
        config=PARAGRAPH_CONFIG,
    )
    if indexed_document == "completed":
        indexed = _document(2)
    else:
        indexed = _broken_json_document(2)
    rag = _new_rag()
    repo = FakeNaiveRagRepo(documents=[other_document, indexed], rag=rag)

    await _index(repo, 2)

    assert other_document.status == other_document_status
    assert repo.rag_status_log[-1] == expected_status
    assert rag.indexing_document_ids == set()


@pytest.mark.parametrize(
    ("other_documents", "expected_reasons", "expected_status"),
    [
        ([], {}, IndexStatusEnum.COMPLETED),
        (
            [
                Document(
                    id=1,
                    name="old.txt",
                    content_key="documents/test/never-read",
                    status=DocumentStatusEnum.OUTDATED,
                    config=PARAGRAPH_CONFIG,
                )
            ],
            {"doc_1": "source_changed"},
            IndexStatusEnum.OUTDATED,
        ),
    ],
    ids=["no-outdated-document-left", "outdated-document-remains"],
)
async def test_outdated_reasons_are_kept_only_while_an_outdated_document_remains(
    embedding_api, other_documents, expected_reasons, expected_status
):
    rag = _new_rag(outdated_reasons={"doc_1": "source_changed"})
    repo = FakeNaiveRagRepo(documents=[*other_documents, _document(2)], rag=rag)

    await _index(repo, 2)

    assert rag.outdated_reasons == expected_reasons
    assert repo.rag_status_log[-1] == expected_status


async def test_embedding_extra_headers_reach_the_embedding_provider(embedding_api, monkeypatch):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", None)
    repo = FakeNaiveRagRepo(documents=[_document()], rag=_new_rag())

    await _index(repo, 7, embedding_extra_headers={"X-Gateway-Key": "resolved-value"})

    assert embedding_api.await_args.kwargs["extra_headers"] == {"X-Gateway-Key": "resolved-value"}


async def test_request_settings_and_connection_reach_the_embedding_provider(
    embedding_api, monkeypatch
):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", None)
    repo = FakeNaiveRagRepo(documents=[_document()], rag=_new_rag())

    await _index(
        repo,
        7,
        embedding_connection={"api_base": "http://gateway/v1"},
        embedding_parameters={"dimensions": 256},
    )

    request = embedding_api.await_args.kwargs
    assert request["api_base"] == "http://gateway/v1"
    assert request["dimensions"] == 256


async def test_the_main_secret_argument_names_the_key_sent_to_the_embedding_provider(
    embedding_api, monkeypatch
):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", None)
    repo = FakeNaiveRagRepo(documents=[_document()], rag=_new_rag())

    await _index(repo, 7, embedding_main_secret_argument="oci_key")

    request = embedding_api.await_args.kwargs
    assert "oci_key" in request
    assert "api_key" not in request


async def test_sealed_header_markers_reach_the_embedding_provider_decrypted(
    embedding_api, monkeypatch
):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", None)
    repo = FakeNaiveRagRepo(documents=[_document()], rag=_new_rag())

    await _index(
        repo,
        7,
        embedding_extra_headers={"Authorization": f"Bearer {sealed_marker('gateway-token')}"},
    )

    assert embedding_api.await_args.kwargs["extra_headers"] == {
        "Authorization": "Bearer gateway-token"
    }


@pytest.mark.parametrize(
    ("field", "command_fields"),
    [
        ("embedding API key", {"embedding_api_key": "sk-never-sealed"}),
        (
            "embedding request headers",
            {"embedding_extra_headers": {"X-Key": "epicstaff_secret(sk-never-sealed)"}},
        ),
    ],
    ids=["api-key", "header-marker"],
)
async def test_secret_that_cannot_be_decrypted_fails_the_rag_without_its_value(
    embedding_api, field, command_fields
):
    rag = _new_rag()
    repo = FakeNaiveRagRepo(documents=[_document()], rag=rag)
    logged: list[str] = []
    # diagnose=False as in the service's own sink, which keeps frame values out of tracebacks.
    sink_id = logger.add(logged.append, level="DEBUG", diagnose=False)
    try:
        with pytest.raises(SecretDecryptError):
            await _index(repo, 7, **command_fields)
    finally:
        logger.remove(sink_id)

    assert embedding_api.await_count == 0
    assert rag.status == IndexStatusEnum.FAILED
    assert rag.failure == IndexingFailure(
        code=KnowledgeErrorCode.SECRET_DECRYPT_FAILED, fields={"field": field}
    )
    assert logged
    assert "sk-never-sealed" not in "".join(logged)


async def test_run_records_embedding_tokens_and_priced_cost(embedding_api, monkeypatch):
    embedding_api.return_value = _provider_response(prompt_tokens=10)
    monkeypatch.setattr(naive_indexer, "embedding_cost", lambda model, tokens: tokens * 1e-7)
    repo = FakeNaiveRagRepo(documents=[_document()], rag=_new_rag())

    await _index(repo, 7)

    (run,) = repo.usage_runs
    assert run.embedding_tokens == 20  # two chunks, 10 tokens each
    assert run.llm_input_tokens is None
    assert run.llm_output_tokens is None
    assert run.cost_usd == 20 * 1e-7


async def test_run_records_null_cost_for_unpriced_embedding_model(embedding_api):
    embedding_api.return_value = _provider_response(prompt_tokens=10)
    unpriced = DEFAULT_EMBEDDING_CONFIG.model_copy(update={"model": "no-such-embedding-model"})
    repo = FakeNaiveRagRepo(documents=[_document()], rag=_new_rag(), embedding_config=unpriced)

    await _index(repo, 7)

    (run,) = repo.usage_runs
    assert run.embedding_tokens == 20
    assert run.cost_usd is None


async def test_run_records_tokens_consumed_before_a_chunk_fails(embedding_api):
    embedding_api.side_effect = [
        _provider_response(prompt_tokens=10),
        RuntimeError("provider down"),
    ]
    repo = FakeNaiveRagRepo(documents=[_document()], rag=_new_rag())

    await _index(repo, 7)

    (run,) = repo.usage_runs
    assert run.embedding_tokens == 10


async def test_run_that_consumed_nothing_records_no_usage(embedding_api):
    document = _document(status=DocumentStatusEnum.COMPLETED, last_indexing_config=PARAGRAPH_CONFIG)
    repo = FakeNaiveRagRepo(documents=[document], rag=_new_rag())

    await _index(repo, 7)

    assert repo.usage_runs == []


async def test_cancelled_run_records_tokens_consumed_so_far(embedding_api):
    embedding_api.side_effect = [_provider_response(prompt_tokens=10), asyncio.CancelledError()]
    repo = FakeNaiveRagRepo(documents=[_document()], rag=_new_rag())

    with pytest.raises(asyncio.CancelledError):
        await _index(repo, 7)

    (run,) = repo.usage_runs
    assert run.embedding_tokens == 10


async def test_json_document_with_a_byte_order_mark_is_indexed(embedding_api):
    """Windows editors may start a UTF-8 file with a byte order mark; the JSON stays valid."""
    document = _document(
        1,
        name="doc.json",
        content=b'\xef\xbb\xbf{"greeting": "hello"}',
        config=ChunkingConfig(chunk_strategy=ChunkStrategyEnum.JSON, chunk_size=50, chunk_overlap=0),
    )
    repo = FakeNaiveRagRepo(documents=[document], rag=_new_rag())

    await _index(repo, 1)

    assert document.status == DocumentStatusEnum.COMPLETED
    assert repo.saved_indexed_chunks


async def test_run_claims_its_documents_in_one_transaction_before_reading_files(
    embedding_api,
):
    """An edit of a file in django_app takes the RAG row lock too, so it waits for the claim or sees it."""
    repo = FakeNaiveRagRepo(documents=[_document(1), _document(2)], rag=_new_rag())

    await _index(
        repo, 1, 2, content_reader=FakeDocumentContentReader(_STORED_FILES, events=repo.events)
    )

    claim = repo.events[: repo.events.index("end") + 1]
    assert claim == [
        "begin",
        ("get_rag", True),
        ("update_rag", IndexStatusEnum.PROCESSING, frozenset({1, 2})),
        "commit",
        "end",
    ]
    # Documents turn processing one by one, when their files are read, not at the claim.
    first_document_update = repo.events.index(("update_document", DocumentStatusEnum.PROCESSING))
    assert first_document_update > len(claim)
    assert repo.events.index("read") > first_document_update


async def test_document_whose_file_is_missing_fails_alone(embedding_api):
    missing = _document(1)
    del _STORED_FILES[missing.content_key]
    readable = _document(2)
    repo = FakeNaiveRagRepo(documents=[missing, readable], rag=_new_rag())

    await _index(repo, 1, 2)

    assert missing.status == DocumentStatusEnum.FAILED
    assert missing.failure == IndexingFailure(
        code=KnowledgeErrorCode.DOCUMENT_CONTENT_MISSING, fields={"documents": "'doc.txt'"}
    )
    assert readable.status == DocumentStatusEnum.COMPLETED


async def test_unreachable_storage_fails_the_run_not_each_document(embedding_api):
    document = _document(1)
    rag = _new_rag()
    repo = FakeNaiveRagRepo(documents=[document], rag=rag)

    with pytest.raises(ContentStorageUnavailableError):
        await _index(repo, 1, content_reader=FakeDocumentContentReader(unavailable=True))

    # Put back as it was before the run, not marked failed.
    assert document.status == DocumentStatusEnum.NEW
    assert rag.status == IndexStatusEnum.FAILED


@pytest.mark.parametrize(
    ("document", "expected_message", "expected_level", "expect_traceback"),
    [
        pytest.param(
            _document(name="doc.csv", content=b"h\na\nb", config=ZERO_ROWS_CSV_CONFIG),
            "Refused indexing document(id=7) in RAG(id=1)",
            "WARNING",
            False,
            id="settings-refused",
        ),
        pytest.param(
            _broken_json_document(7),
            "Failed indexing document(id=7) in RAG(id=1)",
            "ERROR",
            True,
            id="chunker-failed",
        ),
    ],
)
async def test_a_failed_document_is_logged_at_the_level_of_who_caused_it(
    embedding_api, document, expected_message, expected_level, expect_traceback
):
    records = []
    sink_id = logger.add(records.append, level="WARNING", format="{message}")
    try:
        await _index(FakeNaiveRagRepo(documents=[document], rag=_new_rag()), 7)
    finally:
        logger.remove(sink_id)

    (record,) = [
        entry.record
        for entry in records
        if entry.record["message"].startswith(expected_message)
    ]
    assert record["level"].name == expected_level
    assert (record["exception"] is not None) is expect_traceback


ONE_UNIT_STEP_FAILURE = IndexingFailure(
    code=KnowledgeErrorCode.INVALID_CHUNKING_CONFIG,
    fields={"reason": "chunk_overlap 1000 is more than half of chunk_size 1001"},
)


async def test_a_config_outside_the_chunking_limits_fails_only_its_document(embedding_api):
    good_document = _document(1)
    one_unit_step = PARAGRAPH_CONFIG.model_copy(update={"chunk_size": 1001, "chunk_overlap": 1000})
    bad_document = _document(2, config=one_unit_step)
    repo = FakeNaiveRagRepo(documents=[good_document, bad_document], rag=_new_rag())

    await _index(repo, 1, 2)

    assert bad_document.status == DocumentStatusEnum.FAILED
    assert bad_document.failure == ONE_UNIT_STEP_FAILURE
    assert good_document.status == DocumentStatusEnum.COMPLETED
    assert _embedded_texts(embedding_api) == ["alpha", "beta"]


async def test_preview_chunks_from_a_config_outside_the_limits_are_not_embedded(embedding_api):
    # Previewed before the limits existed and never indexed, so no last indexing config
    # marks the stored chunks as stale; they would otherwise be embedded as they are.
    one_unit_step = PARAGRAPH_CONFIG.model_copy(update={"chunk_size": 1001, "chunk_overlap": 1000})
    document = _document(
        config=one_unit_step,
        preview_chunks=[PreviewChunk(text=f"chunk {index}") for index in range(3)],
    )
    repo = FakeNaiveRagRepo(documents=[document], rag=_new_rag())

    await _index(repo, 7)

    assert _embedded_texts(embedding_api) == []
    assert repo.saved_indexed_chunks == []
    assert document.status == DocumentStatusEnum.FAILED
    assert document.failure == ONE_UNIT_STEP_FAILURE
