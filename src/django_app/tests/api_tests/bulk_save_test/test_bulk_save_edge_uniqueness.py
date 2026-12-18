"""A flow holds one edge per (start, end) pair: a repeat is a 400 naming `edge_list`, never a 500."""

import pytest
from django.urls import reverse
from rest_framework import status

from tables.models.graph_models import DecisionTableNode, Edge, PythonNode
from tests.error_envelope import details_by_attr
from tests.fixtures import *  # noqa: F401,F403

TEMP_A = "aaaa0000-0000-0000-0000-000000000001"
TEMP_B = "aaaa0000-0000-0000-0000-000000000002"


def _save(client, graph, **lists):
    graph.refresh_from_db()
    return client.post(
        reverse("graphs-save-flow", args=[graph.id]),
        {"save_version": graph.save_version, **lists},
        format="json",
    )


def _edge(graph, start, end, **extra) -> dict:
    """`start`/`end` are node ids (int) or temp ids (str)."""
    item = {"graph": graph.id, "metadata": {}, **extra}
    item["start_temp_id" if isinstance(start, str) else "start_node_id"] = start
    item["end_temp_id" if isinstance(end, str) else "end_node_id"] = end
    return item


def _python_item(graph, **extra) -> dict:
    return {
        "graph": graph.id,
        "python_code": {"code": "def main(): return 1", "entrypoint": "main", "libraries": []},
        **extra,
    }


@pytest.fixture
def node_a(graph) -> DecisionTableNode:
    return DecisionTableNode.objects.create(graph=graph, node_name="a")


@pytest.fixture
def node_b(graph) -> DecisionTableNode:
    return DecisionTableNode.objects.create(graph=graph, node_name="b")


@pytest.fixture
def node_c(graph) -> DecisionTableNode:
    return DecisionTableNode.objects.create(graph=graph, node_name="c")


def _assert_duplicates_rejected(response, graph, *, edges_before, attrs):
    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert attrs <= set(details_by_attr(response.json())), response.json()
    assert Edge.objects.filter(graph=graph).count() == edges_before


@pytest.mark.django_db
def test_same_new_edge_twice_is_rejected_on_both_items(auth_client, graph, node_a, node_b):
    edge = _edge(graph, node_a.id, node_b.id)

    response = _save(auth_client, graph, edge_list=[edge, dict(edge)])

    _assert_duplicates_rejected(response, graph, edges_before=0, attrs={"edge_list.0", "edge_list.1"})


@pytest.mark.django_db
def test_same_edge_twice_by_temp_ids_is_rejected(auth_client, graph):
    edge = _edge(graph, TEMP_A, TEMP_B)

    response = _save(
        auth_client,
        graph,
        python_node_list=[_python_item(graph, temp_id=TEMP_A), _python_item(graph, temp_id=TEMP_B)],
        edge_list=[edge, dict(edge)],
    )

    _assert_duplicates_rejected(response, graph, edges_before=0, attrs={"edge_list.0", "edge_list.1"})
    assert not PythonNode.objects.filter(graph=graph).exists()


@pytest.mark.django_db
def test_same_edge_by_id_and_by_the_temp_id_of_that_node_is_rejected(
    auth_client, graph, python_node, node_b
):
    # The node item carries both its id and a temp_id, so both name the same node.
    response = _save(
        auth_client,
        graph,
        python_node_list=[_python_item(graph, id=python_node.id, temp_id=TEMP_A)],
        edge_list=[_edge(graph, python_node.id, node_b.id), _edge(graph, TEMP_A, node_b.id)],
    )

    _assert_duplicates_rejected(response, graph, edges_before=0, attrs={"edge_list.0", "edge_list.1"})


@pytest.mark.django_db
def test_new_edge_equal_to_a_stored_edge_is_rejected(auth_client, graph, node_a, node_b):
    Edge.objects.create(graph=graph, start_node_id=node_a.id, end_node_id=node_b.id)

    response = _save(auth_client, graph, edge_list=[_edge(graph, node_a.id, node_b.id)])

    _assert_duplicates_rejected(response, graph, edges_before=1, attrs={"edge_list.0"})


@pytest.mark.django_db
def test_two_stored_edges_swapping_ends_is_a_400_not_a_500(auth_client, graph, node_a, node_b):
    forward = Edge.objects.create(graph=graph, start_node_id=node_a.id, end_node_id=node_b.id)
    backward = Edge.objects.create(graph=graph, start_node_id=node_b.id, end_node_id=node_a.id)

    response = _save(
        auth_client,
        graph,
        edge_list=[
            _edge(graph, node_b.id, node_a.id, id=forward.id),
            _edge(graph, node_a.id, node_b.id, id=backward.id),
        ],
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert any(attr.startswith("edge_list") for attr in details_by_attr(response.json()) if attr)
    forward.refresh_from_db()
    assert (forward.start_node_id, forward.end_node_id) == (node_a.id, node_b.id)


@pytest.mark.django_db
def test_delete_and_recreate_the_same_pair_in_one_save(auth_client, graph, node_a, node_b):
    stored = Edge.objects.create(graph=graph, start_node_id=node_a.id, end_node_id=node_b.id)

    response = _save(
        auth_client,
        graph,
        deleted={"edge_ids": [stored.id]},
        edge_list=[_edge(graph, node_a.id, node_b.id)],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    [only] = Edge.objects.filter(graph=graph)
    assert (only.start_node_id, only.end_node_id) == (node_a.id, node_b.id)
    assert only.id != stored.id


@pytest.mark.django_db
def test_updating_a_stored_edge_with_its_own_pair_succeeds(auth_client, graph, node_a, node_b):
    stored = Edge.objects.create(graph=graph, start_node_id=node_a.id, end_node_id=node_b.id)

    response = _save(
        auth_client,
        graph,
        edge_list=[_edge(graph, node_a.id, node_b.id, id=stored.id, metadata={"k": 1})],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    stored.refresh_from_db()
    assert stored.metadata == {"k": 1}


@pytest.mark.django_db
def test_create_a_pair_while_a_stored_edge_moves_away_from_it(
    auth_client, graph, node_a, node_b, node_c
):
    stored = Edge.objects.create(graph=graph, start_node_id=node_a.id, end_node_id=node_b.id)

    response = _save(
        auth_client,
        graph,
        edge_list=[
            _edge(graph, node_a.id, node_c.id, id=stored.id),
            _edge(graph, node_a.id, node_b.id),
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    pairs = set(Edge.objects.filter(graph=graph).values_list("start_node_id", "end_node_id"))
    assert pairs == {(node_a.id, node_c.id), (node_a.id, node_b.id)}
