"""Two saves of one python tool, flow node, surface or agent in flight at once (spec 8.2).

The second save reads the row before the first commits. It must still be checked, and
must write, against what the first one left: otherwise it can restore a tool column, a
surface row, a surface or a declared secret the first one changed or removed. Real threads (`tests.concurrent_saves`). Picks of
Flow files racing a save of the flow's rows are pinned by `test_flow_file_picks.py`.
"""

import pytest
from agents.models import AgentDefinition
from agents.models.agent_models import AgentDefaultSurface, SurfacePlace
from agents.models.surface_models import (
    Surface,
    SurfacePythonTool,
    SurfaceStorageItem,
)
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, GraphStorageFilePermission, PythonCode
from tables.models.graph_models import PythonNode, TaskNode
from tools.serializers.python_code_tool_serializers import PythonCodeToolSerializer
from tables.services.secrets import secret_service
from tests.entity_permission_fixtures import (
    assert_use_denied,
    client_of,
    make_python_tool,
    make_role,
    store,
)
from tests.concurrent_saves import second_save_meets_the_first_uncommitted
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE, USE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.USE,
)
ALLOW = "allow"
ORIGINAL_CODE = "def main(): return 1"
OTHER_CODE = "def main(): return 2"


def _member(django_user_model, org, role, email):
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return client_of(user, org)


@pytest.fixture
def report(acme):
    return store(acme, "report.csv")[0]


@pytest.fixture
def admin_client(admin_acme, acme):
    return client_of(admin_acme, acme)


# ---- python tool ----------------------------------------------------------------------


