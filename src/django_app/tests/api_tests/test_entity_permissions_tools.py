"""Per-item permissions on python tools, MCP tools and the configurations of a python tool.

The custom role "Support" may View tools, and the agents, flows and surfaces that use them, by default. Of each kind, the tool "Order lookup"
has no own rule, so it is view-only; an own rule gives the role View, Edit and Delete on
the tool "Refund helper"; an own rule with no actions hides the tool "Payroll export".
A built-in python tool belongs to no organization: no role holds a rule on it, it is
seen through the Default Actions and offers View and Export at most.
"""

import re
from types import SimpleNamespace

import pytest

from agents.models import (
    AgentDefinition,
    InlineSurface,
    InlineSurfacePythonTool,
    Surface,
    SurfacePythonTool,
    ToolMode,
)
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph
from tools.models import McpTool, PythonCodeTool, PythonCodeToolConfig
from tables.models.graph_models import TaskNode
from tests.entity_permission_fixtures import (
    ITEM_FACTORIES,
    client_of,
    denied,
    give_rule,
    make_python_tool,
    make_role,
    rows_of,
    without_digits,
)
from tests.error_envelope import error_context
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE, EXPORT = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.EXPORT,
)
TOOLS = ResourceType.TOOLS.value
URLS = {"python_tool": "/api/python-code-tool/", "mcp_tool": "/api/mcp-tools/"}
MODELS = {"python_tool": PythonCodeTool, "mcp_tool": McpTool}
CONFIGS_URL = "/api/python-code-tool-configs/"
TOOL_NAMES = {"Order lookup", "Refund helper", "Payroll export", "Web search"}
MISSING_ID = 999_999


def is_live(tool):
    return type(tool).objects.filter(pk=tool.pk).exists()


def member_client(django_user_model, role, org):
    user = django_user_model.objects.create_user(
        email=f"{role.name.lower()}@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return client_of(user, org)


@pytest.fixture
def support_role(acme):
    return make_role(
        acme,
        "Support",
        **{
            TOOLS: int(READ | CREATE),
            ResourceType.AGENTS.value: int(READ),
            ResourceType.FLOWS.value: int(READ),
            ResourceType.SURFACES.value: int(READ),
        },
    )


@pytest.fixture
def support_client(django_user_model, acme, support_role):
    return member_client(django_user_model, support_role, acme)


def tools_of(kind, org, role):
    make = ITEM_FACTORIES[kind]
    tools = SimpleNamespace(
        view_only=make(org, "Order lookup"),
        editable=make(org, "Refund helper"),
        hidden=make(org, "Payroll export"),
    )
    give_rule(role, tools.editable, READ | UPDATE | DELETE)
    give_rule(role, tools.hidden, 0)
    return tools


@pytest.fixture(params=["python_tool", "mcp_tool"])
def kind(request):
    return request.param


@pytest.fixture
def tools(kind, acme, support_role):
    return tools_of(kind, acme, support_role)


# ---- the tool itself, both kinds ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "path"),
    [("get", ""), ("patch", ""), ("delete", "")],
)
def test_tool_hidden_item_is_404(support_client, kind, tools, method, path):
    send = getattr(support_client, method)

    hidden = send(f"{URLS[kind]}{tools.hidden.id}/{path}", {}, format="json")
    missing = send(f"{URLS[kind]}{MISSING_ID}/{path}", {}, format="json")

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert MODELS[kind].objects.filter(pk=tools.hidden.pk, name="Payroll export").exists()


@pytest.mark.django_db
@pytest.mark.parametrize(("method", "action"), [("patch", "update"), ("delete", "delete")])
def test_tool_without_the_action_is_403(support_client, kind, tools, method, action):
    response = getattr(support_client, method)(
        f"{URLS[kind]}{tools.view_only.id}/", {"name": "Renamed"}, format="json"
    )

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == denied(tools.view_only, action)
    assert MODELS[kind].objects.filter(pk=tools.view_only.pk, name="Order lookup").exists()


@pytest.mark.django_db
def test_tool_with_the_action_passes(support_client, kind, tools):
    url = f"{URLS[kind]}{tools.editable.id}/"

    renamed = support_client.patch(url, {"name": "Refunds"}, format="json")
    deleted = support_client.delete(url)

    assert renamed.status_code == 200, renamed.content
    assert renamed.json()["name"] == "Refunds"
    assert deleted.status_code == 204, deleted.content
    assert not is_live(tools.editable)


