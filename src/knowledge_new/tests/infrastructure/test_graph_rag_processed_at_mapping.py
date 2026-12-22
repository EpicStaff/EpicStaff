"""What an update of a graph RAG row writes to `processed_at`, the marker that the RAG
has index data to show. The repository's UPDATE sets exactly the mapper's values, so a
column absent from them keeps its stored value."""

import types
from datetime import UTC, datetime

from domain.enums import IndexStatusEnum, SlotEnum
from domain.models import IndexingFailure, Rag
from infrastructure.database.mappers.graph import graph_rag_orm_to_rag, graph_rag_update_values

EARLIER_INDEX = datetime(2026, 1, 15, 9, 30, tzinfo=UTC)
NEW_INDEX = datetime(2026, 2, 1, 12, 0, tzinfo=UTC)


def _stored_graph_rag(*, processed_at: datetime | None) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        graph_rag_id=1,
        rag_status=IndexStatusEnum.COMPLETED,
        indexing_document_config_ids=[],
        error_message=None,
        outdated_reasons={},
        slot=SlotEnum.A,
        processed_at=processed_at,
    )


def _update(row: types.SimpleNamespace, rag: Rag) -> None:
    for column, value in graph_rag_update_values(rag).items():
        setattr(row, column, value)


def test_a_rag_loaded_and_failed_writes_back_the_processed_at_it_was_loaded_with():
    row = _stored_graph_rag(processed_at=EARLIER_INDEX)
    rag = graph_rag_orm_to_rag(row)
    rag.mark_as_failed(IndexingFailure.from_error(ValueError("boom")))

    _update(row, rag)

    assert row.processed_at == EARLIER_INDEX


def test_a_rag_stamped_by_a_finished_run_writes_its_processed_at():
    row = _stored_graph_rag(processed_at=None)
    rag = Rag(
        id=1, status=IndexStatusEnum.COMPLETED, indexing_document_ids=set(), processed_at=NEW_INDEX
    )

    _update(row, rag)

    assert row.processed_at == NEW_INDEX
