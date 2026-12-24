"""
Round-trip import/export tests for the AgentNode and TaskNode graph nodes.
"""

import pytest

from tests.fixtures import *  # noqa: F401,F403

from rbac.models import Organization
from tables.models import Graph, AgentNode, AgentNodeTask, TaskNode, StorageFile
from knowledge.models import SourceCollection
from agents.models import (
    AgentDefinition,
    Surface,
    AgentInlineSurface,
    AgentInlineSurfacePythonTool,
    AgentInlineSurfaceMcpTool,
    AgentInlineSurfaceStorageItem,
    AgentInlineSurfaceKnowledge,
    InlineSurface,
    InlineSurfacePythonTool,
    InlineSurfaceStorageItem,
    InlineSurfaceKnowledge,
    ToolMode,
)
from tables.constants.organization_constants import DEFAULT_ORGANIZATION_NAME
from tables.import_export.enums import EntityType
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.import_service import ImportService
from tables.import_export.registry import entity_registry
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tools.models import McpTool


@pytest.fixture
def export_service():
    return ExportService(entity_registry)


@pytest.fixture
def import_service():
    return ImportService(entity_registry)


@pytest.fixture
def default_org(db):
    return Organization.objects.get_or_create(name=DEFAULT_ORGANIZATION_NAME)[0]


@pytest.fixture
def mcp_tool(default_org):
    return McpTool.objects.create(
        org=default_org,
        name="mcp_tool_1",
        transport="https://example.com/mcp",
        tool_name="search",
    )


@pytest.fixture
def node_graph_seeded_db(rich_seeded_db, default_org, mcp_tool):
    """
    Builds a Graph holding one AgentNode (with an inline surface, a shared
    surface, and two ordered AgentNodeTasks where the second depends on the
    first) and one TaskNode (with its own inline surface).
    """
    agent_definition = AgentDefinition.objects.create(
        org=default_org,
        name="agent_def_1",
        description="description",
        instruction_list=[{"name": "Instruction_1.md", "content": "instructions"}],
        llm_config=rich_seeded_db["llm_config"],
    )

    shared_surface = Surface.objects.create(
        org=default_org,
        name="shared_surface_1",
    )

    graph = Graph.objects.create(
        org=default_org,
        name="node_graph_1",
        metadata={"nodes": [], "edges": []},
    )

    agent_node = AgentNode.objects.create(
        graph=graph,
        agent_definition=agent_definition,
    )
    agent_node.surface_list.set([shared_surface])

    agent_inline_surface = AgentInlineSurface.objects.create(
        agent_node=agent_node,
        instructions="x",
    )
    AgentInlineSurfacePythonTool.objects.create(
        agent_inline_surface=agent_inline_surface,
        python_tool=rich_seeded_db["python_code_tool"],
        mode=ToolMode.DENY,
    )
    AgentInlineSurfaceMcpTool.objects.create(
        agent_inline_surface=agent_inline_surface,
        mcp_tool=mcp_tool,
        mode=ToolMode.ALLOW,
    )

    agent_storage_file = StorageFile.objects.create(
        org=default_org,
        path="agent_inline_file.txt",
        name="agent_inline_file.txt",
    )
    AgentInlineSurfaceStorageItem.objects.create(
        agent_inline_surface=agent_inline_surface,
        storage_file=agent_storage_file,
    )
    agent_collection = SourceCollection.objects.create(
        org=default_org,
        collection_name="agent_inline_collection",
    )
    AgentInlineSurfaceKnowledge.objects.create(
        agent_inline_surface=agent_inline_surface,
        collection=agent_collection,
    )

    task1 = AgentNodeTask.objects.create(
        agent_node=agent_node,
        name="task1",
        order=1,
        instructions="do step 1",
    )
    task2 = AgentNodeTask.objects.create(
        agent_node=agent_node,
        name="task2",
        order=2,
        instructions="do step 2",
    )
    task2.context_tasks.set([task1])

    task_node = TaskNode.objects.create(
        graph=graph,
        agent_definition=agent_definition,
        instructions="t",
    )
    inline_surface = InlineSurface.objects.create(
        task_node=task_node,
        instructions="y",
    )
    InlineSurfacePythonTool.objects.create(
        inline_surface=inline_surface,
        python_tool=rich_seeded_db["python_code_tool"],
        mode=ToolMode.ALLOW,
    )

    task_storage_file = StorageFile.objects.create(
        org=default_org,
        path="task_inline_file.txt",
        name="task_inline_file.txt",
    )
    InlineSurfaceStorageItem.objects.create(
        inline_surface=inline_surface,
        storage_file=task_storage_file,
    )
    task_collection = SourceCollection.objects.create(
        org=default_org,
        collection_name="task_inline_collection",
    )
    InlineSurfaceKnowledge.objects.create(
        inline_surface=inline_surface,
        collection=task_collection,
    )

    return {
        "graph": graph,
        "agent_definition": agent_definition,
        "shared_surface": shared_surface,
        "agent_node": agent_node,
        "task_node": task_node,
    }


