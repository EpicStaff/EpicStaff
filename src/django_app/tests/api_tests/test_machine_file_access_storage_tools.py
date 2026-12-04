"""Allowing a storage tool on a machine needs every file action that machine has (spec 8.2).

A python tool that uses storage runs with the file rows of every machine it is allowed
in, so allowing it anew counts as handing its code all of them, as a code change does.
The task node "HR assistant" reads "hr/" through its own surface. The custom role
"Flow builder" edits flows, surfaces and tools; its own rule hides "hr/". "HR keeper" is
the same role without that rule. Exercised over HTTP with the real services.
"""

import pytest
from agents.models import AgentDefinition
from agents.models.surface_models import (
    InlineSurface,
    InlineSurfacePythonTool,
    InlineSurfaceStorageItem,
    Surface,
    SurfacePythonTool,
    SurfaceStorageItem,
)
from django.urls import reverse
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph
from tables.models.graph_models import TaskNode
from tests.entity_permission_fixtures import client_of, give_rule, make_python_tool, make_role, store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

EVERY_ACTION = int(
    Permission.READ | Permission.CREATE | Permission.UPDATE | Permission.DELETE | Permission.USE
)
ALLOW = "allow"


def _member_client(django_user_model, acme, *, sees_hr, hr_folder, email):
    role = make_role(
        acme,
        f"Flow builder {email}",
        **{
            ResourceType.FLOWS.value: EVERY_ACTION,
            ResourceType.AGENTS.value: EVERY_ACTION,
            ResourceType.SURFACES.value: EVERY_ACTION,
            ResourceType.TOOLS.value: EVERY_ACTION,
            ResourceType.FILES.value: int(Permission.READ),
        },
    )
    if not sees_hr:
        give_rule(role, hr_folder, 0)
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return client_of(user, acme)


@pytest.fixture
def hr_folder(acme):
    return store(acme, "hr/")[0]


@pytest.fixture
def builder_client(django_user_model, acme, hr_folder):
    return _member_client(
        django_user_model, acme, sees_hr=False, hr_folder=hr_folder, email="builder@example.com"
    )


@pytest.fixture
def keeper_client(django_user_model, acme, hr_folder):
    return _member_client(
        django_user_model, acme, sees_hr=True, hr_folder=hr_folder, email="keeper@example.com"
    )


@pytest.fixture
def hr_assistant(acme, hr_folder):
    """The task node "HR assistant", whose own surface views "hr/"."""
    flow = Graph.objects.create(name="HR flow", org=acme)
    node = TaskNode.objects.create(graph=flow, node_name="HR assistant")
    inline = InlineSurface.objects.create(task_node=node)
    InlineSurfaceStorageItem.objects.create(
        inline_surface=inline, storage_file=hr_folder, can_view=ALLOW
    )
    return node


@pytest.fixture
def csv_parser(acme):
    return make_python_tool("CSV parser", org=acme, use_storage=True)


def _add_tool_to_own_surface(client, node, tool, hr_row):
    return client.patch(
        f"/api/tasknodes/{node.pk}/",
        {
            "inline_surface": {
                "python_tools": [{"python_tool": tool.pk, "mode": ALLOW}],
                "storage_items": [{**hr_row, "can_view": ALLOW}],
            }
        },
        format="json",
    )


@pytest.mark.django_db
def test_adding_a_storage_tool_to_a_nodes_own_surface_needs_its_file_actions(
    builder_client, hr_assistant, csv_parser
):
    # The builder cannot view "hr/": the read showed its row as null, sent back as null.
    response = _add_tool_to_own_surface(
        builder_client, hr_assistant, csv_parser, {"storage_file": None}
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.json()["hidden_denied_count"] == 1
    assert not InlineSurfacePythonTool.objects.filter(python_tool=csv_parser).exists()


@pytest.mark.django_db
def test_a_holder_of_the_file_actions_adds_the_storage_tool(
    keeper_client, hr_assistant, hr_folder, csv_parser
):
    response = _add_tool_to_own_surface(
        keeper_client, hr_assistant, csv_parser, {"storage_file": hr_folder.pk}
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert InlineSurfacePythonTool.objects.filter(python_tool=csv_parser).exists()


@pytest.mark.django_db
def test_adding_a_tool_that_uses_no_storage_needs_nothing(builder_client, acme, hr_assistant):
    formatter = make_python_tool("Formatter", org=acme, use_storage=False)

    response = _add_tool_to_own_surface(
        builder_client, hr_assistant, formatter, {"storage_file": None}
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert InlineSurfacePythonTool.objects.filter(python_tool=formatter).exists()


@pytest.mark.django_db
def test_adding_a_storage_tool_to_a_shared_surface_counts_for_each_node_listing_it(
    builder_client, acme, hr_assistant, csv_parser
):
    shared = Surface.objects.create(org=acme, name="Office tools")
    hr_assistant.surface_list.add(shared)

    response = builder_client.patch(
        reverse("surface-detail", args=[shared.pk]),
        {"python_tools": [{"python_tool": csv_parser.pk, "mode": ALLOW}]},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.json()["hidden_denied_count"] == 1
    assert not SurfacePythonTool.objects.filter(python_tool=csv_parser).exists()


@pytest.mark.django_db
def test_placing_a_storage_tool_in_an_agents_realtime_chat_needs_the_chats_file_actions(
    builder_client, acme, hr_folder, csv_parser
):
    agent = AgentDefinition.objects.create(org=acme, name="HR voice")
    # An owned surface without a default-surface row reaches the agent's realtime chat.
    hr_drive = Surface.objects.create(org=acme, name="HR drive", owner_agent=agent)
    SurfaceStorageItem.objects.create(surface=hr_drive, storage_file=hr_folder, can_view=ALLOW)
    office_tools = Surface.objects.create(org=acme, name="Office tools")
    SurfacePythonTool.objects.create(surface=office_tools, python_tool=csv_parser, mode=ALLOW)

    response = builder_client.patch(
        reverse("agentdefinition-detail", args=[agent.pk]),
        {"default_surfaces": [{"surface": office_tools.pk, "place": "realtime"}]},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.json()["hidden_denied_count"] == 1
    assert not agent.default_surfaces.exists()