@pytest.mark.django_db
def test_tool_list_omits_hidden(support_client, kind, tools):
    response = support_client.get(URLS[kind])

    assert response.status_code == 200, response.content
    assert {
        row["name"]: row["entity_actions_allowed"]
        for row in rows_of(response)
        if row["name"] in TOOL_NAMES
    } == {
        "Order lookup": ["read"],
        "Refund helper": ["read", "update", "delete"],
    }


# ---- bulk delete ----


@pytest.mark.django_db
def test_bulk_delete_mixed_ids_is_all_or_nothing(support_client, kind, tools):
    url = f"{URLS[kind]}bulk-delete/"

    with_view_only = support_client.post(
        url, {"ids": [tools.editable.id, tools.view_only.id]}, format="json"
    )
    with_hidden = support_client.post(
        url, {"ids": [tools.editable.id, tools.hidden.id]}, format="json"
    )

    assert with_view_only.status_code == 403, with_view_only.content
    assert error_context(with_view_only.json())["denied_entities"] == denied(tools.view_only, "delete")
    # A hidden id is left out like a missing one; the rest is deleted.
    assert with_hidden.status_code == 200, with_hidden.content
    assert with_hidden.json() == {"deleted": 1, "ids": [tools.editable.id, tools.hidden.id]}
    assert not is_live(tools.editable)
    assert is_live(tools.view_only)
    assert is_live(tools.hidden)


# ---- usage ----


@pytest.mark.django_db
def test_usage_for_an_id_list_skips_hidden_tools(support_client, kind, tools):
    url = f"{URLS[kind]}usage/"

    asked = support_client.post(
        url, {"ids": [tools.view_only.id, tools.hidden.id, MISSING_ID]}, format="json"
    )
    everything = support_client.post(url, {}, format="json")

    assert asked.status_code == 200, asked.content
    assert [row["id"] for row in asked.json()] == [tools.view_only.id]
    listed_ids = {row["id"] for row in everything.json()}
    assert {tools.view_only.id, tools.editable.id} <= listed_ids
    assert tools.hidden.id not in listed_ids


@pytest.mark.django_db
def test_usage_detail_of_a_hidden_tool_is_404(support_client, kind, tools):
    hidden = support_client.get(f"{URLS[kind]}{tools.hidden.id}/usage-detail/")
    missing = support_client.get(f"{URLS[kind]}{MISSING_ID}/usage-detail/")
    view_only = support_client.get(f"{URLS[kind]}{tools.view_only.id}/usage-detail/")

    assert hidden.status_code == 404, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    assert view_only.status_code == 200, view_only.content


@pytest.mark.django_db
def test_usage_names_hidden_flows_and_agents_and_nothing_else(
    support_client, support_role, acme
):
    tool = make_python_tool("Order lookup", org=acme)
    visible_agent = AgentDefinition.objects.create(name="Order desk", org=acme)
    hidden_agent = AgentDefinition.objects.create(name="Payroll agent", org=acme)
    visible_flow = Graph.objects.create(name="Refunds flow", org=acme)
    hidden_flow = Graph.objects.create(name="Payroll flow", org=acme)
    give_rule(support_role, hidden_agent, 0)
    give_rule(support_role, hidden_flow, 0)
    visible_surface = Surface.objects.create(name="Desk notes", org=acme, owner_agent=visible_agent)
    for surface in (
        visible_surface,
        Surface.objects.create(name="Payroll notes", org=acme, owner_agent=hidden_agent),
        Surface.objects.create(name="Payroll extras", org=acme, owner_agent=hidden_agent),
    ):
        SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ToolMode.ALLOW)
    visible_node = TaskNode.objects.create(graph=visible_flow, node_name="Pay out")
    for node in (
        visible_node,
        TaskNode.objects.create(graph=hidden_flow, node_name="Salaries"),
        TaskNode.objects.create(graph=hidden_flow, node_name="Bonuses"),
    ):
        InlineSurfacePythonTool.objects.create(
            inline_surface=InlineSurface.objects.create(task_node=node),
            python_tool=tool,
            mode=ToolMode.ALLOW,
        )

    detail = support_client.get(f"{URLS['python_tool']}{tool.id}/usage-detail/")
    counts = support_client.post(f"{URLS['python_tool']}usage/", {"ids": [tool.id]}, format="json")

    assert detail.status_code == 200, detail.content
    assert detail.json() == {
        "agent_surface": [
            {"id": visible_surface.id, "name": "Desk notes", "node_id": None},
            {"id": None, "name": "Payroll agent", "node_id": None},
        ],
        "shared_surface": [],
        "inline_surface": [
            {"id": visible_flow.id, "name": "Refunds flow - Pay out", "node_id": visible_node.id},
            {"id": None, "name": "Payroll flow", "node_id": None},
        ],
    }
    assert counts.json() == [
        {
            "id": tool.id,
            "agent_surface_count": 2,
            "shared_surface_count": 0,
            "inline_surface_count": 2,
            "is_built_in": False,
        }
    ]


