"""A file the reader cannot view reads as `storage_file: null` on every surface row.

The custom role "Flow builder" edits flows and surfaces and views every file except
"payroll.csv", which its own rule hides; "report.csv" it may view. Its path still shows
in `reference_names` (spec 6.4). Saving a node's own surface without its rows keeps the
hidden ones. Exercised over HTTP with the real services. Rows and picks of Flow files are
pinned by `test_flow_files_save.py` and `test_flow_file_picks.py`.
"""

import pytest
from agents.models import AgentDefinition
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

from rbac.models import OrganizationUser, Role
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph
from tables.models.graph_models import AgentNode, StartNode, TaskNode
from tests.entity_permission_fixtures import client_of, give_rule, make_role, store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

EVERY_ACTION = int(
    Permission.READ | Permission.CREATE | Permission.UPDATE | Permission.DELETE | Permission.USE
)
ALLOW = "allow"
DENY = "deny"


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
@pytest.mark.parametrize("folder_hidden", [True, False], ids=["hidden-folder-row", "control"])
def test_a_combined_item_a_hidden_row_changes_is_told_as_affected_without_naming_it(
    builder_client, acme, folder_hidden
):
    # "Quarter" allows View on "vault/q1.csv", a file the builder may view; "Vault" denies
    # View on "vault/", which their own rule hides (hidden-folder-row) or not (control).
    # Merged, the deny closes q1.csv; by the rows the builder can view alone, it is open.
    vault, q1 = store(acme, "vault/", "vault/q1.csv")
    if folder_hidden:
        role = Role.objects.get(org=acme, name="Flow builder")
        give_rule(role, vault, 0)
        give_rule(role, q1, Permission.READ)
    quarter = Surface.objects.create(org=acme, name="Quarter")
    SurfaceStorageItem.objects.create(surface=quarter, storage_file=q1, can_view=ALLOW)
    closing = Surface.objects.create(org=acme, name="Vault")
    SurfaceStorageItem.objects.create(surface=closing, storage_file=vault, can_view=DENY)

    response = builder_client.post(
        reverse("surface-combine"), {"surface_ids": [quarter.pk, closing.pk]}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    items = response.json()["storage_items"]
    (q1_item,) = [item for item in items if item["storage_file"] == q1.pk]
    assert q1_item["can_view"] == DENY
    assert q1_item["affected_by_hidden"] is folder_hidden
    if folder_hidden:
        assert vault.pk not in [item["storage_file"] for item in items]
        assert '"vault' not in response.content.decode()


@pytest.mark.django_db
def test_a_nodes_combined_view_counts_a_hidden_surface_without_naming_it(
    builder_client, acme, flow, files
):
    # The builder views no agent, so "Clerk files", owned by the agent Clerk, is hidden from
    # them. It denies View on "report.csv", which the shown "Reports" allows, and allows View
    # on "extra.txt", which no shown surface names.
    _, report, _ = files
    (extra,) = store(acme, "extra.txt")
    shown = Surface.objects.create(org=acme, name="Reports")
    SurfaceStorageItem.objects.create(surface=shown, storage_file=report, can_view=ALLOW)
    hidden = Surface.objects.create(
        org=acme, name="Clerk files", owner_agent=AgentDefinition.objects.create(org=acme, name="Clerk")
    )
    SurfaceStorageItem.objects.create(surface=hidden, storage_file=report, can_view=DENY)
    SurfaceStorageItem.objects.create(surface=hidden, storage_file=extra, can_view=ALLOW)
    node = AgentNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([shown, hidden])

    response = builder_client.get(f"/api/agentnodes/{node.pk}/combine/")

    assert response.status_code == status.HTTP_200_OK, response.content
    (item,) = response.json()["storage_items"]
    assert (item["storage_file"], item["can_view"], item["affected_by_hidden"]) == (
        report.pk,
        DENY,
        True,
    )
    assert "Clerk files" not in response.content.decode()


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
