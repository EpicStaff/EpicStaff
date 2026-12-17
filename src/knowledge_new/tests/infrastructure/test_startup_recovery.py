"""The startup hook that ends the runs a restart interrupted."""

from unittest.mock import patch

import pytest
from bootstrap import lifespans
from domain.enums import IndexStatusEnum
from domain.models import Rag
from tests.application.test_interrupted_indexing import INTERRUPTED_TEXT, FakeUoW


def test_the_recovery_hook_is_registered_for_startup():
    assert lifespans.recover_interrupted_indexing in lifespans.get_lifespans("on_startup")


async def test_startup_fails_a_rag_left_processing_by_the_previous_run():
    rag = Rag(id=2, status=IndexStatusEnum.PROCESSING, indexing_document_ids={1})
    fake_uow = FakeUoW(graph=[rag])

    with patch.object(lifespans, "uow", return_value=fake_uow):
        await lifespans.recover_interrupted_indexing()

    assert fake_uow.graph_rag_repo.committed[2].status == IndexStatusEnum.FAILED
    assert fake_uow.graph_rag_repo.error_messages[2] == INTERRUPTED_TEXT


async def test_a_database_error_aborts_startup_instead_of_being_swallowed():
    fake_uow = FakeUoW()

    async def unreachable():
        raise ConnectionError("database down")

    fake_uow.naive_rag_repo.get_interrupted_rags = unreachable

    with (
        patch.object(lifespans, "uow", return_value=fake_uow),
        pytest.raises(ConnectionError, match="database down"),
    ):
        await lifespans.recover_interrupted_indexing()
