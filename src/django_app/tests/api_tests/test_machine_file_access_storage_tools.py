"""Allowing a storage tool on a machine needs every file action that machine has (spec 8.2).

A python tool that uses storage runs with the file rows of every machine it is allowed
in, so allowing it anew counts as handing its code all of them, as a code change does.
On an agent or task node those rows are what the node gets in its flow: its surfaces
capped by the flow's Flow files. The task node "HR assistant" reads "hr/" through its own
surface. The custom role "Flow builder" edits flows, surfaces and tools; its own rule
hides "hr/". "HR keeper" is the same role without that rule. Exercised over HTTP with
the real services.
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
from tables.models import Graph, PythonCodeTool
from tables.graph_versioning.services import GraphVersioningService
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.models.graph_models import StartNode, TaskNode
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.restore_service import RestoreService
from tests.api_tests.test_flow_files_save import _refused_entities
from tests.api_tests.test_flow_files_save import _row as _flow_files_row
from tests.entity_permission_fixtures import client_of, give_rule, make_python_tool, make_role, store
from tests.error_envelope import error_codes, error_context
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

EVERY_ACTION = int(
    Permission.READ | Permission.CREATE | Permission.UPDATE | Permission.DELETE | Permission.USE
)
ALLOW = "allow"


def _member(django_user_model, acme, *, hidden, email):
    """A flow builder who may view every file except `hidden` (None: every file)."""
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
    if hidden is not None:
        give_rule(role, hidden, 0)
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return user


@pytest.fixture
def hr_folder(acme):
    return store(acme, "hr/")[0]


@pytest.fixture
def builder(django_user_model, acme, hr_folder):
    return _member(django_user_model, acme, hidden=hr_folder, email="builder@example.com")


@pytest.fixture
def keeper(django_user_model, acme):
    return _member(django_user_model, acme, hidden=None, email="keeper@example.com")


@pytest.fixture
def builder_client(builder, acme):
    return client_of(builder, acme)


@pytest.fixture
def keeper_client(keeper, acme):
    return client_of(keeper, acme)


@pytest.fixture
def hr_assistant(acme, hr_folder):
    """The task node "HR assistant", whose own surface views "hr/"."""
    flow = Graph.objects.create(name="HR flow", org=acme)
    StartNode.objects.create(graph=flow, variables={})
    node = TaskNode.objects.create(graph=flow, node_name="HR assistant")
    inline = InlineSurface.objects.create(task_node=node)
    InlineSurfaceStorageItem.objects.create(
        inline_surface=inline, storage_file=hr_folder, can_view=ALLOW
    )
    return node


@pytest.fixture
def csv_parser(acme):
    return make_python_tool("CSV parser", org=acme, use_storage=True)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("lacks_view", "allowed"),
    [
        pytest.param(True, False, id="saver-without-view"),
        pytest.param(False, True, id="saver-with-view-without-edit"),
    ],
)
def test_allowing_a_storage_tool_on_a_node_needs_what_the_node_gets_in_its_flow(
    django_user_model, acme, csv_parser, lacks_view, allowed
):
    # The surface Finance asks View + Edit on "finance/"; the flow gives View only, so the
    # tool would run with View. A file inside "finance/" the saver cannot view means they
    # lack View on the folder, which they still see and the refusal names.
    finance, salaries = store(acme, "finance/", "finance/salaries.csv")
    surface = Surface.objects.create(org=acme, name="Finance")
    SurfaceStorageItem.objects.create(
        surface=surface, storage_file=finance, can_view=ALLOW, can_edit=ALLOW
    )
    flow = Graph.objects.create(name="Finance flow", org=acme)
    _flow_files_row(flow, finance, Permission.READ)
    node = TaskNode.objects.create(graph=flow, node_name="Finance assistant")
    node.surface_list.set([surface])
    saver = _member(
        django_user_model,
        acme,
        hidden=salaries if lacks_view else None,
        email="finance-saver@example.com",
    )

    response = client_of(saver, acme).patch(
        f"/api/tasknodes/{node.pk}/",
        {"inline_surface": {"python_tools": [{"python_tool": csv_parser.pk, "mode": ALLOW}]}},
        format="json",
    )

    allowed_tool = InlineSurfacePythonTool.objects.filter(python_tool=csv_parser)
    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert allowed_tool.exists()
    else:
        assert _refused_entities(response) == {("file", finance.pk, "finance")}
        assert not allowed_tool.exists()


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
    assert error_context(response.json())["has_hidden_denied_entities"] is True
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
    assert error_context(response.json())["has_hidden_denied_entities"] is True
    assert not agent.default_surfaces.exists()


@pytest.mark.django_db
def test_handing_a_surface_with_a_storage_tool_to_an_agent_needs_its_chats_file_actions(
    builder_client, acme, hr_folder, csv_parser
):
    agent = AgentDefinition.objects.create(org=acme, name="HR voice")
    hr_drive = Surface.objects.create(org=acme, name="HR drive", owner_agent=agent)
    SurfaceStorageItem.objects.create(surface=hr_drive, storage_file=hr_folder, can_view=ALLOW)
    office_tools = Surface.objects.create(org=acme, name="Office tools")
    SurfacePythonTool.objects.create(surface=office_tools, python_tool=csv_parser, mode=ALLOW)

    response = builder_client.patch(
        reverse("surface-detail", args=[office_tools.pk]), {"owner_agent": agent.pk}, format="json"
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["has_hidden_denied_entities"] is True
    office_tools.refresh_from_db()
    assert office_tools.owner_agent_id is None


@pytest.mark.django_db
@pytest.mark.parametrize("creator, refused", [("builder", True), ("keeper", False)])
def test_creating_a_surface_with_a_storage_tool_for_an_agent_needs_its_chats_file_actions(
    creator, refused, request, acme, hr_folder, csv_parser
):
    agent = AgentDefinition.objects.create(org=acme, name="HR voice")
    hr_drive = Surface.objects.create(org=acme, name="HR drive", owner_agent=agent)
    SurfaceStorageItem.objects.create(surface=hr_drive, storage_file=hr_folder, can_view=ALLOW)

    # Owned and without a default-surface row, the new surface reaches the agent's realtime
    # chat at once, where the parser would run with the chat's "hr/" row.
    response = client_of(request.getfixturevalue(creator), acme).post(
        reverse("surface-list"),
        {
            "name": "Office tools",
            "owner_agent": agent.pk,
            "python_tools": [{"python_tool": csv_parser.pk, "mode": ALLOW}],
        },
        format="json",
    )

    created = Surface.objects.filter(name="Office tools")
    if refused:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert error_context(response.json())["has_hidden_denied_entities"] is True
        assert not created.exists()
    else:
        assert response.status_code == status.HTTP_201_CREATED, response.content
        assert created.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("restorer, refused", [("builder", True), ("keeper", False)])
def test_restoring_a_surface_that_brings_a_storage_tool_back_to_a_node_needs_its_file_actions(
    restorer, refused, request, acme, hr_folder, csv_parser
):
    flow = Graph.objects.create(name="Office flow", org=acme)
    node = TaskNode.objects.create(graph=flow, node_name="Office assistant")
    office_tools = Surface.objects.create(org=acme, name="Office tools")
    SurfacePythonTool.objects.create(surface=office_tools, python_tool=csv_parser, mode=ALLOW)
    node.surface_list.set([office_tools])
    # Binned with its flow, the node keeps its link to the surface binned after it, and
    # its flow brings it back still listing that surface.
    move_to_recycle_bin(flow, None)
    move_to_recycle_bin(office_tools, None)
    RestoreService.restore(Graph.all_objects.get(pk=flow.pk))
    # Since then a holder of "hr/" gave the node View on it.
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=node),
        storage_file=hr_folder,
        can_view=ALLOW,
    )

    response = client_of(request.getfixturevalue(restorer), acme).post(
        reverse("surface-restore", args=[office_tools.pk])
    )

    if refused:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert error_context(response.json())["has_hidden_denied_entities"] is True
        assert not Surface.objects.filter(pk=office_tools.pk).exists()
    else:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert Surface.objects.filter(pk=office_tools.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("restorer, refused", [("builder", True), ("keeper", False)])
def test_restoring_a_surface_with_a_storage_tool_counts_a_node_in_the_bin_listing_it(
    restorer, refused, request, acme, hr_folder, csv_parser
):
    flow = Graph.objects.create(name="Office flow", org=acme)
    node = TaskNode.objects.create(graph=flow, node_name="Office assistant")
    office_tools = Surface.objects.create(org=acme, name="Office tools")
    SurfacePythonTool.objects.create(surface=office_tools, python_tool=csv_parser, mode=ALLOW)
    node.surface_list.set([office_tools])
    move_to_recycle_bin(flow, None)
    move_to_recycle_bin(office_tools, None)
    RestoreService.restore(Graph.all_objects.get(pk=flow.pk))
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=node),
        storage_file=hr_folder,
        can_view=ALLOW,
    )
    # The flow goes back to the bin: its restore is not file-checked, so the node would
    # come back running the parser with "hr/" if the surface's restore skipped it now.
    move_to_recycle_bin(flow, None)

    response = client_of(request.getfixturevalue(restorer), acme).post(
        reverse("surface-restore", args=[office_tools.pk])
    )

    if refused:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert error_context(response.json())["has_hidden_denied_entities"] is True
        assert not Surface.objects.filter(pk=office_tools.pk).exists()
    else:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert Surface.objects.filter(pk=office_tools.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("restorer, refused", [("builder", True), ("keeper", False)])
def test_restoring_a_version_that_allows_a_storage_tool_on_a_node_needs_its_file_actions(
    restorer, refused, request, acme, hr_folder, hr_assistant, csv_parser
):
    # The flow gives "hr/" View, so the node gets View on it from its own surface: a
    # restore changing the node is a save of it, judged on that.
    flow = hr_assistant.graph
    _flow_files_row(flow, hr_folder, Permission.READ)
    connection = InlineSurfacePythonTool.objects.create(
        inline_surface=hr_assistant.inline_surface, python_tool=csv_parser, mode=ALLOW
    )
    version = GraphVersioningService().save_version(graph=flow, name="with the parser")
    # Switched to deny since: the restore allows the tool on the node again.
    InlineSurfacePythonTool.objects.filter(pk=connection.pk).update(mode="deny")
    flow.refresh_from_db()

    response = client_of(request.getfixturevalue(restorer), acme).post(
        f"/api/graph-versions/{version.pk}/restore/",
        {"save_version": flow.save_version},
        format="json",
    )

    allowed = InlineSurfacePythonTool.objects.filter(
        inline_surface__task_node__graph=flow, python_tool=csv_parser, mode=ALLOW
    )
    if refused:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert error_codes(response.json()) == ["entity_permission_denied"]
        assert not allowed.exists()
    else:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert allowed.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("importer, reaches_hr", [("builder", False), ("keeper", True)])
def test_an_imported_node_allowing_a_storage_tool_gets_only_rows_its_importer_holds(
    importer, reaches_hr, request, acme, hr_folder, csv_parser
):
    # An export carries no file rows: an imported node gets rows only from a surface the
    # import reuses, and it reuses one only for an importer holding all of its rows.
    # An export needs a tool's description.
    PythonCodeTool.objects.filter(pk=csv_parser.pk).update(description="Parses CSV files")
    flow = Graph.objects.create(name="HR flow", org=acme)
    hr_drive = Surface.objects.create(org=acme, name="HR drive")
    SurfaceStorageItem.objects.create(surface=hr_drive, storage_file=hr_folder, can_view=ALLOW)
    node = TaskNode.objects.create(graph=flow, node_name="HR assistant")
    node.surface_list.set([hr_drive])
    InlineSurfacePythonTool.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=node),
        python_tool=csv_parser,
        mode=ALLOW,
    )
    exported = (
        ExportService(entity_registry)
        .export_entities(
            EntityType.GRAPH, [flow.pk], org_id=acme.pk, policy=UNRESTRICTED_EXPORT_POLICY
        )
        .data
    )

    response = client_of(request.getfixturevalue(importer), acme).post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=exported, filename="export.json")},
        format="multipart",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = TaskNode.objects.exclude(graph=flow).get()
    assert imported.inline_surface.python_tools.filter(
        mode=ALLOW, python_tool__use_storage=True
    ).exists()
    rows = SurfaceStorageItem.objects.filter(surface__in=imported.surface_list.all())
    assert rows.filter(storage_file=hr_folder).exists() is reaches_hr
