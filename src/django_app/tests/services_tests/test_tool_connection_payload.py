"""A python tool connection reaches the run payload: its name, description and
settings replace the tool's own, a secret marker in the settings adds that secret to
the code's secret names, and a tool connected twice gives two payloads, in a flow
and in a realtime chat."""

from __future__ import annotations

import pytest

from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from agents.models import AgentDefaultSurface, AgentDefinition, Surface, SurfacePlace
from rbac.models import Organization
from src.shared.models import CombinedSurfacePythonToolData
from tables.models.graph_models import Graph, TaskNode
from tables.models.python_models import PythonCode
from tables.services.converter_service import ConverterService
from realtime.services.realtime_surface_service import RealtimeSurfaceService
from tables.services.task_node_payload_service import TaskNodePayloadService
from tools.models import PythonCodeTool, PythonCodeToolConfig


def _variable(name, required, default_value):
    return {
        "name": name,
        "type": "string",
        "input_type": "user_input",
        "required": required,
        "default_value": default_value,
        "description": "",
    }


@pytest.fixture
def org(db):
    return Organization.objects.create(name="connection-payload-org")


@pytest.fixture
def database_tool(org):
    return PythonCodeTool.objects.create(
        org=org,
        name="Database Search",
        description="Search a database.",
        python_code=PythonCode.objects.create(code="def main(**kw): return kw"),
        variables=[_variable("db_uri", True, None), _variable("read_only", False, True)],
    )


@pytest.fixture
def agent_definition(org):
    return AgentDefinition.objects.create(
        org=org,
        name="connection-payload-agent",
        instruction_list=[{"name": "Instruction_1.md", "content": "do things"}],
    )


@pytest.fixture
def two_connection_surface(org, database_tool):
    surface = Surface.objects.create(org=org, name="connection-payload-surface")
    surface.python_tools.create(
        python_tool=database_tool,
        mode="allow",
        name="production_db",
        settings={"db_uri": "epicstaff_secret(prod_db)"},
    )
    surface.python_tools.create(
        python_tool=database_tool,
        mode="allow",
        name="staging_db",
        settings={"db_uri": "postgres://staging"},
    )
    return surface


def _convert(tool, connection=None):
    return ConverterService().convert_tool_to_base_tool_pydantic(tool, connection=connection)


def _connection(tool, **fields):
    return CombinedSurfacePythonToolData(python_tool=tool.pk, mode="allow", **fields)


@pytest.mark.django_db
class TestConvertConnection:
    def test_named_connection_replaces_name_description_and_settings(self, database_tool):
        tool_data = _convert(
            database_tool,
            _connection(
                database_tool,
                name="production_db",
                description="Read production.",
                settings={"db_uri": "epicstaff_secret(prod_db)"},
            ),
        )

        assert tool_data.unique_name == f"python-code-tool:{database_tool.pk}/production_db"
        assert (tool_data.data.name, tool_data.data.description) == (
            "production_db",
            "Read production.",
        )
        python_code = tool_data.data.python_code
        assert python_code.global_kwargs == {
            "db_uri": "epicstaff_secret(prod_db)",
            "read_only": True,
        }
        assert python_code.secret_names == ["prod_db"]

    def test_setting_overrides_the_tool_default(self, database_tool):
        tool_data = _convert(
            database_tool, _connection(database_tool, settings={"db_uri": "x", "read_only": False})
        )

        assert tool_data.data.python_code.global_kwargs["read_only"] is False

    def test_unnamed_connection_keeps_the_tool_name_and_unique_name(self, database_tool):
        tool_data = _convert(database_tool, _connection(database_tool, settings={"db_uri": "x"}))

        assert tool_data.unique_name == f"python-code-tool:{database_tool.pk}"
        assert (tool_data.data.name, tool_data.data.description) == (
            "Database Search",
            "Search a database.",
        )
        assert tool_data.data.python_code.secret_names == []

    def test_without_connection_the_tool_runs_with_its_defaults(self, database_tool):
        tool_data = _convert(database_tool)

        assert tool_data.data.python_code.global_kwargs == {"read_only": True}


SCHEMA_SHAPED_VARIABLES = {"properties": {"text": {"type": "string"}}, "required": ["text"]}


def _tool_with_variables(org, variables):
    return PythonCodeTool.objects.create(
        org=org,
        name="Odd Variables",
        description="test",
        python_code=PythonCode.objects.create(code="def main(**kw): return kw"),
        variables=variables,
    )


def _convert_configured(tool):
    config = PythonCodeToolConfig.objects.create(
        name="odd-config", tool=tool, org=tool.org, configuration={}
    )
    return ConverterService().convert_python_code_tool_config_to_pydantic(config)