@pytest.mark.django_db
def test_usage_tells_nothing_to_a_caller_who_may_not_view_surfaces(django_user_model, acme):
    # Usage is told only through the surfaces holding the tool; a caller who may not see
    # surfaces would learn from it what they hold.
    role = make_role(
        acme,
        "Tools only",
        **{TOOLS: int(READ), ResourceType.AGENTS.value: int(READ), ResourceType.FLOWS.value: int(READ)},
    )
    client = member_client(django_user_model, role, acme)
    tool = make_python_tool("Order lookup", org=acme)
    agent = AgentDefinition.objects.create(name="Order desk", org=acme)
    for surface in (
        Surface.objects.create(name="Desk notes", org=acme, owner_agent=agent),
        Surface.objects.create(name="Shared notes", org=acme),
    ):
        SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ToolMode.ALLOW)
    flow = Graph.objects.create(name="Refunds flow", org=acme)
    InlineSurfacePythonTool.objects.create(
        inline_surface=InlineSurface.objects.create(
            task_node=TaskNode.objects.create(graph=flow, node_name="Pay out")
        ),
        python_tool=tool,
        mode=ToolMode.ALLOW,
    )

    detail = client.get(f"{URLS['python_tool']}{tool.id}/usage-detail/")
    counts = client.post(f"{URLS['python_tool']}usage/", {"ids": [tool.id]}, format="json")

    assert detail.status_code == 200, detail.content
    assert detail.json() == {"agent_surface": [], "shared_surface": [], "inline_surface": []}
    assert counts.json() == [
        {
            "id": tool.id,
            "agent_surface_count": 0,
            "shared_surface_count": 0,
            "inline_surface_count": 0,
            "is_built_in": False,
        }
    ]


# ---- built-in python tools ----


@pytest.mark.django_db
def test_built_in_tool_stays_visible_and_is_never_deleted_for_a_role_with_rules(
    django_user_model, acme
):
    role = make_role(acme, "Builder", **{TOOLS: int(READ | UPDATE | DELETE | EXPORT)})
    for name in ("Order lookup", "Refund helper"):
        give_rule(role, make_python_tool(name, org=acme), 0)
    built_in = make_python_tool("Web search", built_in=True)
    client = member_client(django_user_model, role, acme)
    url = f"{URLS['python_tool']}{built_in.id}/"

    listed = client.get(URLS["python_tool"])
    renamed = client.patch(url, {"name": "Changed"}, format="json")
    deleted = client.delete(url)
    bulk_deleted = client.post(
        f"{URLS['python_tool']}bulk-delete/", {"ids": [built_in.id]}, format="json"
    )

    assert {
        row["name"]: row["entity_actions_allowed"]
        for row in rows_of(listed)
        if row["name"] in TOOL_NAMES
    } == {"Web search": ["read", "update", "export"]}
    # The existing protection refuses changing the tool itself; Edit stays for its
    # labels and configurations.
    assert renamed.status_code == 400, renamed.content
    assert deleted.status_code == 403, deleted.content
    assert error_context(deleted.json())["denied_entities"] == denied(built_in, "delete")
    assert bulk_deleted.json()["deleted"] == 0
    assert PythonCodeTool.objects.filter(pk=built_in.pk, name="Web search").exists()


# ---- the configurations of a python tool follow the tool ----


