"""Layer 2 tests: GraphVersioningManager."""

import pytest

from tables.import_export.strategies.graph import GRAPH_CHILD_RELATIONS, GraphStrategy
from tables.import_export.enums import EntityType
from tables.models import (
    AgentNode,
    ClassificationDecisionTableNode,
    Edge,
    Graph,
    GraphOrganization,
    ScheduleTriggerNode,
    StartNode,
    TaskNode,
)
from tests.fixtures import *  # noqa: F401,F403


# ---------------------------------------------------------------------------
# Group A: filter_snapshot — pure dict logic, no DB
# ---------------------------------------------------------------------------


# A node of a type that no longer exists is always skipped on restore; every
# reference to it must go with it.
SKIPPED_NODE = {"id": 777, "node_type": "crew", "node_name": "removed crew node"}


@pytest.mark.parametrize(
    ("edge", "kept"),
    [
        ({"start_node_id": 100, "end_node_id": 777}, False),
        ({"start_node_id": 777, "end_node_id": 100}, False),
        ({"start_node_id": 100, "end_node_id": 200}, True),
    ],
    ids=["edge-to-skipped", "edge-from-skipped", "edge-between-kept"],
)
def test_edges_touching_a_skipped_node_are_dropped(manager, start_node_dict, edge, kept):
    snapshot = {"nodes": [start_node_dict, SKIPPED_NODE], "edge_list": [edge]}

    filtered, warnings = manager.filter_snapshot(snapshot, {}, {})

    assert [node["id"] for node in filtered["nodes"]] == [100]
    assert filtered["edge_list"] == ([edge] if kept else [])
    assert ("edge_dropped" in [w["type"] for w in warnings]) is not kept


@pytest.mark.parametrize(
    ("node_kwargs", "field", "cleared"),
    [
        ({"default_next": 777}, "default_next_node_id", True),
        ({"next_error": 777}, "next_error_node_id", True),
        ({"default_next": 100}, "default_next_node_id", False),
    ],
    ids=["default-next", "next-error", "live-reference-kept"],
)
def test_decision_table_routes_to_a_skipped_node_are_cleared(
    manager, start_node_dict, make_decision_table_node, node_kwargs, field, cleared
):
    snapshot = {"nodes": [start_node_dict, make_decision_table_node(**node_kwargs), SKIPPED_NODE], "edge_list": []}

    filtered, warnings = manager.filter_snapshot(snapshot, {}, {})

    decision = next(node for node in filtered["nodes"] if node["id"] == 200)
    assert (decision[field] is None) is cleared
    assert ("decision_table_ref_cleared" in [w["type"] for w in warnings]) is cleared


def test_a_condition_group_routing_to_a_skipped_node_is_cleared(manager, make_decision_table_node):
    decision = make_decision_table_node(condition_groups=[{"group_name": "g1", "next_node_id": 777}])

    filtered, warnings = manager.filter_snapshot({"nodes": [decision, SKIPPED_NODE], "edge_list": []}, {}, {})

    assert filtered["nodes"][0]["condition_groups"][0]["next_node_id"] is None
    assert any("condition_groups[g1]" in w.get("field", "") for w in warnings)


@pytest.mark.django_db
def test_restoring_a_snapshot_restores_the_name_but_never_identity_or_creation_time(manager, graph):
    original_id, original_created_at = graph.id, graph.created_at
    snapshot = {**manager.create_snapshot(graph), "id": 9999, "created_at": "2000-01-01T00:00:00Z", "name": "restored name"}

    manager.apply_snapshot_to_graph(graph, snapshot, {})
    graph.refresh_from_db()

    assert (graph.id, graph.created_at, graph.name) == (original_id, original_created_at, "restored name")


# ---------------------------------------------------------------------------
# Group C: validate_dependencies — DB tests
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_validate_dependencies_splits_available_from_missing_ignoring_nulls(
    manager, agent_definition, llm_config, default_org
):
    agent_definition_key = EntityType.AGENT_DEFINITION.value
    llm_config_key = EntityType.LLM_CONFIG.value

    result = manager.validate_dependencies(
        {
            agent_definition_key: [agent_definition.id, 99999, None],
            llm_config_key: [llm_config.id],
        },
        default_org.id,
    )

    assert result == {
        "available": {agent_definition_key: [agent_definition.id], llm_config_key: [llm_config.id]},
        "missing": {agent_definition_key: [99999], llm_config_key: []},
    }


