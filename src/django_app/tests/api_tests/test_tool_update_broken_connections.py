"""Updating a tool's variables so that a connection would miss a required setting is a
409 listing those connections, unless the caller confirms with
?confirm_broken_connections=true."""

import pytest

from agents.models import InlineSurface, Surface
from agents.models.surface_models import AgentInlineSurface
from tables.models.graph_models import AgentNode, Graph, TaskNode
from tables.models.python_models import PythonCode, PythonCodeTool
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


def _variable(name, required=True, default_value=None):
    return {
        "name": name,
        "type": "string",
        "input_type": "user_input",
        "required": required,
        "default_value": default_value,
        "description": "",
    }


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return api_client


@pytest.fixture
def tool(acme):
    return PythonCodeTool.objects.create(
        org=acme,
        name="impact-tool",
        description="test",
        python_code=PythonCode.objects.create(code="def main(): pass"),
        variables=[_variable("db_uri")],
    )


@pytest.fixture
def connections(acme, tool):
    surface = Surface.objects.create(org=acme, name="impact-surface")
    surface.python_tools.create(
        python_tool=tool, mode="allow", name="unset_token", settings={"db_uri": "a"}
    )
    surface.python_tools.create(
        python_tool=tool, mode="allow", name="sets_token", settings={"db_uri": "b", "token": "t"}
    )
    graph = Graph.objects.create(org=acme, name="impact-flow")
    task_node = TaskNode.objects.create(graph=graph, node_name="impact-task")
    InlineSurface.objects.create(task_node=task_node).python_tools.create(
        python_tool=tool, mode="allow", settings={"db_uri": "c"}
    )
    agent_node = AgentNode.objects.create(graph=graph, node_name="impact-agent")
    AgentInlineSurface.objects.create(agent_node=agent_node).python_tools.create(
        python_tool=tool, mode="deny"
    )


def _patch(client, tool, variables, confirm=False):
    url = f"/api/python-code-tool/{tool.pk}/"
    if confirm:
        url += "?confirm_broken_connections=true"
    return client.patch(url, {"variables": variables}, format="json")


@pytest.mark.django_db
class TestToolUpdateBreaksConnections:
    def test_a_new_required_setting_lists_the_connections_it_breaks(
        self, client, tool, connections
    ):
        response = _patch(client, tool, [_variable("db_uri"), _variable("token")])

        assert response.status_code == 409, response.json()
        (error,) = response.json()["errors"]
        assert error["code"] == "tool_update_breaks_connections"
        assert error["context"]["broken_connections"] == [
            {
                "surface": "impact-surface",
                "flow": None,
                "node": None,
                "connection": "unset_token",
                "missing_settings": ["token"],
            },
            {
                "surface": None,
                "flow": "impact-flow",
                "node": "impact-task",
                "connection": "impact-tool",
                "missing_settings": ["token"],
            },
        ]
        tool.refresh_from_db()
        assert [variable["name"] for variable in tool.variables] == ["db_uri"]

    def test_confirming_saves_the_update(self, client, tool, connections):
        response = _patch(client, tool, [_variable("db_uri"), _variable("token")], confirm=True)

        assert response.status_code == 200, response.json()
        tool.refresh_from_db()
        assert [variable["name"] for variable in tool.variables] == ["db_uri", "token"]

    @pytest.mark.parametrize(
        "token",
        [_variable("token", default_value="fallback"), _variable("token", required=False)],
        ids=["with-a-default", "optional"],
    )
    def test_a_setting_that_is_not_required_breaks_nothing(
        self, client, tool, connections, token
    ):
        response = _patch(client, tool, [_variable("db_uri"), token])

        assert response.status_code == 200, response.json()

    def test_a_setting_required_before_is_not_reported_again(self, client, acme, tool):
        surface = Surface.objects.create(org=acme, name="legacy-surface")
        surface.python_tools.create(python_tool=tool, mode="allow", settings={})

        response = _patch(client, tool, [_variable("db_uri", default_value=None)])

        assert response.status_code == 200, response.json()
