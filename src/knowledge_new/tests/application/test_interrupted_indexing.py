"""What startup recovery leaves behind for a RAG whose index run a restart ended.

An index run is an in-memory task, so a restart leaves the stored status at
`processing` and the ids of the documents it claimed filled. Both must be cleared,
or the RAG can be neither cancelled, re-indexed nor deleted.
"""

import copy
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from application.commands import RemoveRag
from application.orchestrators.removing.strategies import graph_remover
from application.orchestrators.removing.strategies.graph_remover import (
    GraphRagRemoveOrchestrator,
)
from domain.enums import IndexStatusEnum, SlotEnum
from domain.models import Rag
from infrastructure.database.mappers.stored_failure import stored_error_message

INTERRUPTED_TEXT = "Indexing was interrupted by a service restart. Start it again."


class FakeRagRepo:
    """Rows as the database holds them: a write is visible after `commit` only."""

    def __init__(self, uow: "FakeUoW", rags: list[Rag]):
        self._uow = uow
        self.committed: dict[int, Rag] = {rag.id: rag for rag in rags}
        self.error_messages: dict[int, str | None] = {rag.id: rag.error_message for rag in rags}
        self._pending: dict[int, Rag] = {}
        self._pending_messages: dict[int, str | None] = {}

    def _discard(self):
        self._pending.clear()
        self._pending_messages.clear()

    def _apply(self):
        self.committed.update(self._pending)
        self.error_messages.update(self._pending_messages)
        self._discard()

    async def get_rag(self, rag_id: int, *, for_update: bool = False) -> Rag | None:
        rag = self.committed.get(rag_id)
        return copy.deepcopy(rag) if rag else None

    async def get_interrupted_rags(self) -> list[Rag]:
        return [
            copy.deepcopy(rag)
            for rag in self.committed.values()
            if rag.status == IndexStatusEnum.PROCESSING or rag.indexing_document_ids
        ]

    async def update_rag(self, rag: Rag):
        self._pending[rag.id] = copy.deepcopy(rag)
        self._pending_messages[rag.id] = stored_error_message(rag)


class FakeNaiveRagRepo(FakeRagRepo):
    """Only the naive repository resets documents; the graph one has no such method."""

    def __init__(self, uow: "FakeUoW", rags: list[Rag]):
        super().__init__(uow, rags)
        self.documents_reset = False
        self._pending_reset = False

    def _discard(self):
        super()._discard()
        self._pending_reset = False

    def _apply(self):
        self.documents_reset = self.documents_reset or self._pending_reset
        self._pending_reset = False
        super()._apply()

    async def reset_processing_documents(self) -> None:
        self._pending_reset = True


class FakeUoW:
    def __init__(self, *, naive: list[Rag] = (), graph: list[Rag] = ()):
        self.naive_rag_repo = FakeNaiveRagRepo(self, list(naive))
        self.graph_rag_repo = FakeRagRepo(self, list(graph))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.rollback()
        return False

    async def commit(self):
        self.naive_rag_repo._apply()
        self.graph_rag_repo._apply()

    async def rollback(self):
        self.naive_rag_repo._discard()
        self.graph_rag_repo._discard()


def _recovery(uow: FakeUoW):
    from application.interrupted_indexing import InterruptedIndexingRecovery

    return InterruptedIndexingRecovery(uow)


def _processing_rag(rag_id: int, **fields) -> Rag:
    return Rag(
        id=rag_id,
        status=IndexStatusEnum.PROCESSING,
        indexing_document_ids={11, 12},
        **fields,
    )


@pytest.mark.parametrize("repo_name", ["naive_rag_repo", "graph_rag_repo"])
async def test_a_processing_rag_is_failed_with_the_restart_text_and_holds_no_documents(repo_name):
    rag = _processing_rag(5)
    uow = FakeUoW(**{"naive" if repo_name == "naive_rag_repo" else "graph": [rag]})

    await _recovery(uow).execute()

    repo = getattr(uow, repo_name)
    assert repo.committed[5].status == IndexStatusEnum.FAILED
    assert repo.committed[5].indexing_document_ids == set()
    assert repo.error_messages[5] == INTERRUPTED_TEXT


async def test_recovery_keeps_the_graph_slot_the_reasons_and_the_earlier_processed_time():
    processed_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    rag = _processing_rag(
        6,
        slot=SlotEnum.B,
        processed_at=processed_at,
        outdated_reasons={"chunk_size": "changed"},
    )
    uow = FakeUoW(graph=[rag])

    await _recovery(uow).execute()

    stored = uow.graph_rag_repo.committed[6]
    assert (stored.slot, stored.processed_at, stored.outdated_reasons) == (
        SlotEnum.B,
        processed_at,
        {"chunk_size": "changed"},
    )


@pytest.mark.parametrize("repo_name", ["naive_rag_repo", "graph_rag_repo"])
async def test_an_outdated_rag_with_leftover_ids_only_loses_the_ids(repo_name):
    # A Django edit can mark the RAG outdated while a run is going on.
    rag = Rag(
        id=8,
        status=IndexStatusEnum.OUTDATED,
        indexing_document_ids={3},
        outdated_reasons={"embedder": "changed"},
        error_message="earlier text",
    )
    uow = FakeUoW(**{"naive" if repo_name == "naive_rag_repo" else "graph": [rag]})

    await _recovery(uow).execute()

    repo = getattr(uow, repo_name)
    stored = repo.committed[8]
    assert stored.indexing_document_ids == set()
    assert stored.status == IndexStatusEnum.OUTDATED
    assert stored.outdated_reasons == {"embedder": "changed"}
    assert repo.error_messages[8] == "earlier text"


async def test_stuck_documents_are_reset_and_committed_even_when_no_rag_is_interrupted():
    # A document can be stuck while its RAG is not.
    uow = FakeUoW(naive=[Rag(id=1, status=IndexStatusEnum.COMPLETED, indexing_document_ids=set())])

    await _recovery(uow).execute()

    assert uow.naive_rag_repo.documents_reset is True


async def test_documents_are_reset_together_with_an_interrupted_naive_rag():
    uow = FakeUoW(naive=[_processing_rag(2)])

    await _recovery(uow).execute()

    assert uow.naive_rag_repo.documents_reset is True


async def test_a_rag_that_was_not_interrupted_is_left_alone():
    rag = Rag(id=9, status=IndexStatusEnum.COMPLETED, indexing_document_ids=set())
    uow = FakeUoW(graph=[rag])

    await _recovery(uow).execute()

    assert uow.graph_rag_repo.committed[9].status == IndexStatusEnum.COMPLETED


async def test_a_recovered_graph_rag_can_be_deleted(monkeypatch):
    uow = FakeUoW(graph=[_processing_rag(4)])
    removed = SimpleNamespace(opened=[])

    class FakeStorage:
        async def clear(self):
            removed.opened.append("cleared")

    monkeypatch.setattr(graph_remover, "create_storage", lambda config: FakeStorage())

    await _recovery(uow).execute()
    await GraphRagRemoveOrchestrator(uow).execute(RemoveRag(rag_id=4))

    assert removed.opened == ["cleared"]
