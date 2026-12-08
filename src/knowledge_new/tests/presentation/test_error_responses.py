import domain.errors
import pytest
from domain.errors import (
    ChunkingError,
    DocumentNotFoundError,
    EmbeddingConfigNotFoundError,
    EntityNotFoundError,
    GraphArtifactsNotReadyError,
    GraphNotIndexedError,
    GraphRagConfigNotFoundError,
    IncompleteTableFilterError,
    InvalidArtifactArchiveError,
    InvalidChunkingConfigError,
    NotRunningOperationError,
    RagBeingIndexedError,
    RagHasNoDocumentsError,
    RagInProcessingError,
    RagNotFoundError,
    RelationshipNotFoundError,
    UnsupportedError,
)
from litestar import Litestar, get, status_codes
from litestar.exceptions import HTTPException
from litestar.testing import TestClient
from loguru import logger
from presentation.rest.error_handlers import CLIENT_ERROR_ANSWERS, get_error_handlers

INTERNAL_TEXT = "connection to /var/lib/knowledge/rag-7.db refused by db-internal:5432"
FIXED_BODY = {
    "code": "internal_error",
    "detail": "The knowledge service failed to process the request.",
}
RAG_ID = 9101
DOCUMENT_ID = 9202

# (error, status, response code, user text, log level). The response codes are matched
# by django_app and the agent's knowledge search.
CLIENT_ERRORS = {
    "rag-not-found": (
        lambda: RagNotFoundError(rag_id=RAG_ID),
        404,
        "not_found",
        "The knowledge source wasn't found.",
        "INFO",
    ),
    "document-not-found": (
        lambda: DocumentNotFoundError(rag_id=RAG_ID, document_id=DOCUMENT_ID),
        404,
        "not_found",
        "The document wasn't found.",
        "INFO",
    ),
    "rag-has-no-documents": (
        lambda: RagHasNoDocumentsError(rag_id=RAG_ID),
        404,
        "not_found",
        "The knowledge source has no documents.",
        "INFO",
    ),
    "embedding-config-not-found": (
        lambda: EmbeddingConfigNotFoundError(rag_id=RAG_ID),
        404,
        "not_found",
        "The knowledge source has no embedding settings.",
        "INFO",
    ),
    "graph-config-not-found": (
        lambda: GraphRagConfigNotFoundError(rag_id=RAG_ID),
        404,
        "not_found",
        "The knowledge source has no graph settings.",
        "INFO",
    ),
    "entity-not-found": (
        lambda: EntityNotFoundError(rag_id=RAG_ID, entity_id=f"entity-{DOCUMENT_ID}"),
        404,
        "not_found",
        "The entity wasn't found in the graph.",
        "INFO",
    ),
    "relationship-not-found": (
        lambda: RelationshipNotFoundError(rag_id=RAG_ID, relationship_id=f"link-{DOCUMENT_ID}"),
        404,
        "not_found",
        "The relationship wasn't found in the graph.",
        "INFO",
    ),
    "operation-not-running": (
        lambda: NotRunningOperationError(rag_id=RAG_ID, operation="index"),
        404,
        "not_found",
        "No index is running for this knowledge source.",
        "INFO",
    ),
    "graph-not-indexed": (
        lambda: GraphNotIndexedError(rag_id=RAG_ID),
        409,
        "graph_not_indexed",
        "The graph isn't indexed yet.",
        "INFO",
    ),
    "graph-artifacts-not-ready": (
        lambda: GraphArtifactsNotReadyError(rag_id=RAG_ID),
        409,
        "graph_artifacts_not_ready",
        "The graph files aren't ready yet.",
        "INFO",
    ),
    "rag-in-processing": (
        lambda: RagInProcessingError(rag_id=RAG_ID),
        409,
        "rag_in_processing",
        "The knowledge source can't be removed while it's being processed.",
        "INFO",
    ),
    "rag-being-indexed": (
        lambda: RagBeingIndexedError(rag_id=RAG_ID),
        409,
        "rag_in_processing",
        "The knowledge source is being indexed.",
        "INFO",
    ),
    "unsupported": (
        lambda: UnsupportedError(that="search strategy", got="vector"),
        400,
        "unsupported",
        "The search strategy 'vector' isn't supported.",
        "WARNING",
    ),
    "incomplete-table-filter": (
        lambda: IncompleteTableFilterError(rag_id=RAG_ID, filter_column="title"),
        400,
        "unsupported",
        "The filter column and the filter value must be set together.",
        "WARNING",
    ),
    "invalid-artifact-archive": (
        lambda: InvalidArtifactArchiveError(reason="tar holds a sparse member"),
        400,
        "invalid_artifact_archive",
        "The archive isn't valid: tar holds a sparse member.",
        "WARNING",
    ),
    "invalid-chunking-config": (
        lambda: InvalidChunkingConfigError(reason="chunk_size 9000 is not between 20 and 8000"),
        400,
        "invalid_chunking_config",
        "The chunking settings aren't valid: chunk_size 9000 is not between 20 and 8000.",
        "WARNING",
    ),
}


