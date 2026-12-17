from __future__ import annotations

from decimal import Decimal

import pytest

from agents.exceptions import SurfaceValidationError
from agents.models.surface_models import (
    InlineSurfacePythonTool,
    InlineSurfaceStorageItem,
    Surface,
    SurfaceKnowledge,
    SurfaceNaiveSearchConfig,
    SurfacePythonTool,
    SurfaceStorageItem,
)
from agents.services.inline_surface_service import InlineSurfaceService
from agents.services.surface_content_service import (
    CATALOG_SURFACE_CONTENT,
    SurfaceContentService,
)
from rbac.models import Organization
from tables.models.graph_models import Graph, StorageFile, TaskNode
from tables.models.knowledge_models.collection_models import BaseRagType, SourceCollection
from tables.models.python_models import PythonCode
from tools.models import PythonCodeTool


@pytest.fixture
def org(db):
    return Organization.objects.create(name="surface-sync-org")


@pytest.fixture
def surface(org):
    return Surface.objects.create(org=org, name="surface-sync")


def _python_tool(org, name):
    return PythonCodeTool.objects.create(
        org=org,
        name=name,
        description="test",
        python_code=PythonCode.objects.create(code="def main(): pass"),
    )


@pytest.fixture
def first_tool(org):
    return _python_tool(org, "surface-sync-first-tool")


@pytest.fixture
def second_tool(org):
    return _python_tool(org, "surface-sync-second-tool")


@pytest.fixture
def storage_file(org):
    return StorageFile.objects.create(org=org, name="sync.txt", path="sync/sync.txt")


@pytest.fixture
def collection(org):
    collection = SourceCollection.objects.create(collection_name="surface-sync-coll", org=org)
    BaseRagType.objects.create(rag_type=BaseRagType.RagType.NAIVE, source_collection=collection)
    return collection


def _connect(surface, items):
    SurfaceContentService.sync_python_tools(surface, items, CATALOG_SURFACE_CONTENT)
    return list(SurfacePythonTool.objects.filter(surface=surface).order_by("pk"))


@pytest.mark.django_db
class TestSyncPythonToolConnections:
    def test_same_tool_can_be_connected_twice(self, surface, first_tool):
        rows = _connect(
            surface,
            [
                {"python_tool": first_tool, "mode": "allow", "name": "production_db"},
                {"python_tool": first_tool, "mode": "allow", "name": "staging_db"},
            ],
        )

        assert [(row.python_tool_id, row.name) for row in rows] == [
            (first_tool.pk, "production_db"),
            (first_tool.pk, "staging_db"),
        ]

    def test_item_without_id_is_a_new_connection_even_for_a_connected_tool(
        self, surface, first_tool
    ):
        (row,) = _connect(surface, [{"python_tool": first_tool, "mode": "allow"}])

        rows = _connect(
            surface,
            [
                {"id": row.pk, "python_tool": first_tool, "mode": "allow"},
                {"python_tool": first_tool, "mode": "allow", "name": "second"},
            ],
        )

        assert [saved.pk for saved in rows][0] == row.pk
        assert len(rows) == 2

    def test_connection_missing_from_items_is_deleted(self, surface, first_tool, second_tool):
        kept, _removed = _connect(
            surface,
            [
                {"python_tool": first_tool, "mode": "allow"},
                {"python_tool": second_tool, "mode": "allow"},
            ],
        )

        rows = _connect(surface, [{"id": kept.pk, "python_tool": first_tool, "mode": "allow"}])

        assert [(row.pk, row.python_tool_id) for row in rows] == [(kept.pk, first_tool.pk)]

    def test_repeated_id_is_rejected(self, surface, first_tool):
        (row,) = _connect(surface, [{"python_tool": first_tool, "mode": "allow"}])
        item = {"id": row.pk, "python_tool": first_tool, "mode": "allow"}

        with pytest.raises(SurfaceValidationError):
            _connect(surface, [item, item])


@pytest.mark.django_db
class TestSyncStorageItems:
    def test_permission_missing_from_the_item_resets_to_unset(self, surface, storage_file):
        SurfaceContentService.sync_storage_items(
            surface,
            [{"storage_file": storage_file, "can_view": "allow", "can_edit": "deny"}],
            CATALOG_SURFACE_CONTENT,
        )
        row_id = SurfaceStorageItem.objects.get(surface=surface).pk

        SurfaceContentService.sync_storage_items(
            surface, [{"storage_file": storage_file, "can_view": "allow"}], CATALOG_SURFACE_CONTENT
        )

        row = SurfaceStorageItem.objects.get(surface=surface)
        assert (row.pk, row.can_view, row.can_edit) == (row_id, "allow", "unset")


@pytest.mark.django_db
class TestSyncKnowledge:
    def test_config_field_missing_from_the_data_gets_the_model_default(self, surface, collection):
        SurfaceContentService.sync_knowledge(
            surface,
            [
                {
                    "collection": collection,
                    "naive_search_config": {"similarity_threshold": Decimal("0.90")},
                }
            ],
            CATALOG_SURFACE_CONTENT,
        )

        SurfaceContentService.sync_knowledge(
            surface,
            [{"collection": collection, "naive_search_config": {"search_limit": 5}}],
            CATALOG_SURFACE_CONTENT,
        )

        config = SurfaceNaiveSearchConfig.objects.get(surface_knowledge__surface=surface)
        assert (config.search_limit, config.similarity_threshold) == (5, Decimal("0.20"))

    def test_config_missing_from_the_item_is_deleted(self, surface, collection):
        SurfaceContentService.sync_knowledge(
            surface,
            [{"collection": collection, "naive_search_config": {"search_limit": 5}}],
            CATALOG_SURFACE_CONTENT,
        )
        knowledge_id = SurfaceKnowledge.objects.get(surface=surface).pk

        SurfaceContentService.sync_knowledge(
            surface, [{"collection": collection}], CATALOG_SURFACE_CONTENT
        )

        assert SurfaceKnowledge.objects.get(surface=surface).pk == knowledge_id
        assert not SurfaceNaiveSearchConfig.objects.filter(
            surface_knowledge_id=knowledge_id
        ).exists()


@pytest.mark.django_db
def test_inline_surface_resave_keeps_connection_and_storage_row_ids(org, first_tool, storage_file):
    graph = Graph.objects.create(org=org, name="surface-sync-graph")
    task_node = TaskNode.objects.create(graph=graph, node_name="surface-sync-task-node")
    storage_items = [{"storage_file": storage_file, "can_view": "allow"}]
    inline = InlineSurfaceService.apply(
        task_node=task_node,
        data={
            "instructions": "",
            "python_tools": [{"python_tool": first_tool, "mode": "allow"}],
            "storage_items": storage_items,
        },
    )
    connection_id = InlineSurfacePythonTool.objects.get(inline_surface=inline).pk
    storage_row_id = InlineSurfaceStorageItem.objects.get(inline_surface=inline).pk

    InlineSurfaceService.apply(
        task_node=task_node,
        data={
            "instructions": "",
            "python_tools": [{"id": connection_id, "python_tool": first_tool, "mode": "allow"}],
            "storage_items": storage_items,
        },
    )

    assert InlineSurfacePythonTool.objects.get(inline_surface=inline).pk == connection_id
    assert InlineSurfaceStorageItem.objects.get(inline_surface=inline).pk == storage_row_id