@pytest.mark.django_db
def test_agent_and_task_nodes_round_trip_into_the_same_org(
    node_graph_seeded_db, export_service, import_service, default_org
):
    """Importing recreates both nodes, reuses the org's AgentDefinition, remaps the
    surface_list, rebuilds inline surfaces with their tool modes and the AgentNodeTask
    children with their context_tasks; storage items stay behind while knowledge rows
    relink to the same org's collections."""
    graph = node_graph_seeded_db["graph"]
    agent_definition = node_graph_seeded_db["agent_definition"]
    agent_definition_count_before = AgentDefinition.objects.count()
    storage_counts_before = (
        AgentInlineSurfaceStorageItem.objects.count(),
        InlineSurfaceStorageItem.objects.count(),
    )
    knowledge_counts_before = (
        AgentInlineSurfaceKnowledge.objects.count(),
        InlineSurfaceKnowledge.objects.count(),
    )

    export_data = export_service.export_entities(
        EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    id_mapper, _ = import_service.import_data(export_data, EntityType.GRAPH, org_id=default_org.id)

    new_graph = Graph.objects.get(id=id_mapper.get_new_ids(EntityType.GRAPH)[0])
    new_agent_node = new_graph.agent_node_list.get()
    new_task_node = new_graph.task_node_list.get()

    assert new_agent_node.agent_definition_id == agent_definition.id
    assert AgentDefinition.objects.count() == agent_definition_count_before

    [new_surface] = new_agent_node.surface_list.all()
    assert new_surface.id in id_mapper.get_new_ids(EntityType.SURFACE)

    agent_inline_surface = new_agent_node.inline_surface
    assert agent_inline_surface.python_tools.get().mode == ToolMode.DENY
    assert agent_inline_surface.mcp_tools.get().mode == ToolMode.ALLOW
    assert new_task_node.inline_surface.python_tools.get().mode == ToolMode.ALLOW

    new_task1, new_task2 = new_agent_node.tasks.order_by("order")
    assert (new_task1.name, new_task1.order) == ("task1", 1)
    assert (new_task2.name, new_task2.order) == ("task2", 2)
    assert [task.name for task in new_task2.context_tasks.all()] == ["task1"]

    assert (
        AgentInlineSurfaceStorageItem.objects.count(),
        InlineSurfaceStorageItem.objects.count(),
    ) == storage_counts_before
    assert (
        AgentInlineSurfaceKnowledge.objects.count(),
        InlineSurfaceKnowledge.objects.count(),
    ) == (knowledge_counts_before[0] + 1, knowledge_counts_before[1] + 1)


@pytest.mark.django_db
def test_import_stamps_agent_definition_and_surface_with_the_active_org_when_default_is_renamed(
    node_graph_seeded_db, export_service, import_service, default_org
):
    """The strategies once looked the default org up by its name, so a renamed default
    org made every import of an agent or task node fail with a 500."""
    graph = node_graph_seeded_db["graph"]
    default_org.name = "Renamed Default Org"
    default_org.is_default = True
    default_org.save(update_fields=["name", "is_default"])
    active_org = Organization.objects.create(name="Active Org")

    export_data = export_service.export_entities(
        EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    id_mapper, _ = import_service.import_data(export_data, EntityType.GRAPH, org_id=active_org.id)

    new_graph = Graph.objects.get(id=id_mapper.get_new_ids(EntityType.GRAPH)[0])
    assert new_graph.agent_node_list.count() == 1
    assert new_graph.task_node_list.count() == 1
    new_agent_definition_ids = id_mapper.get_new_ids(EntityType.AGENT_DEFINITION)
    new_surface_ids = id_mapper.get_new_ids(EntityType.SURFACE)
    assert new_agent_definition_ids
    assert new_surface_ids
    assert set(
        AgentDefinition.objects.filter(id__in=new_agent_definition_ids).values_list(
            "org_id", flat=True
        )
    ) == {active_org.id}
    assert set(Surface.objects.filter(id__in=new_surface_ids).values_list("org_id", flat=True)) == {
        active_org.id
    }