@pytest.mark.django_db
def test_a_tool_save_writes_only_the_columns_it_changes(acme):
    tool = make_python_tool("CSV parser", org=acme)
    stale = type(tool).objects.get(pk=tool.pk)
    type(tool).objects.filter(pk=tool.pk).update(name="CSV reader")

    serializer = PythonCodeToolSerializer(stale, data={"description": "Parses CSV"}, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()

    tool.refresh_from_db()
    assert (tool.name, tool.description) == ("CSV reader", "Parses CSV")


# ---- task node surfaces, shared surface, agent default surfaces, code secrets ----------


@pytest.fixture
def flow(acme, report):
    """A flow whose Flow files give every action on "report.csv": its agents get what their surfaces ask there."""
    graph = Graph.objects.create(name="race-flow", org=acme)
    GraphStorageFilePermission.objects.create(
        graph=graph,
        storage_file=report,
        permissions=int(Permission.LIST | READ | UPDATE | DELETE),
    )
    return graph


@pytest.fixture
def builder_client(django_user_model, acme):
    """Builds flows, agents, surfaces and tools; may only view files and secrets."""
    every_action = int(READ | CREATE | UPDATE | DELETE | USE)
    role = make_role(
        acme,
        "Flow builder",
        **{
            ResourceType.FLOWS.value: every_action,
            ResourceType.AGENTS.value: every_action,
            ResourceType.SURFACES.value: every_action,
            ResourceType.TOOLS.value: every_action,
            ResourceType.FILES.value: int(READ),
            ResourceType.SECRETS.value: int(READ),
        },
    )
    return _member(django_user_model, acme, role, "flow-builder@example.com")


@pytest.fixture
def reports_surface(acme, report):
    """The shared surface "Reports", which may edit "report.csv"."""
    surface = Surface.objects.create(org=acme, name="Reports")
    SurfaceStorageItem.objects.create(
        surface=surface, storage_file=report, can_view=ALLOW, can_edit=ALLOW
    )
    return surface


@pytest.fixture
def storage_tool(acme):
    return make_python_tool("Builder CSV parser", org=acme)


def _allowed(tool):
    return [{"python_tool": tool.pk, "mode": ALLOW}]


@pytest.mark.django_db(transaction=True)
def test_a_task_node_save_read_before_its_surface_was_detached_cannot_attach_it_again(
    builder_client, admin_client, flow, reports_surface
):
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([reports_surface])
    url = f"/api/tasknodes/{node.pk}/"

    # The node gets Edit on "report.csv" through "Reports", so it is locked for the builder
    # until someone holding Edit detaches the surface.
    first, second = second_save_meets_the_first_uncommitted(
        lambda: admin_client.patch(url, {"surface_list": []}, format="json"),
        lambda: builder_client.patch(url, {"surface_list": [reports_surface.pk]}, format="json"),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_403_FORBIDDEN, second.content
    assert list(node.surface_list.all()) == []


@pytest.mark.django_db(transaction=True)
def test_a_surface_save_read_before_its_rows_were_removed_cannot_put_them_back(
    builder_client, flow, report, reports_surface, storage_tool
):
    TaskNode.objects.create(graph=flow, node_name="summarize").surface_list.set([reports_surface])
    url = f"/api/surfaces/{reports_surface.pk}/"
    row_as_stored = {"storage_file": report.pk, "can_view": ALLOW, "can_edit": ALLOW}

    first, second = second_save_meets_the_first_uncommitted(
        lambda: builder_client.patch(
            url, {"storage_items": [], "python_tools": _allowed(storage_tool)}, format="json"
        ),
        lambda: builder_client.patch(url, {"storage_items": [row_as_stored]}, format="json"),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_403_FORBIDDEN, second.content
    assert not SurfaceStorageItem.objects.filter(surface=reports_surface).exists()


@pytest.mark.django_db(transaction=True)
def test_an_agent_save_read_before_its_default_surface_was_removed_cannot_put_it_back(
    builder_client, acme, reports_surface, storage_tool
):
    agent = AgentDefinition.objects.create(org=acme, name="Accountant")
    AgentDefaultSurface.objects.create(
        agent_definition=agent, surface=reports_surface, place=SurfacePlace.REALTIME
    )
    owned = Surface.objects.create(org=acme, name="Accountant surface", owner_agent=agent)
    agent_url = f"/api/agent-definitions/{agent.pk}/"

    def remove_the_default_surface_then_add_a_storage_tool():
        # Without "Reports" the agent's chat has no row, so the storage tool is free.
        removed = builder_client.patch(agent_url, {"default_surfaces": []}, format="json")
        tool_added = builder_client.patch(
            f"/api/surfaces/{owned.pk}/", {"python_tools": _allowed(storage_tool)}, format="json"
        )
        return removed, tool_added

    (removed, tool_added), second = second_save_meets_the_first_uncommitted(
        remove_the_default_surface_then_add_a_storage_tool,
        lambda: builder_client.patch(
            agent_url,
            {"default_surfaces": [{"surface": reports_surface.pk, "place": "realtime"}]},
            format="json",
        ),
    )

    assert removed.status_code == status.HTTP_200_OK, removed.content
    assert tool_added.status_code == status.HTTP_200_OK, tool_added.content
    assert second.status_code == status.HTTP_403_FORBIDDEN, second.content
    assert not AgentDefaultSurface.objects.filter(agent_definition=agent).exists()


@pytest.mark.django_db(transaction=True)
def test_a_code_node_save_read_before_its_secret_was_dropped_cannot_declare_it_again(
    builder_client, acme, flow
):
    secret = secret_service.create(text="sk-race", org=acme, name="RACE_KEY")
    code = PythonCode.objects.create(code=ORIGINAL_CODE, entrypoint="main")
    code.secrets.set([secret])
    node = PythonNode.objects.create(graph=flow, node_name="code", python_code=code)
    url = f"/api/pythonnodes/{node.pk}/"

    # Code that declares nothing reads no secret, so it changes freely.
    first, second = second_save_meets_the_first_uncommitted(
        lambda: builder_client.patch(
            url, {"python_code": {"code": OTHER_CODE, "secret_ids": []}}, format="json"
        ),
        lambda: builder_client.patch(
            url, {"python_code": {"secret_ids": [secret.id]}}, format="json"
        ),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert_use_denied(second, secret)
    code.refresh_from_db()
    assert (code.code, list(code.secrets(manager="all_objects").all())) == (OTHER_CODE, [])
