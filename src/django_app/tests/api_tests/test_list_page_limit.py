"""`?limit=` on list routes is capped at 1000: a larger value returns one full page and a `next` link.

Without the cap a member could ask for a whole table in one request and tie up a worker.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

import pytest
from django.db import connection, models
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tables.models import FlowAssistant, FlowAssistantConversation, Graph, SourceCollection
from tables.models.graph_models import GraphSessionMessage
from tables.models.knowledge_models import (
    BaseRagType,
    DocumentMetadata,
    GraphRag,
    GraphRagDocument,
    NaiveRag,
    NaiveRagDocumentConfig,
)
from tables.models.session_models import Session
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

ROW_COUNT = 1001
SESSION_MESSAGES_URL = "/api/graph-session-messages/"
COLLECTIONS_URL = "/api/source-collections/"


@pytest.fixture
def acme_member_client(client_as, member_only, acme):
    client = client_as(member_only)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.fixture
def session_with_messages(acme):
    graph = Graph.objects.create(name="Paged messages", org=acme)
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.END, variables={})
    GraphSessionMessage.objects.bulk_create(
        GraphSessionMessage(
            session=session,
            created_at=timezone.now(),
            message_data={"message_type": "start"},
            uuid=uuid.uuid4(),
        )
        for _ in range(ROW_COUNT)
    )
    return session


@pytest.fixture
def graph_with_conversations(acme, member_only):
    graph = Graph.objects.create(name="Paged conversations", org=acme)
    assistant = FlowAssistant.objects.create(graph=graph)
    FlowAssistantConversation.objects.bulk_create(
        FlowAssistantConversation(flow_assistant=assistant, user=member_only)
        for _ in range(ROW_COUNT)
    )
    return graph


@pytest.mark.parametrize(
    ("limit", "expected_page_length"),
    [(None, 50), (10_000_000, 1000)],
)
def test_session_messages_page_is_capped(acme_member_client, session_with_messages, limit, expected_page_length):
    params = {"session_id": session_with_messages.id}
    if limit is not None:
        params["limit"] = limit

    response = acme_member_client.get(SESSION_MESSAGES_URL, params)

    assert response.status_code == 200, response.content
    page = response.json()
    assert page["count"] == ROW_COUNT
    assert len(page["results"]) == expected_page_length
    assert page["next"] is not None


def test_session_messages_next_link_returns_the_rest(acme_member_client, session_with_messages):
    first = acme_member_client.get(SESSION_MESSAGES_URL, {"session_id": session_with_messages.id, "limit": 5000})
    assert first.status_code == 200, first.content
    rest = acme_member_client.get(first.json()["next"])

    assert rest.status_code == 200, rest.content
    assert len(rest.json()["results"]) == ROW_COUNT - 1000
    assert rest.json()["next"] is None


def test_flow_assistant_conversations_page_is_capped(acme_member_client, graph_with_conversations):
    response = acme_member_client.get(
        f"/api/flow-assistants/{graph_with_conversations.id}/conversations/", {"limit": 5000}
    )

    assert response.status_code == 200, response.content
    page = response.json()
    assert page["count"] == ROW_COUNT
    assert len(page["results"]) == 1000
    assert page["next"] is not None


def test_flow_assistant_audit_page_is_capped(superadmin_in_acme, graph_with_conversations):
    response = superadmin_in_acme.get("/api/flow-assistants/audit/conversations/", {"limit": 5000})

    assert response.status_code == 200, response.content
    page = response.json()
    assert page["count"] == ROW_COUNT
    assert len(page["results"]) == 1000
    assert page["next"] is not None


# ---- knowledge lists ----


@dataclass(frozen=True)
class KnowledgeList:
    """A list route holding `ROW_COUNT` rows, and the names its response gives to the parts of a page."""

    url: str
    model: type[models.Model]
    id_key: str
    rows_key: str
    total_key: str
    query: dict = field(default_factory=dict)
    # What the response says besides the page.
    header: dict = field(default_factory=dict)


def _collection_with_documents(org) -> tuple[SourceCollection, list[DocumentMetadata]]:
    collection = SourceCollection.objects.create(collection_name="Paged", org=org)
    # One shared name: an order by name alone does not say which row comes next.
    documents = DocumentMetadata.objects.bulk_create(
        DocumentMetadata(source_collection=collection, file_name="same.txt", file_type="txt", file_size=1)
        for _ in range(ROW_COUNT)
    )
    return collection, documents


def _rag(model, rag_type, collection, status="new"):
    base_rag_type = BaseRagType.objects.create(rag_type=rag_type, source_collection=collection)
    return model.objects.create(base_rag_type=base_rag_type, rag_status=status)


def _documents(org) -> KnowledgeList:
    collection, _ = _collection_with_documents(org)
    # Outside `?collection_id=`: the count and the `next` link must keep the filter.
    other = SourceCollection.objects.create(collection_name="Other", org=org)
    DocumentMetadata.objects.create(source_collection=other, file_name="other.txt")
    return KnowledgeList(
        "/api/documents/",
        DocumentMetadata,
        "document_id",
        "results",
        "count",
        query={"collection_id": collection.pk},
    )


def _collections(org) -> KnowledgeList:
    SourceCollection.objects.bulk_create(
        SourceCollection(collection_name=f"Collection {number}", org=org) for number in range(ROW_COUNT)
    )
    return KnowledgeList(COLLECTIONS_URL, SourceCollection, "collection_id", "results", "count")


def _collection_documents(org) -> KnowledgeList:
    collection, _ = _collection_with_documents(org)
    return KnowledgeList(
        f"{COLLECTIONS_URL}{collection.pk}/documents/",
        DocumentMetadata,
        "document_id",
        "documents",
        "document_count",
        header={"collection_id": collection.pk, "collection_name": "Paged"},
    )


def _naive_rag_configs(org) -> KnowledgeList:
    collection, _ = _collection_with_documents(org)
    # Creating the RAG gives every document of the collection a config.
    rag = _rag(NaiveRag, BaseRagType.RagType.NAIVE, collection)
    return KnowledgeList(
        f"/api/naive-rag/{rag.pk}/document-configs/",
        NaiveRagDocumentConfig,
        "naive_rag_document_id",
        "configs",
        "total_configs",
        header={"naive_rag_id": rag.pk},
    )


def _graph_rag_documents(org) -> KnowledgeList:
    collection, documents = _collection_with_documents(org)
    rag = _rag(GraphRag, BaseRagType.RagType.GRAPH, collection)
    GraphRagDocument.objects.bulk_create(
        GraphRagDocument(graph_rag=rag, document=document) for document in documents
    )
    return KnowledgeList(
        f"/api/graph-rag/{rag.pk}/documents/list/",
        GraphRagDocument,
        "graph_rag_document_id",
        "documents",
        "total_documents",
        header={"graph_rag_id": rag.pk},
    )


KNOWLEDGE_LISTS: list[Callable[..., KnowledgeList]] = [
    _documents,
    _collections,
    _collection_documents,
    _naive_rag_configs,
    _graph_rag_documents,
]


@pytest.fixture(params=KNOWLEDGE_LISTS, ids=lambda build: build.__name__.removeprefix("_"))
def knowledge_list(request, acme) -> KnowledgeList:
    return request.param(acme)


def test_knowledge_list_page_is_capped(acme_member_client, knowledge_list):
    for limit, expected_page_length in [(None, 50), (10, 10), (10_000_000, 1000)]:
        params = dict(knowledge_list.query)
        if limit is not None:
            params["limit"] = limit

        response = acme_member_client.get(knowledge_list.url, params)

        assert response.status_code == 200, response.content
        page = response.json()
        assert knowledge_list.rows_key in page, "the response is not a page"
        assert len(page[knowledge_list.rows_key]) == expected_page_length, f"limit={limit}"
        assert page[knowledge_list.total_key] == ROW_COUNT
        assert page["next"] is not None
        assert page["previous"] is None


def test_walking_a_knowledge_list_returns_every_row_once(acme_member_client, knowledge_list):
    seen_ids = []
    response = acme_member_client.get(knowledge_list.url, {**knowledge_list.query, "limit": 400})
    for _ in range(3):
        assert response.status_code == 200, response.content
        page = response.json()
        assert "next" in page, "the response has no link to the next page"
        assert page.items() >= knowledge_list.header.items()
        seen_ids += [row[knowledge_list.id_key] for row in page[knowledge_list.rows_key]]
        if page["next"] is None:
            break
        # Postgres moves a row it writes to, so rows read without an order change places here.
        knowledge_list.model.objects.filter(pk=seen_ids[0]).update(active=True)
        response = acme_member_client.get(page["next"])

    rows = knowledge_list.model.objects.all()
    if knowledge_list.query:
        rows = rows.filter(source_collection_id=knowledge_list.query["collection_id"])
    assert page["next"] is None
    assert page["previous"] is not None
    assert sorted(seen_ids) == sorted(rows.values_list("pk", flat=True))


def test_collection_list_reads_all_rag_configurations_in_a_constant_number_of_queries(acme_member_client, acme):
    def add_collection(name: str) -> tuple[SourceCollection, list[dict]]:
        collection = SourceCollection.objects.create(collection_name=name, org=acme)
        naive = _rag(NaiveRag, BaseRagType.RagType.NAIVE, collection, status="completed")
        graph = _rag(GraphRag, BaseRagType.RagType.GRAPH, collection, status="failed")
        return collection, [
            {"rag_id": naive.pk, "rag_type": "naive", "status": "completed"},
            {"rag_id": graph.pk, "rag_type": "graph", "status": "failed"},
        ]

    def list_collections() -> tuple[dict[int, list[dict]], int]:
        with CaptureQueriesContext(connection) as queries:
            response = acme_member_client.get(COLLECTIONS_URL)
        assert response.status_code == 200, response.content
        rows = response.json()["results"]
        return {row["collection_id"]: row["rag_configurations"] for row in rows}, len(queries)

    without_rags = SourceCollection.objects.create(collection_name="No RAG", org=acme)
    expected = {without_rags.pk: []}
    first, first_configurations = add_collection("First")
    expected[first.pk] = first_configurations
    list_collections()  # Fills what the first request caches.

    _, query_count_for_two = list_collections()
    for number in range(5):
        collection, configurations = add_collection(f"More {number}")
        expected[collection.pk] = configurations
    listed, query_count_for_seven = list_collections()

    assert listed == expected
    assert query_count_for_seven == query_count_for_two
