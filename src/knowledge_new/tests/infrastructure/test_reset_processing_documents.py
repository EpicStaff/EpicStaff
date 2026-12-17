"""Documents a restart left `processing` get back a status inferred from their history.

The status from before the run is not stored, so it is inferred: a document never indexed
(`indexed_chunk_size` NULL) becomes "new", an indexed one becomes "outdated".

Runs the repository's real SQL against an in-memory SQLite table: the document config
table has no Postgres-only column.
"""

import pytest
from infrastructure.database.models import NaiveRagDocumentConfig
from infrastructure.database.repositories.naive import NaiveRagSQLAlchemyRepository
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session


class SyncSessionAsAsync:
    """Just enough of an async session for the repository: `execute`, run synchronously."""

    def __init__(self, session: Session):
        self._session = session

    async def execute(self, statement, *args, **kwargs):
        return self._session.execute(statement, *args, **kwargs)


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    NaiveRagDocumentConfig.__table__.create(engine)
    with Session(engine) as session:
        yield session


async def test_processing_documents_return_to_new_or_outdated_and_others_stay(session):
    # (document id, status before the restart, chunk size of the last finished index)
    seeded = [
        (1, "processing", None),
        (2, "processing", 512),
        (3, "completed", 512),
        (4, "failed", None),
        (5, "outdated", 256),
        (6, "new", None),
    ]
    session.add_all(
        NaiveRagDocumentConfig(
            naive_rag_id=1 if document_id < 4 else 2,
            document_id=document_id,
            status=status,
            indexed_chunk_size=chunk_size,
        )
        for document_id, status, chunk_size in seeded
    )
    session.commit()

    await NaiveRagSQLAlchemyRepository(SyncSessionAsAsync(session)).reset_processing_documents()

    session.expire_all()
    statuses = dict(
        session.execute(
            select(NaiveRagDocumentConfig.document_id, NaiveRagDocumentConfig.status)
        ).all()
    )
    assert statuses == {
        1: "new",
        2: "outdated",
        3: "completed",
        4: "failed",
        5: "outdated",
        6: "new",
    }
