"""What a document's row is updated with once its indexing run changes its status."""

import pytest
from domain.enums import ChunkStrategyEnum, DocumentStatusEnum
from domain.models import ChunkingConfig, Document
from infrastructure.database.mappers.naive import document_update_values
from infrastructure.database.models import NaiveRagDocumentConfig
from sqlalchemy import update


def _written_columns(status: DocumentStatusEnum) -> dict:
    """The columns and values of the UPDATE; compiling it refuses a column the model lacks."""
    document = Document(
        id=7,
        name="doc.txt",
        content_key="knowledge/doc.txt",
        status=status,
        config=ChunkingConfig(
            chunk_strategy=ChunkStrategyEnum.CHARACTER, chunk_size=50, chunk_overlap=0
        ),
    )
    statement = update(NaiveRagDocumentConfig).values(**document_update_values(document))
    return statement.compile().params


def test_an_indexed_document_is_no_longer_outdated_by_its_old_reasons():
    assert _written_columns(DocumentStatusEnum.COMPLETED).get("outdated_reasons") == {}


@pytest.mark.parametrize(
    "status", [status for status in DocumentStatusEnum if status != DocumentStatusEnum.COMPLETED]
)
def test_a_document_that_is_not_indexed_keeps_its_stored_outdated_reasons(status):
    assert "outdated_reasons" not in _written_columns(status)
