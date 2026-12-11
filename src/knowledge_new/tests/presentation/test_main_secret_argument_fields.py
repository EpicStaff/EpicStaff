"""Index and search request fields a caller may leave out: key arguments and the embedding key."""

from unittest.mock import MagicMock

import fakeredis
import pytest
from application.ports import AbstractDocumentContentReader, AbstractUnitOfWork
from application.ports.task_register import AbstractTaskRegister
from application.results import SearchResult
from foundation.cryptographer import AbstractCryptographer
from litestar import Litestar
from litestar.di import Provide
from litestar.testing import TestClient
from presentation.rest.controllers import rag as rag_controller
from presentation.rest.controllers.rag import RagController
from presentation.rest.error_handlers import get_error_handlers

SEARCH_BODY = {
    "query": "what is indexed",
    "search_config": {"rag_strategy": "naive", "search_limit": 3, "similarity_threshold": 0.2},
    "embedding_api_key": "sk-embedding",
}
INDEX_BODY = {"document_ids": [7], "embedding_api_key": "sk-embedding"}
OCI_ARGUMENTS = {"embedding_main_secret_argument": "oci_key", "llm_main_secret_argument": "oci_key"}


class _RecordingOrchestrator:
    def __init__(self) -> None:
        self.commands = []

    def execute(self, command):
        # Recorded on the call: index runs the coroutine in a background task nobody awaits.
        self.commands.append(command)
        return self._answer()

    async def _answer(self) -> SearchResult:
        return SearchResult(result="answer")


@pytest.fixture
def orchestrator(monkeypatch) -> _RecordingOrchestrator:
    recording = _RecordingOrchestrator()
    monkeypatch.setattr(rag_controller, "build_search", lambda *args: recording)
    monkeypatch.setattr(rag_controller, "build_indexer", lambda *args: recording)
    return recording


@pytest.fixture
def client(orchestrator):
    app = Litestar(
        route_handlers=[RagController],
        signature_types=[
            AbstractUnitOfWork,
            AbstractCryptographer,
            AbstractTaskRegister,
            AbstractDocumentContentReader,
        ],
        # The orchestrators are replaced, so none of these is used.
        dependencies={
            "uow": Provide(lambda: MagicMock(spec=AbstractUnitOfWork), sync_to_thread=False),
            "cryptographer": Provide(
                lambda: MagicMock(spec=AbstractCryptographer), sync_to_thread=False
            ),
            "task_register": Provide(
                lambda: MagicMock(spec=AbstractTaskRegister), sync_to_thread=False
            ),
            "content_reader": Provide(
                lambda: MagicMock(spec=AbstractDocumentContentReader), sync_to_thread=False
            ),
            "redis": Provide(lambda: fakeredis.FakeAsyncRedis(), sync_to_thread=False),
        },
        exception_handlers=get_error_handlers(),
    )
    with TestClient(app=app) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("path", "body"),
    [("/rags/naive/1/search/", SEARCH_BODY), ("/rags/naive/1/index/", INDEX_BODY)],
    ids=["search", "index"],
)
@pytest.mark.parametrize(
    ("sent", "expected"),
    [({}, ("api_key", "api_key")), (OCI_ARGUMENTS, ("oci_key", "oci_key"))],
    ids=["omitted", "named"],
)
def test_the_request_names_the_argument_each_key_is_sent_as(
    client, orchestrator, path, body, sent, expected
):
    response = client.post(path, json={**body, **sent})

    assert response.status_code in (200, 202)
    (command,) = orchestrator.commands
    assert (command.embedding_main_secret_argument, command.llm_main_secret_argument) == expected


@pytest.mark.parametrize(
    ("path", "body"),
    [("/rags/naive/1/search/", SEARCH_BODY), ("/rags/naive/1/index/", INDEX_BODY)],
    ids=["search", "index"],
)
@pytest.mark.parametrize("sent", [{}, {"embedding_api_key": None}], ids=["omitted", "null"])
def test_a_request_without_an_embedding_key_runs_with_no_key(
    client, orchestrator, path, body, sent
):
    request_body = {field: value for field, value in body.items() if field != "embedding_api_key"}

    response = client.post(path, json={**request_body, **sent})

    assert response.status_code in (200, 202)
    (command,) = orchestrator.commands
    assert command.embedding_api_key is None
