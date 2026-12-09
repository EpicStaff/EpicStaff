import domain.errors
import pytest
from domain.errors import DocumentNotFoundError, FileTextExtractingError, KnowledgeError

ERROR_CLASSES = [
    getattr(domain.errors, name) for name in domain.errors.__all__ if name != "KnowledgeError"
]


def test_no_two_error_classes_share_a_code():
    """A class without a code of its own shares the base's, the unexpected failure's."""
    codes = [error_class.code for error_class in [KnowledgeError, *ERROR_CLASSES]]

    assert len(codes) == len(set(codes))


@pytest.mark.parametrize(
    ("error", "expected_fields", "expected_message"),
    [
        pytest.param(
            DocumentNotFoundError(rag_id=7, document_id=12),
            {"rag_id": 7, "document_id": 12},
            "Document(id=12) not found for RAG(id=7).",
            id="document-and-rag-ids",
        ),
        pytest.param(
            FileTextExtractingError(extractor="PdfExtractor"),
            {"extractor": "PdfExtractor"},
            "PdfExtractor failed to extract text from binary content.",
            id="extractor",
        ),
    ],
)
def test_error_keeps_its_fields_and_names_them_in_its_log_message(
    error, expected_fields, expected_message
):
    assert error.fields == expected_fields
    assert str(error) == expected_message
