from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from domain.errors import (
    ContentStorageUnavailableError,
    DocumentContentMissingError,
    DocumentNotFoundError,
    EmbeddingConfigNotFoundError,
    EntityNotFoundError,
    GraphArtifactsNotReadyError,
    GraphNotIndexedError,
    GraphRagConfigNotFoundError,
    InvalidArtifactArchiveError,
    InvalidChunkingConfigError,
    KnowledgeError,
    NotRunningOperationError,
    RagInProcessingError,
    RagNotFoundError,
    RelationshipNotFoundError,
    UnsupportedError,
)
from foundation.schemas import ErrorResponseSchema
from litestar import Request, Response, status_codes
from loguru import logger
from src.shared.spend import SpendLimitReached
from user_messages import user_message

__all__ = ["get_error_handlers"]

INTERNAL_ERROR_DETAIL = "The knowledge service failed to process the request."


@dataclass(frozen=True)
class ClientErrorAnswer:
    """How a domain error the caller can resolve is answered and logged."""

    status_code: int
    response_code: str
    log_level: Literal["INFO", "WARNING"]


# A missing resource or a state the caller can change is routine, so INFO. A request
# this service doesn't support is likely a caller bug, so WARNING.
_NOT_FOUND = ClientErrorAnswer(status_codes.HTTP_404_NOT_FOUND, "not_found", "INFO")

# The response `code`s are matched by django_app (`graph_not_indexed`,
# `graph_artifacts_not_ready`) and the agent's knowledge search (`not_found`,
# `graph_not_indexed`): never rename one. A subclass answers like its parent; its own
# domain code still picks the text.
CLIENT_ERROR_ANSWERS: dict[type[KnowledgeError], ClientErrorAnswer] = {
    RagNotFoundError: _NOT_FOUND,
    DocumentNotFoundError: _NOT_FOUND,
    EmbeddingConfigNotFoundError: _NOT_FOUND,
    EntityNotFoundError: _NOT_FOUND,
    GraphRagConfigNotFoundError: _NOT_FOUND,
    NotRunningOperationError: _NOT_FOUND,
    RelationshipNotFoundError: _NOT_FOUND,
    # The RAG exists but has no index output yet: a state the caller can resolve by
    # indexing, not a missing resource.
    GraphNotIndexedError: ClientErrorAnswer(
        status_codes.HTTP_409_CONFLICT, "graph_not_indexed", "INFO"
    ),
    UnsupportedError: ClientErrorAnswer(
        status_codes.HTTP_400_BAD_REQUEST, "unsupported", "WARNING"
    ),
    InvalidArtifactArchiveError: ClientErrorAnswer(
        status_codes.HTTP_400_BAD_REQUEST, "invalid_artifact_archive", "WARNING"
    ),
    InvalidChunkingConfigError: ClientErrorAnswer(
        status_codes.HTTP_400_BAD_REQUEST, "invalid_chunking_config", "WARNING"
    ),
    GraphArtifactsNotReadyError: ClientErrorAnswer(
        status_codes.HTTP_409_CONFLICT, "graph_artifacts_not_ready", "INFO"
    ),
    RagInProcessingError: ClientErrorAnswer(
        status_codes.HTTP_409_CONFLICT, "rag_in_processing", "INFO"
    ),
    # The row is there, its file is not: no retry helps, so it is a 404 with its own code.
    DocumentContentMissingError: ClientErrorAnswer(
        status_codes.HTTP_404_NOT_FOUND, "document_content_missing", "WARNING"
    ),
    # Storage that is down clears with time, so the caller is told to retry, not given a 500.
    ContentStorageUnavailableError: ClientErrorAnswer(
        status_codes.HTTP_503_SERVICE_UNAVAILABLE, "storage_unavailable", "WARNING"
    ),
}


ErrorHandlerKey = type[Exception] | int


def get_error_handlers() -> dict[ErrorHandlerKey, Callable[[Request, Exception], Response]]:
    return {
        **dict.fromkeys(CLIENT_ERROR_ANSWERS, handle_client_error),
        SpendLimitReached: handle_spend_limit_reached,
        # Registered by status code too, Litestar's fallback for any exception that no
        # handler claims by type. Without it an unexpected error is answered with
        # Litestar's own body (a traceback while KNOWLEDGE_DEBUG is on) and, with debug
        # off, is not logged at all.
        KnowledgeError: handle_server_error,
        status_codes.HTTP_500_INTERNAL_SERVER_ERROR: handle_server_error,
    }


def _client_error_answer(error: KnowledgeError) -> ClientErrorAnswer:
    # Litestar picks the handler by the error's MRO, so one of its classes is listed.
    return next(
        CLIENT_ERROR_ANSWERS[error_class]
        for error_class in type(error).__mro__
        if error_class in CLIENT_ERROR_ANSWERS
    )


def handle_client_error(request: Request, error: KnowledgeError) -> Response:
    """Answer a domain error the caller can resolve, without the ids it names.

    The detail is the user text for the error's code. The ids and component names stay
    in the log: the error's message in the line, its fields bound as `extra`.
    """
    answer = _client_error_answer(error)
    logger.bind(fields=error.fields).log(
        answer.log_level,
        "{method} {path} answered {status_code} {response_code} ({error_code}): {error}",
        method=request.method,
        path=request.url.path,
        status_code=answer.status_code,
        response_code=answer.response_code,
        error_code=error.code.value,
        error=str(error),
    )
    return Response(
        content={
            "code": answer.response_code,
            "detail": user_message(error.code, error.fields),
        },
        status_code=answer.status_code,
    )


def handle_spend_limit_reached(request: Request, error: SpendLimitReached) -> Response:
    """Answer a spend-limit refusal in the shared envelope; callers stop their session on its code.

    Not logged here: the orchestrator that ran into the limit already logged it.
    """
    status_code = status_codes.HTTP_429_TOO_MANY_REQUESTS
    return Response(
        content=ErrorResponseSchema.for_status(status_code, [error.error_detail()]).model_dump(
            mode="json"
        ),
        status_code=status_code,
    )


def handle_server_error(request: Request, error: Exception) -> Response:
    """Answer a server-side failure with a fixed message and log the exception.

    The exception text describes this service's internals (a provider or driver
    error, a file path), not the caller's request, and some callers pass a 5xx body
    on to users and the LLM. The full exception goes to the server log only.
    """
    logger.opt(exception=error).error(
        "Unhandled {error_type} on {method} {path}",
        error_type=type(error).__name__,
        method=request.method,
        path=request.url.path,
    )
    return Response(
        content={"code": "internal_error", "detail": INTERNAL_ERROR_DETAIL},
        status_code=status_codes.HTTP_500_INTERNAL_SERVER_ERROR,
    )
