"""Graph RAG index read endpoints: visualization, entity/relationship detail, table data,
table summary and table link pairs.

The endpoints proxy to knowledge_new. The real knowledge client runs; only its HTTP
transport stands in for knowledge_new, so the tests pin the upstream path and query each
endpoint sends. Errors reach the browser as `{status_code, code, message}`.
"""

from functools import partial
from unittest.mock import patch

import httpx
import pytest
from rest_framework import status
from rest_framework.test import APIClient

from rbac.models.enums import Permission, ResourceType
from tables.clients.knowledge import KnowledgeClient
from tables.models.knowledge_models import BaseRagType, GraphRag, SourceCollection
from tests.error_envelope import details_by_attr, error_codes
from tests.rbac_cross_org_fixtures import beta, custom_role_user  # noqa: F401

pytestmark = pytest.mark.django_db

_VIEW_KNOWLEDGE_CLIENT = "tables.views.knowledge_views.graph_rag_views.KnowledgeClient"

SAMPLE_VISUALIZATION = {
    "entities": [{"id": "e1", "title": "Entity 1", "type": "organization", "degree": 5}],
    "relationships": [{"id": "r1", "source": "e1", "target": "e1", "weight": 1.0}],
    "total_entities": 1,
    "total_relationships": 1,
}
SAMPLE_TABLE_DATA = {
    "columns": ["id", "title"],
    "rows": [{"id": "e1", "title": "Entity 1"}],
    "total": 1,
    "page": 1,
    "page_size": 10,
}

# endpoint name -> (Django URL template, knowledge_new path template, sample upstream body)
_ENDPOINTS = {
    "visualization": (
        "/api/graph-rag/{pk}/visualization/",
        "/rags/graph/{pk}/visualization/",
        SAMPLE_VISUALIZATION,
    ),
    "entity-detail": (
        "/api/graph-rag/{pk}/entity/e1/",
        "/rags/graph/{pk}/entity/e1/",
        {"description": "d"},
    ),
    "relationship-detail": (
        "/api/graph-rag/{pk}/relationship/r1/",
        "/rags/graph/{pk}/relationship/r1/",
        {"description": "d"},
    ),
    "table-summary": (
        "/api/graph-rag/{pk}/table-summary/",
        "/rags/graph/{pk}/table-summary/",
        {"tables": [{"name": "entities", "label": "Entities", "count": 1}]},
    ),
    "table-data": (
        "/api/graph-rag/{pk}/tables/entities/",
        "/rags/graph/{pk}/tables/entities/",
        SAMPLE_TABLE_DATA,
    ),
    # Not per rag: the body is a static per-service matrix.
    "table-link-pairs": (
        "/api/graph-rag/table-link-pairs/",
        "/rags/graph/table-link-pairs/",
        {"entities": ["relationships"], "relationships": ["entities"]},
    ),
}
_PER_RAG_ENDPOINTS = [name for name in _ENDPOINTS if name != "table-link-pairs"]


