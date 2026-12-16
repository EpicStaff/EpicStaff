import pytest
from domain.enums import ChunkStrategyEnum, DocumentStatusEnum, IndexStatusEnum, KnowledgeErrorCode
from domain.errors import (
    ChunkingError,
    NoPreviewChunksProducedError,
)
from domain.models import ChunkingConfig, Document, IndexingFailure, Rag

FAILURES = [
    pytest.param(
        NoPreviewChunksProducedError(document_id=7, rag_id=1),
        IndexingFailure(
            code=KnowledgeErrorCode.NO_CHUNKS_PRODUCED, fields={"document_id": 7, "rag_id": 1}
        ),
        id="domain-error-keeps-its-ids",
    ),
    pytest.param(
        RuntimeError("401 from https://provider.example: key sk-raw rejected"),
        IndexingFailure(code=KnowledgeErrorCode.UNEXPECTED_ERROR),
        id="unexpected-error-keeps-nothing",
    ),
    pytest.param(
        ExceptionGroup(
            "GraphRAG indexing failed for RAG(id=1) in workflow(s): extract_graph.",
            [ValueError("/srv/graphrag/rag_1/output is not writable")],
        ),
        IndexingFailure(code=KnowledgeErrorCode.UNEXPECTED_ERROR),
        id="exception-group-keeps-nothing",
    ),
]


def _document() -> Document:
    return Document(
        id=7,
        name="doc.txt",
        content_key="knowledge/doc.txt",
        status=DocumentStatusEnum.PROCESSING,
        config=ChunkingConfig(
            chunk_strategy=ChunkStrategyEnum.CHARACTER, chunk_size=50, chunk_overlap=0
        ),
    )


@pytest.mark.parametrize(("error", "expected_failure"), FAILURES)
def test_failure_is_recorded_by_code_and_fields_of_the_error(error, expected_failure):
    assert IndexingFailure.from_error(error) == expected_failure


def test_failed_rag_records_the_failure_and_drops_the_text_of_an_earlier_one():
    rag = Rag(
        id=1,
        status=IndexStatusEnum.PROCESSING,
        indexing_document_ids={7},
        error_message="Text stored by an earlier run.",
    )
    failure = IndexingFailure(code=KnowledgeErrorCode.ALL_DOCUMENTS_FAILED)

    rag.mark_as_failed(failure)

    assert rag.status == IndexStatusEnum.FAILED
    assert rag.failure == failure
    assert rag.error_message is None


def test_failed_document_records_the_failure():
    document = _document()
    failure = IndexingFailure.from_error(ChunkingError(chunker="TokenChunker"))

    document.mark_as_failed(failure)

    assert document.status == DocumentStatusEnum.FAILED
    assert document.failure == failure
    assert document.error_message is None


@pytest.mark.parametrize(
    "reset",
    [
        pytest.param(lambda rag: rag.mark_as_processing({7}), id="processing"),
        pytest.param(lambda rag: rag.mark_as_new(), id="new"),
        pytest.param(lambda rag: rag.mark_as_cancelled(), id="cancelled"),
    ],
)
def test_a_new_run_state_clears_both_the_failure_and_the_stored_text(reset):
    rag = Rag(
        id=1,
        status=IndexStatusEnum.FAILED,
        indexing_document_ids=set(),
        error_message="Text stored by an earlier run.",
    )
    rag.mark_as_failed(IndexingFailure(code=KnowledgeErrorCode.ALL_DOCUMENTS_FAILED))

    reset(rag)

    assert rag.failure is None
    assert rag.error_message is None


def test_a_processing_document_clears_its_failure_and_stored_text():
    document = _document()
    document.error_message = "Text stored by an earlier run."
    document.mark_as_failed(IndexingFailure(code=KnowledgeErrorCode.CHUNKING_FAILED))

    document.mark_as_processing()

    assert document.failure is None
    assert document.error_message is None
