from domain.models import Document, Rag
from user_messages import indexing_failure_message

__all__ = ["stored_error_message"]


def stored_error_message(entity: Rag | Document) -> str | None:
    """Return the `error_message` column value for a RAG or document.

    django_app serves the column to the browser as is, so a failure recorded in this run
    is stored as its user text. Without one the text loaded with the row is kept, so an
    update that doesn't touch the failure leaves the column as it was.
    """
    if entity.failure is not None:
        return indexing_failure_message(entity.failure)
    return entity.error_message