class FakeKnowledgeNew:
    """Answers every request with `status_code` and `body`, or raises `error`."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.status_code = 200
        self.body: dict = {}
        self.error: Exception | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return httpx.Response(self.status_code, json=self.body)


@pytest.fixture
def knowledge_new():
    fake = FakeKnowledgeNew()
    client_over_fake = partial(KnowledgeClient, transport=httpx.MockTransport(fake.handle))
    with patch(_VIEW_KNOWLEDGE_CLIENT, client_over_fake):
        yield fake


@pytest.fixture
def graph_rag(default_org):
    return _make_graph_rag(default_org)


def _make_graph_rag(org):
    collection = SourceCollection.objects.create(collection_name="vis-col", org=org)
    base_rag = BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.GRAPH
    )
    return GraphRag.objects.create(base_rag_type=base_rag)


def _url(endpoint_name: str, graph_rag: GraphRag) -> str:
    return _ENDPOINTS[endpoint_name][0].format(pk=graph_rag.graph_rag_id)


@pytest.mark.parametrize("endpoint_name", list(_ENDPOINTS))
def test_endpoint_returns_what_knowledge_new_answers_at_its_path(
    auth_client, graph_rag, knowledge_new, endpoint_name
):
    _, upstream_path, upstream_body = _ENDPOINTS[endpoint_name]
    knowledge_new.body = upstream_body

    response = auth_client.get(_url(endpoint_name, graph_rag))

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == upstream_body
    assert [request.url.path for request in knowledge_new.requests] == [
        upstream_path.format(pk=graph_rag.graph_rag_id)
    ]


@pytest.mark.parametrize("endpoint_name", _PER_RAG_ENDPOINTS)
def test_graph_rag_of_another_org_is_404(auth_client, beta, knowledge_new, endpoint_name):  # noqa: F811
    response = auth_client.get(_url(endpoint_name, _make_graph_rag(beta)))

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert knowledge_new.requests == []


@pytest.mark.parametrize("endpoint_name", list(_ENDPOINTS))
def test_member_without_knowledge_read_is_403(
    custom_role_user,  # noqa: F811
    default_org,
    graph_rag,
    knowledge_new,
    endpoint_name,
):
    user = custom_role_user(
        default_org, "graph-reader-no-knowledge@example.com", {ResourceType.FLOWS: Permission.READ}
    )
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))

    response = client.get(_url(endpoint_name, graph_rag))

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert knowledge_new.requests == []


@pytest.mark.parametrize(
    ("upstream_status", "upstream_body", "upstream_error", "expected_status", "expected_code"),
    [
        (409, {"code": "graph_not_indexed"}, None, 409, "graph_not_indexed"),
        (404, {"detail": "no such rag"}, None, 404, "upstream_resource_not_found"),
        (200, {}, httpx.ConnectError("refused"), 503, "upstream_service_unreachable"),
    ],
    ids=["graph-not-indexed", "upstream-404", "unreachable"],
)
def test_knowledge_new_failure_reaches_the_browser_as_the_error_envelope(
    auth_client,
    graph_rag,
    knowledge_new,
    upstream_status,
    upstream_body,
    upstream_error,
    expected_status,
    expected_code,
):
    knowledge_new.status_code = upstream_status
    knowledge_new.body = upstream_body
    knowledge_new.error = upstream_error

    response = auth_client.get(_url("visualization", graph_rag))

    assert response.status_code == expected_status
    assert error_codes(response.json()) == [expected_code]


@pytest.mark.parametrize(
    ("endpoint_name", "query", "upstream_query"),
    [
        ("visualization", {}, {}),
        (
            "visualization",
            {"max_entities": "1000", "search": "C++"},
            {"max_entities": "1000", "search": "C++"},
        ),
        ("visualization", {"search": ""}, {}),
        ("table-data", {}, {"page": "1", "page_size": "10"}),
        (
            "table-data",
            {"page": "4", "page_size": "100", "search": " C++ "},
            {"page": "4", "page_size": "100", "search": " C++ "},
        ),
    ],
    ids=[
        "visualization-defaults",
        "visualization-search-and-max",
        "visualization-blank-search",
        "table-data-default-paging",
        "table-data-paging-and-search",
    ],
)
def test_query_is_forwarded_to_knowledge_new(
    auth_client, graph_rag, knowledge_new, endpoint_name, query, upstream_query
):
    knowledge_new.body = _ENDPOINTS[endpoint_name][2]

    response = auth_client.get(_url(endpoint_name, graph_rag), query)

    assert response.status_code == status.HTTP_200_OK
    [request] = knowledge_new.requests
    assert dict(request.url.params) == upstream_query


@pytest.mark.parametrize(
    ("endpoint_name", "query", "invalid_parameter"),
    [
        ("visualization", {"max_entities": "0"}, "max_entities"),
        ("visualization", {"max_entities": "1001"}, "max_entities"),
        ("visualization", {"search": "x" * 201}, "search"),
        ("table-data", {"page": "0"}, "page"),
        ("table-data", {"page_size": "101"}, "page_size"),
        ("table-data", {"page_size": "1.5"}, "page_size"),
    ],
    ids=[
        "max-entities-zero",
        "max-entities-over-the-cap",
        "visualization-search-201",
        "page-zero",
        "page-size-101",
        "page-size-not-integer",
    ],
)
def test_invalid_query_is_400_before_knowledge_new_is_called(
    auth_client, graph_rag, knowledge_new, endpoint_name, query, invalid_parameter
):
    response = auth_client.get(_url(endpoint_name, graph_rag), query)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert list(details_by_attr(response.json())) == [invalid_parameter]
    assert knowledge_new.requests == []
