import pytest
from rest_framework.test import APIClient

from agents.models import (
    AgentDefaultSurface,
    AgentDefinition,
    AgentInlineSurface,
    AgentInlineSurfacePythonTool,
    InlineSurface,
    InlineSurfacePythonTool,
    Surface,
    SurfaceMcpTool,
    SurfacePlace,
    SurfacePythonTool,
    ToolMode,
)
from tables.models.graph_models import AgentNode, Graph, TaskNode
from tables.models.mcp_models import McpTool
from tables.models.python_models import PythonCode, PythonCodeTool
from rbac.models import Organization, OrganizationUser, Role


def python_usage_detail_url(tool_id) -> str:
    return f"/api/python-code-tool/{tool_id}/usage-detail/"


def mcp_usage_detail_url(tool_id) -> str:
    return f"/api/mcp-tools/{tool_id}/usage-detail/"


# ---- fixtures ----


@pytest.fixture
def org_admin_role(db):
    return Role.objects.get(name="Org Admin", is_built_in=True, org__isnull=True)


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


@pytest.fixture
def member_a(db, django_user_model, org_a, org_admin_role):
    user = django_user_model.objects.create_user(
        email="member_a@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=org_admin_role)
    return user


@pytest.fixture
def client_a(member_a, org_a):
    client = APIClient()
    client.force_authenticate(user=member_a)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org_a.id))
    return client


@pytest.fixture
def python_tool_factory():
    def make(org, name="PyTool", built_in=False):
        code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
        return PythonCodeTool.objects.create(
            name=name, description="d", python_code=code, org=org, built_in=built_in
        )

    return make


@pytest.fixture
def mcp_tool_factory():
    def make(org, name="McpTool"):
        return McpTool.objects.create(
            name=name,
            transport="https://example.com/mcp",
            tool_name="do_thing",
            org=org,
        )

    return make


@pytest.fixture
def unused_python_tool(org_a, python_tool_factory) -> PythonCodeTool:
    return python_tool_factory(org_a, name="UnusedTool")


@pytest.fixture
def unused_mcp_tool(org_a, mcp_tool_factory) -> McpTool:
    return mcp_tool_factory(org_a, name="UnusedMcpTool")


# ---- empty buckets and org scoping ----


def _empty_buckets() -> dict:
    return {"agent_surface": [], "shared_surface": [], "inline_surface": []}


def _attach_on_own_agent_surface(org_a, org_b, tool, mode):
    agent = AgentDefinition.objects.create(name="agent-deny", org=org_a)
    surface = Surface.objects.create(name="s-deny", org=org_a, owner_agent=agent)
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=mode)


def _attach_on_own_task_node(org_a, org_b, tool, mode):
    task_node = TaskNode.objects.create(graph=Graph.objects.create(name="Graph-deny", org=org_a), node_name="task_node_deny")
    InlineSurfacePythonTool.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=task_node), python_tool=tool, mode=mode
    )


def _attach_on_other_orgs_surface(org_a, org_b, tool, mode):
    # Same name as the tool, to rule out name-based false negatives: usage is scoped by Surface.org_id.
    agent_b = AgentDefinition.objects.create(name="agent-b", org=org_b)
    surface_b = Surface.objects.create(name="UnusedTool", org=org_b, owner_agent=agent_b)
    SurfacePythonTool.objects.create(surface=surface_b, python_tool=tool, mode=mode)


def _attach_on_other_orgs_task_node(org_a, org_b, tool, mode):
    task_node_b = TaskNode.objects.create(graph=Graph.objects.create(name="UnusedTool", org=org_b), node_name="task_node_b")
    InlineSurfacePythonTool.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=task_node_b), python_tool=tool, mode=mode
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("built_in", "attach", "mode"),
    [
        # Built-in tools have no org but are visible, so they resolve rather than 404.
        (True, None, None),
        (False, _attach_on_own_agent_surface, ToolMode.DENY),
        (False, _attach_on_own_task_node, ToolMode.DENY),
        (False, _attach_on_other_orgs_surface, ToolMode.ALLOW),
        (False, _attach_on_other_orgs_task_node, ToolMode.ALLOW),
    ],
    ids=["built-in", "deny-on-surface", "deny-inline", "other-orgs-surface", "other-orgs-flow-node"],
)
def test_tool_without_visible_allow_usage_has_empty_buckets(
    client_a, org_a, org_b, python_tool_factory, built_in, attach, mode
):
    tool = python_tool_factory(None if built_in else org_a, name="UnusedTool", built_in=built_in)
    if attach is not None:
        attach(org_a, org_b, tool, mode)

    resp = client_a.get(python_usage_detail_url(tool.id))

    assert resp.status_code == 200
    assert resp.data == _empty_buckets()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("detail_url", "factory"),
    [(python_usage_detail_url, "python_tool_factory"), (mcp_usage_detail_url, "mcp_tool_factory")],
    ids=["python", "mcp"],
)
def test_another_orgs_tool_is_404(request, client_a, org_b, detail_url, factory):
    foreign_tool = request.getfixturevalue(factory)(org_b, name="ForeignTool")

    assert client_a.get(detail_url(foreign_tool.id)).status_code == 404