@pytest.mark.django_db
def test_validate_dependencies_lists_a_live_webhook_trigger_as_available(manager, default_org):
    """A trigger needs no settings to be served, so any live one is available; only a
    binned one is missing."""
    from tables.models import WebhookTrigger

    live = WebhookTrigger.objects.create(path="live-hook", org=default_org)
    offline = WebhookTrigger.objects.create(path="offline-hook", org=default_org, is_enabled=False)
    binned = WebhookTrigger.objects.create(path="binned-hook", org=default_org)
    binned.delete()

    result = manager.validate_dependencies(
        {EntityType.WEBHOOK_TRIGGER.value: [live.id, offline.id, binned.id]}, default_org.id
    )

    assert result == {
        "available": {EntityType.WEBHOOK_TRIGGER.value: [live.id, offline.id]},
        "missing": {EntityType.WEBHOOK_TRIGGER.value: [binned.id]},
    }


@pytest.mark.django_db
def test_wipe_graph_children_deletes_orphan_python_codes(
    manager, graph, django_capture_on_commit_callbacks
):
    from tables.models import PythonCode, PythonNode

    code = PythonCode.objects.create(
        code="def main(): return 1",
        entrypoint="main",
        global_kwargs={},
    )
    PythonNode.objects.create(graph=graph, python_code=code)

    with django_capture_on_commit_callbacks(execute=True):
        GraphStrategy().wipe_graph_children(graph)

    assert not PythonCode.objects.filter(id=code.id).exists()


@pytest.mark.django_db
def test_wipe_graph_children_keeps_shared_python_codes(
    manager, graph, python_code, python_code_tool, django_capture_on_commit_callbacks
):
    from tables.models import PythonNode

    # python_code_tool already references python_code (shared)
    node = PythonNode.objects.create(graph=graph, python_code=python_code)

    with django_capture_on_commit_callbacks(execute=True):
        GraphStrategy().wipe_graph_children(graph)

    # PythonNode must be gone
    assert not PythonNode.objects.filter(id=node.id).exists()
    # PythonCode must survive because python_code_tool still references it
    from tables.models import PythonCode

    assert PythonCode.objects.filter(id=python_code.id).exists()


@pytest.mark.django_db
def test_wipe_graph_children_deletes_orphan_python_codes_from_cdt_node(
    manager, graph, django_capture_on_commit_callbacks
):
    """CDT pre/post python_code columns are the gap the manual cleanup block
    in wipe_graph_children missed (it only collected PythonNode /
    WebhookTriggerNode ids). The generic post_delete signal
    on ClassificationDecisionTableNode must cover both columns instead."""
    from tables.models import ClassificationDecisionTableNode, PythonCode

    pre_code = PythonCode.objects.create(code="def main(): return 1")
    post_code = PythonCode.objects.create(code="def main(): return 2")
    ClassificationDecisionTableNode.objects.create(
        graph=graph,
        node_name="cdt_wipe_test",
        pre_python_code=pre_code,
        post_python_code=post_code,
    )

    with django_capture_on_commit_callbacks(execute=True):
        GraphStrategy().wipe_graph_children(graph)

    assert not PythonCode.objects.filter(id=pre_code.id).exists()
    assert not PythonCode.objects.filter(id=post_code.id).exists()


@pytest.mark.django_db
def test_create_graph_from_snapshot_deduplicates_name_when_taken(
    manager, graph, default_org
):
    expected_base_name = f"{graph.name} from My Version"
    Graph.objects.create(name=expected_base_name, org=default_org)
    snapshot = manager.create_snapshot(graph)

    new_graph, _ = manager.create_graph_from_snapshot(
        snapshot,
        available_deps={},
        graph_name=graph.name,
        version_name="My Version",
        org_id=default_org.id,
    )

    assert new_graph.name == f"{expected_base_name} #2"


