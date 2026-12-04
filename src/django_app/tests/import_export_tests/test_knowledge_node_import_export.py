"""A knowledge node's continue_on_search_error travels with an exported flow; a file
written before the setting existed imports with it switched off."""

import json

import pytest

from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.import_service import ImportService
from tables.models import Graph, KnowledgeNode
from tests.helpers import UNRESTRICTED_EXPORT_POLICY


def _keep_the_setting(export_data):
    pass


def _drop_the_setting(export_data):
    for node in export_data[EntityType.GRAPH][0]["nodes"]:
        del node["continue_on_search_error"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("edit_file", "imported"),
    [(_keep_the_setting, True), (_drop_the_setting, False)],
    ids=["carried", "file-from-before-the-setting"],
)
def test_continue_on_search_error_is_imported_from_the_file(default_org, edit_file, imported):
    graph = Graph.objects.create(
        name="knowledge flow", metadata={"nodes": [], "edges": []}, org=default_org
    )
    KnowledgeNode.objects.create(graph=graph, node_name="kb", continue_on_search_error=True)
    export_data = json.loads(
        json.dumps(
            ExportService(entity_registry)
            .export_entities(EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY)
            .data
        )
    )
    edit_file(export_data)

    id_mapper, _ = ImportService(entity_registry).import_data(
        export_data, main_entity=EntityType.GRAPH, org_id=default_org.id
    )

    imported_graph = Graph.objects.get(pk=id_mapper.get(EntityType.GRAPH, graph.id))
    assert KnowledgeNode.objects.get(graph=imported_graph).continue_on_search_error is imported