@get("/domain-failure/")
async def raise_domain_failure() -> None:
    raise ChunkingError(chunker=INTERNAL_TEXT)


@get("/unexpected-failure/")
async def raise_unexpected_failure() -> None:
    raise RuntimeError(INTERNAL_TEXT)


@get("/client-error/{name:str}/")
async def raise_client_error(name: str) -> None:
    make_error = CLIENT_ERRORS[name][0]
    raise make_error()


@get("/unavailable/")
async def raise_unavailable() -> None:
    raise HTTPException(
        status_code=status_codes.HTTP_503_SERVICE_UNAVAILABLE, detail="GraphRAG is unavailable."
    )


@get("/typed-query/")
async def read_typed_query(limit: int) -> dict:
    return {"limit": limit}


@pytest.fixture
def client():
    app = Litestar(
        route_handlers=[
            raise_domain_failure,
            raise_unexpected_failure,
            raise_client_error,
            raise_unavailable,
            read_typed_query,
        ],
        exception_handlers=get_error_handlers(),
    )
    with TestClient(app=app) as test_client:
        yield test_client


@pytest.fixture
def error_log():
    records = []
    sink_id = logger.add(records.append, level="ERROR", format="{message}")
    yield records
    logger.remove(sink_id)


@pytest.fixture
def full_log():
    records = []
    sink_id = logger.add(records.append, level="DEBUG", format="{message}")
    yield records
    logger.remove(sink_id)


@pytest.mark.parametrize(
    ("path", "error_type"),
    [
        ("/domain-failure/", ChunkingError),
        ("/unexpected-failure/", RuntimeError),
    ],
)
def test_server_failure_returns_a_fixed_body_and_logs_the_exception(
    client, error_log, path, error_type
):
    response = client.get(path)

    assert response.status_code == 500
    assert response.json() == FIXED_BODY
    assert INTERNAL_TEXT not in response.text
    assert len(error_log) == 1
    logged_exception = error_log[0].record["exception"]
    assert logged_exception.type is error_type
    assert INTERNAL_TEXT in str(logged_exception.value)
    assert f"GET {path.rstrip('/')}" in error_log[0].record["message"]


@pytest.mark.parametrize("name", CLIENT_ERRORS)
def test_client_error_answers_its_code_and_user_text_without_ids(client, name):
    _, status_code, code, detail, _ = CLIENT_ERRORS[name]

    response = client.get(f"/client-error/{name}/")

    assert response.status_code == status_code
    assert response.json() == {"code": code, "detail": detail}
    assert str(RAG_ID) not in response.text
    assert str(DOCUMENT_ID) not in response.text


@pytest.mark.parametrize("name", ["document-not-found", "unsupported"])
def test_client_error_is_logged_once_with_the_fields_of_the_error(client, full_log, name):
    make_error, status_code, code, _, log_level = CLIENT_ERRORS[name]
    error = make_error()

    client.get(f"/client-error/{name}/")

    (record,) = [entry.record for entry in full_log]
    assert record["level"].name == log_level
    assert f"answered {status_code} {code} ({error.code.value})" in record["message"]
    assert str(error) in record["message"]
    assert record["extra"]["fields"] == error.fields


@pytest.mark.parametrize(
    ("path", "status_code", "detail_fragment"),
    [
        ("/unavailable/", 503, "GraphRAG is unavailable."),
        ("/typed-query/?limit=many", 400, "Validation failed"),
        ("/no-such-route/", 404, "Not Found"),
    ],
)
def test_litestar_http_errors_are_not_turned_into_a_500(
    client, error_log, path, status_code, detail_fragment
):
    response = client.get(path)

    assert response.status_code == status_code
    assert detail_fragment in response.json()["detail"]
    assert error_log == []


def test_an_error_is_answered_as_a_client_error_exactly_when_it_is_not_server_side():
    for name in domain.errors.__all__:
        error_class = getattr(domain.errors, name)
        answered = any(cls in CLIENT_ERROR_ANSWERS for cls in error_class.__mro__)
        assert answered is not error_class.server_side, error_class.__name__