@pytest.mark.django_db
def test_create_graph_from_snapshot_links_to_default_organization(
    manager, graph, default_org
):
    snapshot = manager.create_snapshot(graph)

    new_graph, _ = manager.create_graph_from_snapshot(
        snapshot,
        available_deps={},
        graph_name=graph.name,
        version_name="v1",
        org_id=default_org.id,
    )

    assert GraphOrganization.objects.filter(graph=new_graph).exists()
    assert new_graph.org == default_org


@pytest.mark.django_db
def test_create_graph_from_snapshot_recreates_edge_with_remapped_node_ids(
    manager, graph, agent_definition, default_org
):
    start_node = StartNode.objects.create(graph=graph, variables={})
    agent_node = AgentNode.objects.create(
        graph=graph, node_name="an", agent_definition=agent_definition
    )
    Edge.objects.create(
        graph=graph,
        start_node_id=start_node.id,
        end_node_id=agent_node.id,
    )
    snapshot = manager.create_snapshot(graph)
    available_deps = {EntityType.AGENT_DEFINITION.value: [agent_definition.id]}

    new_graph, _ = manager.create_graph_from_snapshot(
        snapshot,
        available_deps=available_deps,
        graph_name=graph.name,
        version_name="v1",
        org_id=default_org.id,
    )

    new_edge = new_graph.edge_list.get()
    assert new_edge.start_node_id == new_graph.start_node_list.get().id
    assert new_edge.end_node_id == new_graph.agent_node_list.get().id


# ---------------------------------------------------------------------------
# Group H: regression — nodes missing from GRAPH_CHILD_RELATIONS
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("model", "relation_name", "extra_fields"),
    [
        (ClassificationDecisionTableNode, "classification_decision_table_node_list", {}),
        (ScheduleTriggerNode, "schedule_trigger_node_list", {"is_active": False}),
        (AgentNode, "agent_node_list", {}),
        (TaskNode, "task_node_list", {}),
    ],
    ids=lambda value: value.__name__ if isinstance(value, type) else None,
)
def test_restore_replaces_a_node_instead_of_duplicating_it(
    manager, graph, model, relation_name, extra_fields
):
    """wipe_graph_children() once skipped some node lists, so each restore appended
    a copy next to the existing row."""
    model.objects.create(graph=graph, node_name="restored node", **extra_fields)
    snapshot = manager.create_snapshot(graph)

    manager.apply_snapshot_to_graph(graph, snapshot, available_deps={})

    [restored] = getattr(graph, relation_name).all()
    assert restored.node_name == "restored node"


@pytest.mark.django_db
def test_restore_does_not_reject_blank_pre_python_code(manager, graph):
    """
    Restore must not raise a validation error for a blank pre/post-processing code block.

    Before the fix, PythonCodeImportSerializer required "code" to be non-blank,
    so a ClassificationDecisionTableNode whose pre_python_code.code was ""
    (a normal, saveable state in the editor) failed to restore.
    """
    from tables.models import ClassificationDecisionTableNode, PythonCode

    pre_python_code = PythonCode.objects.create(code="")
    ClassificationDecisionTableNode.objects.create(
        graph=graph,
        node_name="classifier_node",
        pre_python_code=pre_python_code,
    )
    snapshot = manager.create_snapshot(graph)

    manager.apply_snapshot_to_graph(graph, snapshot, available_deps={})

    restored = graph.classification_decision_table_node_list.first()
    assert restored.pre_python_code.code == ""


@pytest.mark.django_db
def test_restore_recreates_key_value_node_with_its_table(manager, graph):
    from tables.models import KeyValueNode, KeyValueTable

    table = KeyValueTable.objects.create(org=graph.org, name="Customers")
    node = KeyValueNode.objects.create(
        graph=graph,
        node_name="key_value_node",
        key_value_table=table,
        mode="write",
        entries=[{"key": "k", "value": "variables.v"}],
    )
    snapshot = manager.create_snapshot(graph)
    # Edit after the snapshot, so only a real wipe-and-rebuild restores the old state.
    node.mode = "delete"
    node.key_value_table = None
    node.save()

    manager.apply_snapshot_to_graph(graph, snapshot, available_deps={})

    restored = graph.key_value_node_list.get()
    assert restored.key_value_table_id == table.id
    assert restored.mode == "write"
    assert restored.entries == [{"key": "k", "value": "variables.v"}]