@pytest.mark.django_db
def test_tool_config_follows_its_tool(support_client, acme, support_role):
    tools = tools_of("python_tool", acme, support_role)
    configs = SimpleNamespace(
        **{
            name: PythonCodeToolConfig.objects.create(name=f"{name} config", tool=tool, org=acme)
            for name, tool in vars(tools).items()
        }
    )

    def create_under(tool_id):
        return support_client.post(
            CONFIGS_URL, {"name": "new", "tool": tool_id, "configuration": {}}, format="json"
        )

    listed = support_client.get(CONFIGS_URL)
    read_hidden = support_client.get(f"{CONFIGS_URL}{configs.hidden.id}/")
    read_missing = support_client.get(f"{CONFIGS_URL}{MISSING_ID}/")
    create_hidden = create_under(tools.hidden.id)
    create_missing = create_under(MISSING_ID)
    create_view_only = create_under(tools.view_only.id)
    change_view_only = support_client.patch(
        f"{CONFIGS_URL}{configs.view_only.id}/", {"name": "changed"}, format="json"
    )
    move_to_view_only = support_client.patch(
        f"{CONFIGS_URL}{configs.editable.id}/",
        # The serializer asks for the name on every write.
        {"name": "editable config", "tool": tools.view_only.id},
        format="json",
    )
    delete_view_only = support_client.delete(f"{CONFIGS_URL}{configs.view_only.id}/")
    filtered_hidden = support_client.get(CONFIGS_URL, {"tool": tools.hidden.id})
    filtered_missing = support_client.get(CONFIGS_URL, {"tool": MISSING_ID})
    create_editable = create_under(tools.editable.id)

    assert filtered_hidden.status_code == 200, filtered_hidden.content
    assert filtered_hidden.json() == filtered_missing.json()
    assert {row["name"] for row in rows_of(listed)} == {
        "view_only config",
        "editable config",
    }
    assert read_hidden.status_code == 404, read_hidden.content
    assert read_hidden.json() == read_missing.json()
    assert create_hidden.status_code == 400, create_hidden.content
    assert without_digits(create_hidden) == without_digits(create_missing)
    for refused in (create_view_only, change_view_only, move_to_view_only, delete_view_only):
        assert refused.status_code == 403, refused.content
        assert error_context(refused.json())["denied_entities"] == denied(tools.view_only, "update")
    assert create_editable.status_code == 201, create_editable.content
    assert set(PythonCodeToolConfig.objects.values_list("tool_id", "name")) == {
        (tools.view_only.id, "view_only config"),
        (tools.editable.id, "editable config"),
        (tools.hidden.id, "hidden config"),
        (tools.editable.id, "new"),
    }


# ---- the two tool kinds are independent ----


@pytest.mark.django_db
def test_python_and_mcp_rules_are_independent(django_user_model, acme):
    shared_id = 900_001
    role = make_role(acme, "Mcp cleaner", **{TOOLS: int(READ)})
    python_tool = make_python_tool("Order lookup", org=acme, id=shared_id)
    other_python_tool = make_python_tool("Refund helper", org=acme)
    mcp_tool = McpTool.objects.create(
        id=shared_id,
        name="Payroll export",
        org=acme,
        transport="https://example.com/mcp",
        tool_name="search",
    )
    # Delete reaches the tools resource type only through this one MCP tool, so the
    # resource-type check lets a delete of any tool through to the per-item check.
    give_rule(role, mcp_tool, READ | DELETE)
    give_rule(role, python_tool, 0)
    client = member_client(django_user_model, role, acme)

    python_read = client.get(f"{URLS['python_tool']}{shared_id}/")
    mcp_read = client.get(f"{URLS['mcp_tool']}{shared_id}/")
    python_delete = client.delete(f"{URLS['python_tool']}{other_python_tool.id}/")
    python_bulk_delete = client.post(
        f"{URLS['python_tool']}bulk-delete/", {"ids": [other_python_tool.id]}, format="json"
    )
    mcp_delete = client.delete(f"{URLS['mcp_tool']}{shared_id}/")

    assert python_read.status_code == 404, python_read.content
    assert mcp_read.status_code == 200, mcp_read.content
    for refused in (python_delete, python_bulk_delete):
        assert refused.status_code == 403, refused.content
        assert error_context(refused.json())["denied_entities"] == denied(other_python_tool, "delete"
        )
    assert mcp_delete.status_code == 204, mcp_delete.content
    assert not is_live(mcp_tool)
    assert is_live(python_tool) and is_live(other_python_tool)