# ---- each attachment family lands in its own bucket ----


def _attach_on_agent_surface(org, tool):
    surface = Surface.objects.create(
        name="s-owned", org=org, owner_agent=AgentDefinition.objects.create(name="agent-owned", org=org)
    )
    if isinstance(tool, McpTool):
        SurfaceMcpTool.objects.create(surface=surface, mcp_tool=tool, mode=ToolMode.ALLOW)
    else:
        SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ToolMode.ALLOW)
    return surface


def _attach_on_shared_surface(org, tool, assigned_to_an_agent):
    surface = Surface.objects.create(name="s-shared", org=org)
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ToolMode.ALLOW)
    if assigned_to_an_agent:
        AgentDefaultSurface.objects.create(
            agent_definition=AgentDefinition.objects.create(name="agent-shared", org=org),
            surface=surface,
            place=SurfacePlace.ALL,
        )
    return surface


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("detail_url", "tool_fixture"),
    [(python_usage_detail_url, "unused_python_tool"), (mcp_usage_detail_url, "unused_mcp_tool")],
    ids=["python", "mcp"],
)
def test_an_agent_owned_surface_is_listed_under_agent_surface(
    request, client_a, org_a, detail_url, tool_fixture
):
    tool = request.getfixturevalue(tool_fixture)
    surface = _attach_on_agent_surface(org_a, tool)

    resp = client_a.get(detail_url(tool.id))

    assert resp.status_code == 200
    assert resp.data == {
        "agent_surface": [{"id": surface.id, "name": "s-owned", "node_id": None}],
        "shared_surface": [],
        "inline_surface": [],
    }


@pytest.mark.django_db
@pytest.mark.parametrize("assigned_to_an_agent", [False, True], ids=["unassigned", "assigned"])
def test_a_shared_surface_is_listed_under_shared_surface_whoever_it_is_assigned_to(
    client_a, org_a, unused_python_tool, assigned_to_an_agent
):
    surface = _attach_on_shared_surface(org_a, unused_python_tool, assigned_to_an_agent)

    resp = client_a.get(python_usage_detail_url(unused_python_tool.id))

    assert resp.status_code == 200
    assert resp.data == {
        "agent_surface": [],
        "shared_surface": [{"id": surface.id, "name": "s-shared", "node_id": None}],
        "inline_surface": [],
    }


@pytest.mark.django_db
def test_inline_entries_point_at_the_graph_and_name_each_node(
    client_a, org_a, unused_python_tool
):
    """Two nodes in the same graph attaching the tool inline give two entries with the
    graph as `id` (the navigation target); `node_id` tells them apart."""
    graph = Graph.objects.create(name="Graph-collision", org=org_a)
    task_node = TaskNode.objects.create(graph=graph, node_name="task_node_x")
    InlineSurfacePythonTool.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=task_node),
        python_tool=unused_python_tool,
        mode=ToolMode.ALLOW,
    )
    agent_node = AgentNode.objects.create(graph=graph, node_name="agent_node_x")
    AgentInlineSurfacePythonTool.objects.create(
        agent_inline_surface=AgentInlineSurface.objects.create(agent_node=agent_node),
        python_tool=unused_python_tool,
        mode=ToolMode.ALLOW,
    )

    resp = client_a.get(python_usage_detail_url(unused_python_tool.id))

    assert resp.status_code == 200
    assert (resp.data["agent_surface"], resp.data["shared_surface"]) == ([], [])
    assert sorted(resp.data["inline_surface"], key=lambda entry: entry["name"]) == [
        {"id": graph.id, "name": "Graph-collision - agent_node_x", "node_id": agent_node.id},
        {"id": graph.id, "name": "Graph-collision - task_node_x", "node_id": task_node.id},
    ]