@pytest.mark.django_db
def test_graph_relation_names_covers_all_node_edge_note_relations(graph):
    """
    Guard against regression: every reverse relation on Graph that
    represents a node, edge, or note list must be wiped on restore.

    Derives the expected relation names directly from Graph's reverse
    relations instead of hardcoding them, so a newly added node type
    that is forgotten in GRAPH_CHILD_RELATIONS fails this test.
    """
    # crew_node_list is deliberately excluded from GRAPH_CHILD_RELATIONS: the
    # CrewNode model is kept only so pre-CrewAI-removal rows still load, and it
    # is neither snapshotted nor recreated on restore.
    DEPRECATED_RELATION_NAMES = {"crew_node_list"}

    reverse_accessor_names = {
        field.get_accessor_name()
        for field in Graph._meta.get_fields()
        if field.is_relation and field.auto_created and not field.concrete
    }

    expected_relation_names = {
        name
        for name in reverse_accessor_names
        if name.endswith(("_node_list", "_edge_list", "_note_list"))
        or name == "end_node"
    }

    missing_from_wipe_list = (
        expected_relation_names - set(GRAPH_CHILD_RELATIONS) - DEPRECATED_RELATION_NAMES
    )

    assert missing_from_wipe_list == set()


# ---------------------------------------------------------------------------
# Group I: regression — AgentNode/TaskNode dependencies dropped on restore
#
# validate_dependencies()/_build_identity_id_mapper() used to know only about
# LLM_CONFIG, WEBHOOK_TRIGGER and GRAPH (_DEPENDENCY_ENTITY_TYPES /
# _DEPENDENCY_MODELS). AgentNode/TaskNode also depend on AGENT_DEFINITION,
# SURFACE, PYTHON_CODE_TOOL and MCP_TOOL, so those lookups silently return
# None during restore and the relations are lost.
# ---------------------------------------------------------------------------


@pytest.fixture
def surface(default_org):
    from agents.models import Surface

    return Surface.objects.create(org=default_org, name="restore-test-surface")


@pytest.fixture
def python_code_tool(python_code, default_org):
    """A custom tool of the flow's organization: restore links only tools the flow's org
    can see, so the shared org-less fixture would read as missing."""
    from tables.models import PythonCodeTool

    return PythonCodeTool.objects.create(
        org=default_org,
        name="MyTool",
        description="Test PythonCodeTool",
        variables=[],
        python_code=python_code,
        built_in=False,
    )


@pytest.fixture
def mcp_tool(default_org):
    from tools.models import McpTool

    return McpTool.objects.create(
        org=default_org,
        name="restore-test-mcp-tool",
        transport="https://example.com/mcp",
        tool_name="do_thing",
    )


# ---------------------------------------------------------------------------
# Group J: restore warnings for deleted AgentNode/TaskNode dependencies
#
# Deleting AgentDefinition/Surface/PythonCodeTool/MCPTool referenced by an
# AgentNode or TaskNode must not silently drop them on restore — a warning
# carrying node_id/node_name must be surfaced for each dropped reference.
#
# The dependency must be deleted *after* the snapshot/deps manifest are
# captured — this mirrors the real restore scenario (an older GraphVersion
# was saved while the dependency existed, and it was deleted afterwards).
# Snapshotting after deletion is meaningless here: Django's SET_NULL/CASCADE
# already scrubs the stale FK/M2M/link rows from the live graph the moment
# the dependency is deleted, so a fresh snapshot would never contain the
# missing reference in the first place.
# ---------------------------------------------------------------------------


