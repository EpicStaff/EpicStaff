import pytest
from domain.enums import ChunkStrategyEnum, DocumentStatusEnum, IndexStatusEnum
from domain.errors import ChunkingError
from domain.models import ChunkingConfig, Document, IndexingFailure, Rag
from infrastructure.database.mappers.graph import graph_rag_update_values
from infrastructure.database.mappers.naive import document_update_values, naive_rag_update_values
from infrastructure.database.mappers.stored_failure import stored_error_message

EARLIER_TEXT = "Text stored by an earlier run."


def _failed_rag_loaded_from_the_database() -> Rag:
    return Rag(
        id=1, status=IndexStatusEnum.FAILED, indexing_document_ids=set(), error_message=EARLIER_TEXT
    )


def test_an_update_that_does_not_touch_the_failure_keeps_the_stored_text():
    rag = _failed_rag_loaded_from_the_database()

    rag.finish_document(7)

    assert stored_error_message(rag) == EARLIER_TEXT


def _failed_document() -> Document:
    document = Document(
        id=7,
        name="doc.txt",
        content_key="knowledge/doc.txt",
        status=DocumentStatusEnum.PROCESSING,
        config=ChunkingConfig(
            chunk_strategy=ChunkStrategyEnum.CHARACTER, chunk_size=50, chunk_overlap=0
        ),
    )
    document.mark_as_failed(IndexingFailure.from_error(ChunkingError(chunker="TokenChunker")))
    return document


def _failed_rag() -> Rag:
    rag = Rag(id=1, status=IndexStatusEnum.PROCESSING, indexing_document_ids=set())
    rag.mark_as_failed(IndexingFailure.from_error(ChunkingError(chunker="TokenChunker")))
    return rag


@pytest.mark.parametrize(
    ("update_values", "make_entity"),
    [
        pytest.param(naive_rag_update_values, _failed_rag, id="naive-rag"),
        pytest.param(document_update_values, _failed_document, id="naive-document"),
        pytest.param(graph_rag_update_values, _failed_rag, id="graph-rag"),
    ],
)
def test_every_mapper_writes_the_user_text_of_a_new_failure(update_values, make_entity):
    assert update_values(make_entity())["error_message"] == (
        "The text couldn't be split into chunks."
    )
