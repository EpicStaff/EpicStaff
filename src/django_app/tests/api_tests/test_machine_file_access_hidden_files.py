"""A file the reader cannot view reads as `storage_file: null` on every file access row.

The custom role "Flow builder" edits flows and surfaces and views every file except
"payroll.csv", which its own rule hides; "report.csv" it may view. Its path still shows
in `reference_names` (spec 6.4). Sending a hidden row back as it was read keeps it as
stored; a hidden id the row does not hold yet answers like a missing one. Exercised over
HTTP with the real services.
"""

import pytest
from agents.models.surface_models import (
    AgentInlineSurface,
    AgentInlineSurfaceStorageItem,
    InlineSurface,
    InlineSurfaceStorageItem,
    Surface,
    SurfaceStorageItem,
)
from django.urls import reverse
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph, PythonCode
from tables.models.graph_models import AgentNode, PythonNode, StartNode, TaskNode
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tests.entity_permission_fixtures import client_of, give_rule, make_role, store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

EVERY_ACTION = int(
    Permission.READ | Permission.CREATE | Permission.UPDATE | Permission.DELETE | Permission.USE
)
ALLOW, DENY, UNSET = "allow", "deny", "unset"
MISSING_FILE_ID = 999_999


@pytest.fixture
def files(acme):
    """("payroll.csv", "report.csv", "salaries.csv")."""
    return store(acme, "payroll.csv", "report.csv", "salaries.csv")


@pytest.fixture
def builder_client(django_user_model, acme, files):
    payroll, _, salaries = files
    role = make_role(
        acme,
        "Flow builder",
        **{
            ResourceType.FLOWS.value: EVERY_ACTION,
            ResourceType.SURFACES.value: EVERY_ACTION,
            ResourceType.FILES.value: int(Permission.READ),
        },
    )
    give_rule(role, payroll, 0)
    give_rule(role, salaries, 0)
    user = django_user_model.objects.create_user(
        email="flow-builder@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return client_of(user, acme)


@pytest.fixture
def flow(acme):
    graph = Graph.objects.create(name="Payroll flow", org=acme)
    StartNode.objects.create(graph=graph, variables={})
    return graph


@pytest.fixture
def code_node(flow, files):
    """A python node whose list views "payroll.csv" (hidden) and "report.csv"."""
    payroll, report, _ = files
    access_list = NodeStorageAccessList.objects.create()
    NodeStorageAccessItem.objects.create(
        access_list=access_list, storage_file=payroll, can_view=ALLOW, can_edit=DENY
    )
    NodeStorageAccessItem.objects.create(access_list=access_list, storage_file=report, can_view=ALLOW)
    return PythonNode.objects.create(
        graph=flow,
        node_name="code",
        python_code=PythonCode.objects.create(code="def main(): return 1", entrypoint="main"),
        storage_access_list=access_list,
    )


def _stored_rows(node):
    return sorted(
        node.storage_access_list.storage_items.values_list(
            "storage_file__path", "can_list", "can_view", "can_edit", "can_delete"
        )
    )


def _shown(rows):
    """Each row as (storage_file, the path it names, can_view), by path."""
    return sorted(
        (
            (row["storage_file"], row["reference_names"]["storage_file"], row["can_view"])
            for row in rows
        ),
        key=lambda row: row[1],
    )


@pytest.mark.django_db
def test_a_node_list_shows_a_hidden_file_as_null_with_its_path(builder_client, code_node, files):
    _, report, _ = files

    response = builder_client.get(f"/api/pythonnodes/{code_node.pk}/")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _shown(response.data["storage_access_list"]) == [
        (None, "payroll.csv", ALLOW),
        (report.pk, "report.csv", ALLOW),
    ]


@pytest.mark.django_db
def test_surface_rows_show_a_hidden_file_as_null(builder_client, acme, flow, files):
    payroll, _, _ = files
    shared = Surface.objects.create(org=acme, name="Payroll drive")
    SurfaceStorageItem.objects.create(surface=shared, storage_file=payroll, can_view=ALLOW)
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=node),
        storage_file=payroll,
        can_view=ALLOW,
    )

    surface_rows = builder_client.get(reverse("surface-detail", args=[shared.pk])).data[
        "storage_items"
    ]
    inline_rows = builder_client.get(f"/api/tasknodes/{node.pk}/").data["inline_surface"][
        "storage_items"
    ]

    assert _shown(surface_rows) == [(None, "payroll.csv", ALLOW)]
    assert _shown(inline_rows) == [(None, "payroll.csv", ALLOW)]