def _restore_from_saved_snapshot(manager, graph, snapshot, deps):
    """Restore `graph` from a snapshot captured earlier, validating `deps`
    (also captured earlier) against the current DB state."""
    deps_validation = manager.validate_dependencies(deps, graph.org_id)
    filtered_snapshot, warnings = manager.filter_snapshot(
        snapshot, deps_validation["missing"], deps_validation["available"]
    )
    manager.apply_snapshot_to_graph(
        graph, filtered_snapshot, deps_validation["available"]
    )
    return warnings


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("model", "relation_name"),
    [(AgentNode, "agent_node_list"), (TaskNode, "task_node_list")],
    ids=["agent-node", "task-node"],
)
def test_restore_nulls_a_deleted_agent_definition_and_warns_with_the_restored_node(
    service, graph, agent_definition, model, relation_name
):
    model.objects.create(graph=graph, node_name="node", agent_definition=agent_definition)
    version = service.save_version(graph, name="v1")
    agent_definition.delete()
    graph.refresh_from_db()

    result = service.restore_version(version, expected_save_version=graph.save_version)

    [restored] = getattr(graph, relation_name).all()
    assert restored.agent_definition_id is None
    assert [
        (warning["node_id"], warning["node_name"])
        for warning in result["warnings"]
        if warning["type"] == "fk_nulled"
    ] == [(restored.id, "node")]


@pytest.mark.django_db
def test_restore_warns_and_drops_agent_node_surface_when_deleted(
    manager, graph, surface, default_org
):
    from agents.models import Surface
    from tables.models import AgentNode

    surviving_surface = Surface.objects.create(
        org=default_org, name="surviving-surface"
    )
    agent_node = AgentNode.objects.create(graph=graph, node_name="agent_node")
    agent_node.surface_list.set([surface, surviving_surface])
    snapshot = manager.create_snapshot(graph)
    deps = manager.collect_dependencies(graph)
    deleted_surface_id = surface.id
    surface.delete()

    warnings = _restore_from_saved_snapshot(manager, graph, snapshot, deps)

    restored = graph.agent_node_list.first()
    assert list(restored.surface_list.values_list("id", flat=True)) == [
        surviving_surface.id
    ]

    surface_dropped_warnings = [w for w in warnings if w["type"] == "surface_dropped"]
    assert len(surface_dropped_warnings) == 1
    assert surface_dropped_warnings[0]["node_name"] == "agent_node"
    assert surface_dropped_warnings[0]["node_id"] == agent_node.id
    assert surface_dropped_warnings[0]["missing_id"] == deleted_surface_id


@pytest.mark.django_db
def test_restore_warns_and_drops_agent_node_inline_python_tool_when_deleted(
    manager, graph, python_code, python_code_tool
):
    from agents.models import AgentInlineSurface, AgentInlineSurfacePythonTool
    from tables.models import AgentNode
    from tools.models import PythonCodeTool

    surviving_tool = PythonCodeTool.objects.create(
        org=graph.org,
        name="SurvivingTool",
        description="Surviving PythonCodeTool",
        variables=[],
        python_code=python_code,
        built_in=False,
    )
    agent_node = AgentNode.objects.create(graph=graph, node_name="agent_node")
    inline_surface = AgentInlineSurface.objects.create(agent_node=agent_node)
    AgentInlineSurfacePythonTool.objects.create(
        agent_inline_surface=inline_surface,
        python_tool=python_code_tool,
        mode="allow",
    )
    AgentInlineSurfacePythonTool.objects.create(
        agent_inline_surface=inline_surface,
        python_tool=surviving_tool,
        mode="allow",
    )
    snapshot = manager.create_snapshot(graph)
    deps = manager.collect_dependencies(graph)
    deleted_tool_id = python_code_tool.id
    python_code_tool.delete()

    warnings = _restore_from_saved_snapshot(manager, graph, snapshot, deps)

    restored = graph.agent_node_list.first()
    restored_tool_ids = list(
        restored.inline_surface.python_tools.values_list("python_tool_id", flat=True)
    )
    assert restored_tool_ids == [surviving_tool.id]

    tool_dropped_warnings = [w for w in warnings if w["type"] == "inline_tool_dropped"]
    assert len(tool_dropped_warnings) == 1
    assert tool_dropped_warnings[0]["node_name"] == "agent_node"
    assert tool_dropped_warnings[0]["node_id"] == agent_node.id
    assert tool_dropped_warnings[0]["missing_id"] == deleted_tool_id


