"""A flow version links only dependencies its flow's organization can see.

A version records its dependencies by id. Once a row is purged its id can be issued again
(the sequence restarts after a restart) and land in another organization; restoring the
version must then treat that id as missing, exactly as if the row were deleted, and never
link the other organization's row. Preview and "create a flow from a version" go through
the same check.
"""

import pytest

from agents.models import AgentDefinition, InlineSurface, InlineSurfaceMcpTool, Surface
from ai_models.models import DecisionConfig, LLMConfig
from proxies.sandbox.models import SandboxVenvBinding
from tables.graph_versioning.constants import _DEPENDENCY_MODELS
from tables.import_export.enums import EntityType
from tables.models import (
    AgentNode,
    Graph,
    TaskNode,
    WebhookTrigger,
)
from tools.models import McpTool, PythonCodeTool
from tests.fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import beta  # noqa: F401


def _llm_config(org, label, request, **fields):
    return LLMConfig.objects.create(
        org=org, custom_name=f"llm-{label}", model=request.getfixturevalue("gpt_4o_llm"),
        **fields,
    )


def _webhook_trigger(org, label, request, **fields):
    return WebhookTrigger.objects.create(org=org, path=f"hook-{label}", **fields)


def _graph(org, label, request, **fields):
    return Graph.objects.create(org=org, name=f"subflow-{label}", **fields)


def _agent_definition(org, label, request, **fields):
    return AgentDefinition.objects.create(org=org, name=f"agent-{label}", **fields)


def _surface(org, label, request, **fields):
    return Surface.objects.create(org=org, name=f"surface-{label}", **fields)


def _python_code_tool(org, label, request, **fields):
    return PythonCodeTool.objects.create(
        org=org,
        name=f"tool-{label}",
        description="custom tool",
        variables=[],
        python_code=request.getfixturevalue("python_code"),
        built_in=False,
        **fields,
    )


def _mcp_tool(org, label, request, **fields):
    return McpTool.objects.create(
        org=org, name=f"mcp-{label}", transport="https://example.com/mcp", tool_name="do_thing",
        **fields,
    )


def _venv(org, label, request, **fields):
    return SandboxVenvBinding.objects.create(org=org, resource_id=f"venv-{label}", **fields)


def _decision_config(org, label, request, **fields):
    return DecisionConfig.objects.create(
        org=org, custom_name=f"decision-{label}", provider="typesafe", model_name="jev-1.14.0",
        **fields,
    )


# One row factory per dependency type a version records. A type added to the versioning
# dependencies without a factory here fails the parametrized test below with a KeyError.
_ROW_FACTORIES = {
    EntityType.LLM_CONFIG.value: _llm_config,
    EntityType.WEBHOOK_TRIGGER.value: _webhook_trigger,
    EntityType.GRAPH.value: _graph,
    EntityType.AGENT_DEFINITION.value: _agent_definition,
    EntityType.SURFACE.value: _surface,
    EntityType.PYTHON_CODE_TOOL.value: _python_code_tool,
    EntityType.MCP_TOOL.value: _mcp_tool,
    EntityType.VENV.value: _venv,
    EntityType.DECISION_CONFIG.value: _decision_config,
}


@pytest.mark.django_db
@pytest.mark.parametrize("entity_type", sorted(_DEPENDENCY_MODELS))
def test_a_dependency_of_another_org_reads_as_missing(
    manager, default_org, beta, entity_type, request
):
    make_row = _ROW_FACTORIES[entity_type]
    own_row = make_row(default_org, "own", request)
    foreign_row = make_row(beta, "foreign", request)

    result = manager.validate_dependencies(
        {entity_type: [own_row.id, foreign_row.id]}, default_org.id
    )

    assert result == {
        "available": {entity_type: [own_row.id]},
        "missing": {entity_type: [foreign_row.id]},
    }


@pytest.mark.django_db
def test_a_built_in_python_tool_stays_available_to_every_org(manager, beta, python_code):
    built_in_tool = PythonCodeTool.objects.create(
        org=None,
        name="built-in-tool",
        description="built-in tool",
        variables=[],
        python_code=python_code,
        built_in=True,
    )

    result = manager.validate_dependencies(
        {EntityType.PYTHON_CODE_TOOL.value: [built_in_tool.id]}, beta.id
    )

    assert result == {
        "available": {EntityType.PYTHON_CODE_TOOL.value: [built_in_tool.id]},
        "missing": {EntityType.PYTHON_CODE_TOOL.value: []},
    }