@pytest.mark.django_db
def test_combining_surfaces_shows_a_hidden_file_as_null(builder_client, acme, files):
    payroll, report, _ = files
    shared = Surface.objects.create(org=acme, name="Payroll drive")
    SurfaceStorageItem.objects.create(surface=shared, storage_file=payroll, can_view=ALLOW)
    SurfaceStorageItem.objects.create(surface=shared, storage_file=report, can_view=ALLOW)

    response = builder_client.post(
        reverse("surface-combine"), {"surface_ids": [shared.pk]}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    shown_files = [row["storage_file"] for row in response.data["storage_items"]]
    assert sorted(shown_files, key=lambda file_id: file_id or 0) == [None, report.pk]


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["tasknodes", "agentnodes"])
def test_a_nodes_combined_surface_shows_a_hidden_file_as_null(
    route, builder_client, acme, flow, files
):
    payroll, report, _ = files
    shared = Surface.objects.create(org=acme, name="Payroll drive")
    SurfaceStorageItem.objects.create(surface=shared, storage_file=payroll, can_view=ALLOW)
    if route == "tasknodes":
        node = TaskNode.objects.create(graph=flow, node_name="summarize")
        InlineSurfaceStorageItem.objects.create(
            inline_surface=InlineSurface.objects.create(task_node=node),
            storage_file=report,
            can_view=ALLOW,
        )
    else:
        node = AgentNode.objects.create(graph=flow, node_name="summarize")
        AgentInlineSurfaceStorageItem.objects.create(
            agent_inline_surface=AgentInlineSurface.objects.create(agent_node=node),
            storage_file=report,
            can_view=ALLOW,
        )
    node.surface_list.set([shared])

    response = builder_client.get(f"/api/{route}/{node.pk}/combine/")

    assert response.status_code == status.HTTP_200_OK, response.content
    shown_files = [row["storage_file"] for row in response.data["storage_items"]]
    assert sorted(shown_files, key=lambda file_id: file_id or 0) == [None, report.pk]


@pytest.mark.django_db
def test_a_version_preview_shows_a_hidden_file_as_null(builder_client, flow, code_node, files):
    _, report, _ = files
    version = GraphVersioningService().save_version(graph=flow, name="with files")

    response = builder_client.get(reverse("graph-versions-preview", args=[version.pk]))

    assert response.status_code == status.HTTP_200_OK, response.content
    (node,) = [
        node for node in response.data["snapshot"]["nodes"] if node["node_type"] == "PythonNode"
    ]
    shown_files = [row["storage_file"] for row in node["storage_access_list"]]
    assert sorted(shown_files, key=lambda file_id: file_id or 0) == [None, report.pk]


@pytest.mark.django_db
def test_sending_a_hidden_row_back_as_null_keeps_it_as_stored(builder_client, code_node, files):
    _, report, _ = files

    response = builder_client.patch(
        f"/api/pythonnodes/{code_node.pk}/",
        {
            "storage_access_list": [
                # Read as null; the flags sent do not change a row the caller cannot view.
                {"storage_file": None, "can_view": UNSET, "can_edit": ALLOW},
                {"storage_file": report.pk, "can_view": ALLOW, "can_list": ALLOW},
            ]
        },
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    code_node.refresh_from_db()
    assert _stored_rows(code_node) == [
        ("payroll.csv", UNSET, ALLOW, DENY, UNSET),
        ("report.csv", ALLOW, ALLOW, UNSET, UNSET),
    ]


@pytest.mark.django_db
def test_leaving_a_hidden_row_out_keeps_it(builder_client, code_node, files):
    _, report, _ = files

    response = builder_client.patch(
        f"/api/pythonnodes/{code_node.pk}/",
        {"storage_access_list": [{"storage_file": report.pk, "can_view": ALLOW}]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    code_node.refresh_from_db()
    assert [path for path, *_ in _stored_rows(code_node)] == ["payroll.csv", "report.csv"]


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["tasknodes", "agentnodes"])
def test_an_own_surface_saved_without_its_rows_keeps_the_hidden_ones(
    route, builder_client, flow, files
):
    payroll, report, _ = files
    if route == "tasknodes":
        node = TaskNode.objects.create(graph=flow, node_name="summarize")
        own_surface = {"inline_surface": InlineSurface.objects.create(task_node=node)}
        item_model = InlineSurfaceStorageItem
    else:
        node = AgentNode.objects.create(graph=flow, node_name="summarize")
        own_surface = {"agent_inline_surface": AgentInlineSurface.objects.create(agent_node=node)}
        item_model = AgentInlineSurfaceStorageItem
    for storage_file in (payroll, report):
        item_model.objects.create(**own_surface, storage_file=storage_file, can_view=ALLOW)

    # Only someone who may view a row's file removes it.
    response = builder_client.patch(
        f"/api/{route}/{node.pk}/",
        {"inline_surface": {"instructions": "Summarize the report."}},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert item_model.objects.filter(
        **own_surface, storage_file=payroll, can_view=ALLOW
    ).exists()


@pytest.mark.django_db
def test_a_new_hidden_file_answers_like_a_missing_one(builder_client, code_node, files):
    _, _, salaries = files

    def add(file_id):
        response = builder_client.patch(
            f"/api/pythonnodes/{code_node.pk}/",
            {"storage_access_list": [{"storage_file": file_id, "can_view": ALLOW}]},
            format="json",
        )
        code_node.refresh_from_db()
        return response.status_code, _stored_rows(code_node)

    assert add(salaries.pk) == add(MISSING_FILE_ID)
    assert "salaries.csv" not in [path for path, *_ in _stored_rows(code_node)]
