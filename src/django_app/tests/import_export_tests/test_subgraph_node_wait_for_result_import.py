"""`wait_for_result` of a subflow node survives export and import; old files without it import as True."""

import copy

import pytest

from tables.import_export.enums import EntityType
from tables.import_export.schemas import ImportSettings
from tables.models import Graph, SubGraphNode
from tests.helpers import UNRESTRICTED_EXPORT_POLICY


@pytest.fixture
def export_data(export_service, default_org):
    parent = Graph.objects.create(name="parent", org=default_org)
    child = Graph.objects.create(name="child", org=default_org)
    SubGraphNode.objects.create(
        graph=parent, subgraph=child, node_name="sub", wait_for_result=False
    )
    return export_service.export_entities(
        EntityType.GRAPH, [parent.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data


def _subgraph_node_dicts(export_data: dict) -> list[dict]:
    return [
        node
        for graph in export_data[EntityType.GRAPH]
        for node in graph["nodes"]
        if node["node_type"] == EntityType.SUBGRAPH_NODE
    ]


def _import_and_get_subgraph_node(import_service, export_data: dict) -> SubGraphNode:
    id_mapper, _ = import_service.import_data(
        export_data, EntityType.GRAPH, settings=ImportSettings()
    )
    [original_graph] = [
        graph for graph in export_data[EntityType.GRAPH] if graph["name"] == "parent"
    ]
    imported_parent = Graph.objects.get(pk=id_mapper.get(EntityType.GRAPH, original_graph["id"]))
    return SubGraphNode.objects.get(graph=imported_parent)


@pytest.mark.django_db
def test_import_keeps_wait_for_result_false(import_service, export_data):
    [exported_node] = _subgraph_node_dicts(export_data)
    assert exported_node["wait_for_result"] is False

    imported = _import_and_get_subgraph_node(import_service, export_data)

    assert imported.wait_for_result is False


@pytest.mark.django_db
def test_import_without_wait_for_result_defaults_true(import_service, export_data):
    old_file = copy.deepcopy(export_data)
    for node in _subgraph_node_dicts(old_file):
        del node["wait_for_result"]

    imported = _import_and_get_subgraph_node(import_service, old_file)

    assert imported.wait_for_result is True
