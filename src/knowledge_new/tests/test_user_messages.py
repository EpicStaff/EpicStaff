import domain.errors
import pytest
from domain.enums import KnowledgeErrorCode
from domain.errors import (
    NoPreviewChunksProducedError,
    RepositoryError,
    SecretDecryptError,
    UnsupportedError,
)
from domain.models import IndexingFailure
from user_messages import (
    SERVER_SIDE_CODES,
    USER_MESSAGE_TEMPLATES,
    indexing_failure_message,
)

SERVER_ERROR = "Indexing failed because of a server error."


def test_every_code_has_a_user_text_or_is_a_server_side_failure():
    assert set(USER_MESSAGE_TEMPLATES) | SERVER_SIDE_CODES == set(KnowledgeErrorCode)
    assert not set(USER_MESSAGE_TEMPLATES) & SERVER_SIDE_CODES


@pytest.mark.parametrize(
    ("error", "expected_message"),
    [
        pytest.param(
            NoPreviewChunksProducedError(document_id=9202, rag_id=9101),
            "The document produced no chunks.",
            id="no-chunks",
        ),
        pytest.param(
            SecretDecryptError(field="embedding API key"),
            "The embedding API key couldn't be decrypted.",
            id="secret-names-the-field",
        ),
        pytest.param(
            UnsupportedError(that="csv rows_in_chunk (must be an integer of at least 1)", got=0),
            "The csv rows_in_chunk (must be an integer of at least 1) '0' isn't supported.",
            id="unsupported-names-the-input",
        ),
        pytest.param(
            RepositoryError(function="NaiveRagRepository.get_rag"),
            SERVER_ERROR,
            id="repository-error-names-internals",
        ),
        pytest.param(
            RuntimeError("401 from https://provider.example: key sk-raw rejected"),
            SERVER_ERROR,
            id="unexpected-error",
        ),
    ],
)
def test_stored_text_of_a_failure_is_the_user_text_without_ids(error, expected_message):
    message = indexing_failure_message(IndexingFailure.from_error(error))

    assert message == expected_message
    assert "9101" not in message
    assert "9202" not in message


def test_stored_text_when_every_document_failed():
    failure = IndexingFailure(code=KnowledgeErrorCode.ALL_DOCUMENTS_FAILED)

    assert indexing_failure_message(failure) == "Failed to index all documents."


def _error_classes():
    return [getattr(domain.errors, name) for name in domain.errors.__all__]


def test_every_code_stored_as_a_server_error_belongs_to_a_server_side_error():
    server_side_codes = {cls.code for cls in _error_classes() if cls.server_side}

    assert SERVER_SIDE_CODES - {KnowledgeErrorCode.UNEXPECTED_ERROR} <= server_side_codes