@pytest.mark.django_db
def test_restore_warns_and_drops_task_node_inline_mcp_tool_when_deleted(
    manager, graph, mcp_tool
):
    from agents.models import InlineSurface, InlineSurfaceMcpTool
    from tables.models import TaskNode

    task_node = TaskNode.objects.create(graph=graph, node_name="task_node")
    inline_surface = InlineSurface.objects.create(task_node=task_node)
    InlineSurfaceMcpTool.objects.create(
        inline_surface=inline_surface,
        mcp_tool=mcp_tool,
        mode="allow",
    )
    snapshot = manager.create_snapshot(graph)
    deps = manager.collect_dependencies(graph)
    deleted_mcp_tool_id = mcp_tool.id
    mcp_tool.delete()

    warnings = _restore_from_saved_snapshot(manager, graph, snapshot, deps)

    restored = graph.task_node_list.first()
    restored_tool_ids = list(
        restored.inline_surface.mcp_tools.values_list("mcp_tool_id", flat=True)
    )
    assert restored_tool_ids == []

    tool_dropped_warnings = [w for w in warnings if w["type"] == "inline_tool_dropped"]
    assert len(tool_dropped_warnings) == 1
    assert tool_dropped_warnings[0]["node_name"] == "task_node"
    assert tool_dropped_warnings[0]["node_id"] == task_node.id
    assert tool_dropped_warnings[0]["missing_id"] == deleted_mcp_tool_id


@pytest.mark.django_db
def test_restore_keeps_every_agent_and_task_node_dependency_without_warnings(
    manager, graph, agent_definition, surface, python_code_tool, mcp_tool
):
    """Restore once looked up only LLM configs, webhook triggers and subflows, so agent
    definitions, surfaces and inline tools of agent and task nodes were lost."""
    from agents.models import (
        AgentInlineSurface,
        AgentInlineSurfaceMcpTool,
        AgentInlineSurfacePythonTool,
        InlineSurface,
        InlineSurfacePythonTool,
    )

    agent_node = AgentNode.objects.create(
        graph=graph, node_name="agent_node", agent_definition=agent_definition
    )
    agent_node.surface_list.set([surface])
    agent_inline_surface = AgentInlineSurface.objects.create(agent_node=agent_node)
    AgentInlineSurfacePythonTool.objects.create(
        agent_inline_surface=agent_inline_surface, python_tool=python_code_tool, mode="allow"
    )
    AgentInlineSurfaceMcpTool.objects.create(
        agent_inline_surface=agent_inline_surface, mcp_tool=mcp_tool, mode="allow"
    )
    task_node = TaskNode.objects.create(
        graph=graph, node_name="task_node", agent_definition=agent_definition
    )
    task_node.surface_list.set([surface])
    task_inline_surface = InlineSurface.objects.create(task_node=task_node)
    InlineSurfacePythonTool.objects.create(
        inline_surface=task_inline_surface, python_tool=python_code_tool, mode="allow"
    )
    snapshot = manager.create_snapshot(graph)
    deps = manager.collect_dependencies(graph)

    warnings = _restore_from_saved_snapshot(manager, graph, snapshot, deps)

    assert warnings == []
    restored_agent = graph.agent_node_list.get()
    assert restored_agent.id != agent_node.id
    assert restored_agent.agent_definition_id == agent_definition.id
    assert list(restored_agent.surface_list.values_list("id", flat=True)) == [surface.id]
    assert list(
        restored_agent.inline_surface.python_tools.values_list("python_tool_id", flat=True)
    ) == [python_code_tool.id]
    assert list(
        restored_agent.inline_surface.mcp_tools.values_list("mcp_tool_id", flat=True)
    ) == [mcp_tool.id]
    restored_task = graph.task_node_list.get()
    assert restored_task.agent_definition_id == agent_definition.id
    assert list(restored_task.surface_list.values_list("id", flat=True)) == [surface.id]
    assert list(
        restored_task.inline_surface.python_tools.values_list("python_tool_id", flat=True)
    ) == [python_code_tool.id]