def _convert_direct(tool):
    return ConverterService().convert_python_code_tool_to_pydantic(tool)


@pytest.mark.django_db
@pytest.mark.parametrize("convert", [_convert_direct, _convert_configured], ids=["direct", "configured"])
class TestToolWhoseVariablesAreNotAList:
    """An args JSON schema stored instead of a list, from an API create or an import of
    an old export, must not stop the agent run."""

    def test_the_tool_runs_with_no_variables(self, org, convert):
        tool_data = convert(_tool_with_variables(org, SCHEMA_SHAPED_VARIABLES))

        assert tool_data.variables == []
        assert tool_data.python_code.global_kwargs == {}

    def test_entries_that_are_not_named_variables_do_not_hide_the_valid_ones(
        self, org, convert
    ):
        tool_data = convert(
            _tool_with_variables(
                org,
                [
                    "text",
                    {"input_type": "user_input", "required": True, "default_value": "x"},
                    {**_variable("read_only", False, True), "name": 7},
                    _variable("read_only", False, True),
                ],
            )
        )

        assert [variable["name"] for variable in tool_data.variables] == ["read_only"]
        assert tool_data.python_code.global_kwargs == {"read_only": True}


@pytest.mark.django_db
def test_flow_node_gets_one_payload_per_connection(
    org, agent_definition, two_connection_surface, database_tool
):
    graph = Graph.objects.create(org=org, name="connection-payload-graph")
    task_node = TaskNode.objects.create(
        graph=graph, node_name="connection-payload-node", agent_definition=agent_definition
    )
    task_node.surface_list.set([two_connection_surface])

    task_data = TaskNodePayloadService(ConverterService()).build_task_node_data(
        task_node,
        node_name="connection-payload-node",
        graph_id=graph.pk,
        session_id=None,
        default_model_resolver=OrgDefaultModelResolver(None, roles=()),
    )

    assert {
        tool.unique_name: tool.data.python_code.global_kwargs["db_uri"] for tool in task_data.tools
    } == {
        f"python-code-tool:{database_tool.pk}/production_db": "epicstaff_secret(prod_db)",
        f"python-code-tool:{database_tool.pk}/staging_db": "postgres://staging",
    }


@pytest.mark.django_db
def test_realtime_chat_gets_one_payload_per_connection(
    agent_definition, two_connection_surface, database_tool
):
    AgentDefaultSurface.objects.create(
        agent_definition=agent_definition,
        surface=two_connection_surface,
        place=SurfacePlace.REALTIME,
    )

    resolution = RealtimeSurfaceService(converter_service=ConverterService()).resolve(
        agent_definition
    )

    assert sorted(tool.data.name for tool in resolution.tools) == ["production_db", "staging_db"]


def _realtime_tool_names(agent_definition, surface):
    AgentDefaultSurface.objects.create(
        agent_definition=agent_definition, surface=surface, place=SurfacePlace.REALTIME
    )
    resolution = RealtimeSurfaceService(converter_service=ConverterService()).resolve(
        agent_definition
    )
    return sorted(tool.data.name for tool in resolution.tools)


@pytest.mark.django_db
def test_realtime_resolve_drops_a_python_tool_owned_by_another_org(
    org, agent_definition, database_tool
):
    other_org = Organization.objects.create(name="connection-payload-other-org")
    foreign_tool = PythonCodeTool.objects.create(
        org=other_org,
        built_in=False,
        name="Foreign Tool",
        description="Another org's tool.",
        python_code=PythonCode.objects.create(code="def main(**kw): return kw"),
    )
    surface = Surface.objects.create(org=org, name="connection-payload-mixed-surface")
    surface.python_tools.create(python_tool=database_tool, mode="allow", name="own_tool")
    surface.python_tools.create(python_tool=foreign_tool, mode="allow", name="foreign_tool")

    assert _realtime_tool_names(agent_definition, surface) == ["own_tool"]


@pytest.mark.django_db
def test_realtime_resolve_keeps_a_built_in_python_tool(org, agent_definition):
    built_in_tool = PythonCodeTool.objects.create(
        org=None,
        built_in=True,
        name="Built-in Tool",
        description="Shared by every org.",
        python_code=PythonCode.objects.create(code="def main(**kw): return kw"),
    )
    surface = Surface.objects.create(org=org, name="connection-payload-built-in-surface")
    surface.python_tools.create(python_tool=built_in_tool, mode="allow", name="built_in_tool")

    assert _realtime_tool_names(agent_definition, surface) == ["built_in_tool"]
