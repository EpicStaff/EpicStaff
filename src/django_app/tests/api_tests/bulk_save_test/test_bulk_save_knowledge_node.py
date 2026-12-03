"""Bulk-save (graphs-save-flow) coverage for KnowledgeNode search_configs.

The bulk path must accept the same nested `search_configs` wrapper the CRUD
endpoint does; a regression here silently dropped it and stored search_configs
as null.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from tables.models.graph_models import KnowledgeNode
from tables.models.knowledge_models import (
    KnowledgeNodeGraphRagBasicSearchConfig,
    KnowledgeNodeGraphRagLocalSearchConfig,
    KnowledgeNodeNaiveRagSearchConfig,
)
from tables.services.converter_service import ConverterService
from tests.fixtures import *  # noqa: F401,F403


@pytest.fixture
def auth_client(api_client, regular_user, default_org):
    # tests settings clear auth classes, so a Bearer token never resolves to a
    # user and HasOrgPermission 403s — force_authenticate + active-org header is
    # the working pattern for org-scoped endpoints here.
    api_client.force_authenticate(user=regular_user)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return api_client


def _save_url(graph_id: int) -> str:
    return reverse("graphs-save-flow", args=[graph_id])


@pytest.mark.django_db
def test_create_knowledge_node_with_naive_search_config(auth_client, graph):
    """Nested search_configs.naive must persist as a naive config row."""
    payload = {
        "save_version": graph.save_version,
        "knowledge_node_list": [
            {
                "graph": graph.id,
                "node_name": "KB Retriever",
                "search_configs": {
                    "naive": {"search_limit": 3, "similarity_threshold": 0.2}
                },
            }
        ],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_200_OK, resp.content
    node = KnowledgeNode.objects.get(graph=graph, node_name="KB Retriever")
    cfg = KnowledgeNodeNaiveRagSearchConfig.objects.get(knowledge_node=node)
    assert cfg.search_limit == 3
    assert float(cfg.similarity_threshold) == 0.2


@pytest.mark.django_db
def test_create_knowledge_node_with_graph_basic_search_config(auth_client, graph):
    """Nested search_configs.graph routes search_method onto the node and its
    basic params onto the basic config row."""
    payload = {
        "save_version": graph.save_version,
        "knowledge_node_list": [
            {
                "graph": graph.id,
                "node_name": "KB Graph",
                "search_configs": {
                    "graph": {
                        "search_method": "basic",
                        "basic": {"k": 8, "max_context_tokens": 8000},
                    }
                },
            }
        ],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_200_OK, resp.content
    node = KnowledgeNode.objects.get(graph=graph, node_name="KB Graph")
    assert node.search_method == "basic"
    assert (
        KnowledgeNodeGraphRagBasicSearchConfig.objects.get(knowledge_node=node).k == 8
    )


@pytest.mark.django_db
def test_create_knowledge_node_malformed_search_configs_returns_400(auth_client, graph):
    """A non-dict search_configs must be rejected with 400, not crash the write."""
    payload = {
        "save_version": graph.save_version,
        "knowledge_node_list": [
            {
                "graph": graph.id,
                "node_name": "KB Bad Shape",
                "search_configs": ["not", "a", "dict"],
            }
        ],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    assert not KnowledgeNode.objects.filter(
        graph=graph, node_name="KB Bad Shape"
    ).exists()


@pytest.mark.django_db
def test_create_knowledge_node_out_of_range_value_returns_400(auth_client, graph):
    """Out-of-range config values must be rejected with 400 (same validation as
    the CRUD path), not written to the DB."""
    payload = {
        "save_version": graph.save_version,
        "knowledge_node_list": [
            {
                "graph": graph.id,
                "node_name": "KB Bad Value",
                "search_configs": {
                    "naive": {"search_limit": 3, "similarity_threshold": 5.0}
                },
            }
        ],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    assert not KnowledgeNode.objects.filter(
        graph=graph, node_name="KB Bad Value"
    ).exists()


@pytest.mark.django_db
def test_update_knowledge_node_without_search_configs_keeps_existing(
    auth_client, graph
):
    """Omitting search_configs on update must leave the stored row untouched."""
    node = KnowledgeNode.objects.create(graph=graph, node_name="KB Keep")
    KnowledgeNodeNaiveRagSearchConfig.objects.create(
        knowledge_node=node, search_limit=9
    )

    payload = {
        "save_version": graph.save_version,
        "knowledge_node_list": [
            {"id": node.id, "graph": graph.id, "node_name": "KB Keep Renamed"},
        ],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_200_OK, resp.content
    assert (
        KnowledgeNodeNaiveRagSearchConfig.objects.get(knowledge_node=node).search_limit
        == 9
    )


@pytest.mark.django_db
def test_update_proportion_exceeding_one_with_stored_value_returns_400(auth_client, graph):
    node = KnowledgeNode.objects.create(graph=graph, node_name="KB Local")
    KnowledgeNodeGraphRagLocalSearchConfig.objects.create(
        knowledge_node=node, text_unit_prop=0.5, community_prop=0.1
    )

    payload = {
        "save_version": graph.save_version,
        "knowledge_node_list": [
            {
                "id": node.id,
                "graph": graph.id,
                "node_name": "KB Local Renamed",
                "search_configs": {"graph": {"local": {"community_prop": 0.9}}},
            }
        ],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    node.refresh_from_db()
    assert node.node_name == "KB Local"
    assert KnowledgeNodeGraphRagLocalSearchConfig.objects.get(knowledge_node=node).community_prop == 0.1


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("sent", "stored"),
    [({"continue_on_search_error": True}, True), ({}, False)],
    ids=["switched-on", "omitted"],
)
def test_create_knowledge_node_stores_continue_on_search_error_and_sends_it_to_the_session(
    auth_client, graph, sent, stored
):
    payload = {
        "save_version": graph.save_version,
        "knowledge_node_list": [{"graph": graph.id, "node_name": "KB Continue", **sent}],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_200_OK, resp.content
    node = KnowledgeNode.objects.get(graph=graph, node_name="KB Continue")
    assert node.continue_on_search_error is stored
    session_node = ConverterService().convert_knowledge_node_to_pydantic(
        node, resolver=lambda node_id: "knowledge"
    )
    assert session_node.continue_on_search_error is stored


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("sent", "stored"),
    [({}, True), ({"continue_on_search_error": False}, False)],
    ids=["omitted-keeps-it", "switched-off"],
)
def test_update_knowledge_node_continue_on_search_error(auth_client, graph, sent, stored):
    node = KnowledgeNode.objects.create(
        graph=graph, node_name="KB Continue", continue_on_search_error=True
    )

    payload = {
        "save_version": graph.save_version,
        "knowledge_node_list": [
            {"id": node.id, "graph": graph.id, "node_name": "KB Continue Renamed", **sent}
        ],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_200_OK, resp.content
    node.refresh_from_db()
    assert node.node_name == "KB Continue Renamed"
    assert node.continue_on_search_error is stored