def _purge(row):
    row.delete()
    row.purge()


def _reissue_in_other_org(make_row, row, beta, request):
    """Purge ``row`` and create another organization's row under the same id, as the
    database does once a purged id is issued again."""
    reused_id = row.id
    _purge(row)
    make_row(beta, "reissued", request, id=reused_id)
    return reused_id


def _warnings_of_type(warnings, warning_type):
    return [warning for warning in warnings if warning["type"] == warning_type]


@pytest.mark.django_db
def test_restore_does_not_link_another_orgs_agent_reissued_under_a_purged_id(
    service, graph, default_org, beta, request
):
    agent = _agent_definition(default_org, "own", request)
    AgentNode.objects.create(graph=graph, node_name="node", agent_definition=agent)
    version = service.save_version(graph, name="v1")
    reused_id = _reissue_in_other_org(_agent_definition, agent, beta, request)
    graph.refresh_from_db()

    result = service.restore_version(version, expected_save_version=graph.save_version)

    [restored] = graph.agent_node_list.all()
    assert restored.agent_definition_id is None
    assert [
        (warning["node_id"], warning["node_name"])
        for warning in _warnings_of_type(result["warnings"], "fk_nulled")
    ] == [(restored.id, "node")]
    assert AgentDefinition.objects.get(pk=reused_id).org_id == beta.id


@pytest.mark.django_db
def test_restore_drops_another_orgs_surface_reissued_under_a_purged_id(
    service, graph, default_org, beta, request
):
    surface = _surface(default_org, "own", request)
    task_node = TaskNode.objects.create(graph=graph, node_name="task")
    task_node.surface_list.set([surface])
    version = service.save_version(graph, name="v1")
    reused_id = _reissue_in_other_org(_surface, surface, beta, request)
    graph.refresh_from_db()

    result = service.restore_version(version, expected_save_version=graph.save_version)

    [restored] = graph.task_node_list.all()
    assert list(restored.surface_list.values_list("id", flat=True)) == []
    [warning] = _warnings_of_type(result["warnings"], "surface_dropped")
    assert (warning["node_name"], warning["missing_id"]) == ("task", reused_id)


@pytest.mark.django_db
def test_restore_drops_another_orgs_inline_mcp_tool_reissued_under_a_purged_id(
    service, graph, default_org, beta, request
):
    mcp_tool = _mcp_tool(default_org, "own", request)
    task_node = TaskNode.objects.create(graph=graph, node_name="task")
    inline_surface = InlineSurface.objects.create(task_node=task_node)
    InlineSurfaceMcpTool.objects.create(
        inline_surface=inline_surface, mcp_tool=mcp_tool, mode="allow"
    )
    version = service.save_version(graph, name="v1")
    reused_id = _reissue_in_other_org(_mcp_tool, mcp_tool, beta, request)
    graph.refresh_from_db()

    result = service.restore_version(version, expected_save_version=graph.save_version)

    [restored] = graph.task_node_list.all()
    assert list(restored.inline_surface.mcp_tools.values_list("mcp_tool_id", flat=True)) == []
    [warning] = _warnings_of_type(result["warnings"], "inline_tool_dropped")
    assert (warning["node_name"], warning["missing_id"]) == ("task", reused_id)


@pytest.mark.django_db
def test_new_flow_from_version_does_not_link_another_orgs_agent(
    service, graph, default_org, beta, request
):
    agent = _agent_definition(default_org, "own", request)
    AgentNode.objects.create(graph=graph, node_name="node", agent_definition=agent)
    version = service.save_version(graph, name="v1")
    _reissue_in_other_org(_agent_definition, agent, beta, request)

    result = service.create_graph_from_version(version)

    [new_node] = AgentNode.objects.filter(graph_id=result["graph_id"])
    assert new_node.agent_definition_id is None
    assert len(_warnings_of_type(result["warnings"], "fk_nulled")) == 1
