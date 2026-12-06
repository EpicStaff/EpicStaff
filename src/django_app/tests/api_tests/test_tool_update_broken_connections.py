"""Updating a tool's variables so that a connection would miss a required setting is a
409 listing those connections, unless the caller confirms with
?confirm_broken_connections=true."""

import pytest

from agents.models import AgentDefinition, InlineSurface, Surface
from agents.models.surface_models import AgentInlineSurface
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models.graph_models import AgentNode, Graph, TaskNode
from tables.models.python_models import PythonCode, PythonCodeTool
from tests.entity_permission_fixtures import client_of, give_rule, make_role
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
        assert response.json()["broken_connections"] == [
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
        assert response.json()["hidden_count"] == 0
        tool.refresh_from_db()
        assert [variable["name"] for variable in tool.variables] == ["db_uri"]

    def test_connections_in_places_the_caller_cannot_view_are_only_counted(
        self, django_user_model, acme, tool
    ):
        role = make_role(
            acme,
            "Tool keeper",
            **{
                ResourceType.TOOLS.value: int(Permission.READ | Permission.UPDATE),
                ResourceType.FLOWS.value: int(Permission.READ),
                ResourceType.AGENTS.value: int(Permission.READ),
            },
        )
        user = django_user_model.objects.create_user(
            email="tool-keeper@example.com", password="StrongPass123!"
        )
        OrganizationUser.objects.create(user=user, org=acme, role=role)
        for place, hidden in (("Refund", False), ("Payroll", True)):
            agent = AgentDefinition.objects.create(org=acme, name=f"{place} agent")
            flow = Graph.objects.create(org=acme, name=f"{place} flow")
            if hidden:
                give_rule(role, agent, 0)
                give_rule(role, flow, 0)
            owned = Surface.objects.create(org=acme, name=f"{place} surface", owner_agent=agent)
            owned.python_tools.create(python_tool=tool, mode="allow", settings={})
            node = TaskNode.objects.create(graph=flow, node_name=f"{place} task")
            InlineSurface.objects.create(task_node=node).python_tools.create(
                python_tool=tool, mode="allow", settings={}
            )

        response = _patch(client_of(user, acme), tool, [_variable("db_uri"), _variable("token")])

        assert response.status_code == 409, response.json()
        assert [
            (entry["surface"], entry["flow"], entry["node"])
            for entry in response.json()["broken_connections"]
        ] == [("Refund surface", None, None), (None, "Refund flow", "Refund task")]
        assert response.json()["hidden_count"] == 2
        assert "Payroll" not in response.content.decode()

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
