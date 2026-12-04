"""GET /api/graphs/{id}/storage-access-summary/: the files a flow's nodes may act on.

The custom role "Reader" may View flows and files by default; an own rule with no actions
hides the file "payroll.csv" and the flow "Payroll". A hidden file keeps its path (names
of referenced items are shown) and loses its id; a hidden flow answers like a missing one.
"""

from types import SimpleNamespace

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from agents.models import (
    AgentDefinition,
    AgentInlineSurface,
    AgentInlineSurfaceStorageItem,
    InlineSurface,
    InlineSurfaceStorageItem,
    Surface,
    SurfaceStorageItem,
)
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import (
    AgentNode,
    ClassificationDecisionTableNode,
    FileExtractorNode,
    Graph,
    NodeStorageAccessItem,
    NodeStorageAccessList,
    PythonCode,
    PythonNode,
    TaskNode,
)
from tests.entity_permission_fixtures import client_of, give_rule, make_role, store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

MISSING_ID = 999_999


def _url(flow_id):
    return f"/api/graphs/{flow_id}/storage-access-summary/"


def _access_list(rows):
    """A file access list of `{storage_file: flags}` rows."""
    access_list = NodeStorageAccessList.objects.create()
    for storage_file, flags in rows.items():
        NodeStorageAccessItem.objects.create(
            access_list=access_list, storage_file=storage_file, **flags
        )
    return access_list


def _python_node(flow, name, rows):
    return PythonNode.objects.create(
        graph=flow,
        node_name=name,
        python_code=PythonCode.objects.create(code="def main(): pass"),
        storage_access_list=_access_list(rows),
    )


@pytest.fixture
def files(acme):
    report, data, payroll, notes = store(acme, "report.csv", "data/", "payroll.csv", "notes.txt")
    return SimpleNamespace(report=report, data=data, payroll=payroll, notes=notes)


def _reader(django_user_model, acme, files, *, email, resource_types):
    role = make_role(
        acme, f"Reader {email}", **{resource_type.value: int(Permission.READ) for resource_type in resource_types}
    )
    give_rule(role, files.payroll, 0)
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    client = client_of(user, acme)
    client.role = role
    return client


@pytest.fixture
def reader_client(django_user_model, acme, files):
    return _reader(
        django_user_model,
        acme,
        files,
        email="reader@example.com",
        resource_types=(ResourceType.FLOWS, ResourceType.FILES, ResourceType.SURFACES, ResourceType.AGENTS),
    )


def test_summary_lists_every_file_with_its_nodes_and_actions(reader_client, acme, files):
    flow = Graph.objects.create(name="Reports", org=acme)
    parse = _python_node(
        flow,
        "parse",
        {
            files.report: {"can_view": "allow", "can_edit": "allow"},
            files.data: {"can_list": "allow", "can_delete": "deny"},
        },
    )
    # Each code slot is its own machine: the post slot's deny does not take the pre slot's allow.
    classify = ClassificationDecisionTableNode.objects.create(
        graph=flow,
        node_name="classify",
        pre_storage_access_list=_access_list({files.report: {"can_delete": "allow"}}),
        post_storage_access_list=_access_list({files.report: {"can_delete": "deny"}}),
    )
    # A listed surface and the node's own surface are one machine: the deny wins.
    accountant = AgentNode.objects.create(graph=flow, node_name="Accountant")
    shared = Surface.objects.create(org=acme, name="Shared files")
    SurfaceStorageItem.objects.create(
        surface=shared, storage_file=files.report, can_view="allow", can_edit="allow"
    )
    accountant.surface_list.set([shared])
    AgentInlineSurfaceStorageItem.objects.create(
        agent_inline_surface=AgentInlineSurface.objects.create(agent_node=accountant),
        storage_file=files.report,
        can_edit="deny",
    )
    writer = TaskNode.objects.create(graph=flow, node_name="Writer")
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=writer),
        storage_file=files.payroll,
        can_view="allow",
    )
    # Nothing allowed, or a binned node: not listed.
    FileExtractorNode.objects.create(
        graph=flow,
        node_name="extract",
        storage_access_list=_access_list({files.notes: {"can_view": "deny"}}),
    )
    binned = _python_node(flow, "binned", {files.report: {"can_delete": "allow"}})
    PythonNode.objects.filter(pk=binned.pk).update(active=False, soft_deleted_at=timezone.now())

    response = reader_client.get(_url(flow.id))

    assert response.status_code == 200, response.content
    assert response.json() == [
        {
            "storage_file": files.data.id,
            "path": "data/",
            "item_type": "folder",
            "nodes": [
                {"node_type": "PythonNode", "node_id": parse.id, "node_name": "parse", "actions": ["list"]},
            ],
        },
        {
            # Hidden from the caller: named by its path, without its id.
            "storage_file": None,
            "path": "payroll.csv",
            "item_type": "file",
            "nodes": [
                {"node_type": "TaskNode", "node_id": writer.id, "node_name": "Writer", "actions": ["view"]},
            ],
        },
        {
            "storage_file": files.report.id,
            "path": "report.csv",
            "item_type": "file",
            "nodes": [
                {"node_type": "AgentNode", "node_id": accountant.id, "node_name": "Accountant", "actions": ["view"]},
                {
                    "node_type": "ClassificationDecisionTableNode",
                    "node_id": classify.id,
                    "node_name": "classify",
                    "actions": ["delete"],
                },
                {"node_type": "PythonNode", "node_id": parse.id, "node_name": "parse", "actions": ["view", "edit"]},
            ],
        },
    ]


@pytest.mark.parametrize("flow_of", ["hidden", "other organization"])
def test_a_hidden_or_foreign_flow_answers_like_a_missing_one(reader_client, acme, beta, files, flow_of):
    if flow_of == "hidden":
        flow = Graph.objects.create(name="Payroll", org=acme)
        give_rule(reader_client.role, flow, 0)
    else:
        flow = Graph.objects.create(name="Payroll", org=beta)
    _python_node(flow, "parse", {files.report: {"can_view": "allow"}})

    refused = reader_client.get(_url(flow.id))
    missing = reader_client.get(_url(MISSING_ID))

    assert refused.status_code == missing.status_code == 404
    assert refused.json() == missing.json()


def test_the_query_count_does_not_grow_with_the_nodes(reader_client, acme, files):
    flow = Graph.objects.create(name="Reports", org=acme)
    _python_node(flow, "first", {files.report: {"can_view": "allow"}})
    with CaptureQueriesContext(connection) as one_node:
        reader_client.get(_url(flow.id))
    for index in range(3):
        _python_node(flow, f"more-{index}", {files.data: {"can_list": "allow"}, files.notes: {"can_view": "allow"}})

    with CaptureQueriesContext(connection) as four_nodes:
        response = reader_client.get(_url(flow.id))

    assert len(response.json()) == 3
    assert len(four_nodes) == len(one_node)


def test_a_folder_deny_of_one_surface_takes_the_file_allow_of_another(reader_client, acme):
    payroll, q1 = store(acme, "payroll/", "payroll/q1.csv")
    flow = Graph.objects.create(name="Reports", org=acme)
    accountant = AgentNode.objects.create(graph=flow, node_name="Accountant")
    shared = Surface.objects.create(org=acme, name="Quarterly files")
    SurfaceStorageItem.objects.create(surface=shared, storage_file=q1, can_view="allow")
    accountant.surface_list.set([shared])
    AgentInlineSurfaceStorageItem.objects.create(
        agent_inline_surface=AgentInlineSurface.objects.create(agent_node=accountant),
        storage_file=payroll,
        can_view="deny",
    )

    response = reader_client.get(_url(flow.id))

    assert response.status_code == 200, response.content
    assert response.json() == []


def test_a_file_deny_under_a_folder_allow_leaves_only_the_folder(reader_client, acme):
    data, secret = store(acme, "data/", "data/secret.csv")
    flow = Graph.objects.create(name="Reports", org=acme)
    parse = _python_node(
        flow,
        "parse",
        {data: {"can_view": "allow"}, secret: {"can_view": "deny", "can_edit": "allow"}},
    )

    response = reader_client.get(_url(flow.id))

    assert response.status_code == 200, response.content
    node = {"node_type": "PythonNode", "node_id": parse.id, "node_name": "parse"}
    assert response.json() == [
        {"storage_file": data.id, "path": "data/", "item_type": "folder", "nodes": [{**node, "actions": ["view"]}]},
        # Edit is still allowed on the file itself; view is denied under the allowed folder.
        {
            "storage_file": secret.id,
            "path": "data/secret.csv",
            "item_type": "file",
            "nodes": [{**node, "actions": ["edit"]}],
        },
    ]



@pytest.mark.parametrize(
    ("resource_types", "shown"),
    [
        pytest.param(
            (ResourceType.FLOWS, ResourceType.FILES, ResourceType.AGENTS),
            [("report.csv", "parse", ["view"])],
            id="without-surfaces-read",
        ),
        pytest.param(
            (ResourceType.FLOWS, ResourceType.FILES, ResourceType.SURFACES),
            [
                ("data/", "Accountant", ["list"]),
                ("report.csv", "Accountant", ["edit"]),
                ("report.csv", "parse", ["view"]),
            ],
            id="not-viewing-the-owner-agent",
        ),
    ],
)
def test_surface_rows_the_reader_may_not_see_are_left_out(
    django_user_model, acme, files, resource_types, shown
):
    flow = Graph.objects.create(name="Reports", org=acme)
    _python_node(flow, "parse", {files.report: {"can_view": "allow"}})
    accountant = AgentNode.objects.create(graph=flow, node_name="Accountant")
    clerk = AgentDefinition.objects.create(org=acme, name="Clerk")
    owned = Surface.objects.create(org=acme, name="Clerk files", owner_agent=clerk)
    SurfaceStorageItem.objects.create(surface=owned, storage_file=files.notes, can_view="allow")
    shared = Surface.objects.create(org=acme, name="Shared files")
    SurfaceStorageItem.objects.create(surface=shared, storage_file=files.data, can_list="allow")
    accountant.surface_list.set([owned, shared])
    AgentInlineSurfaceStorageItem.objects.create(
        agent_inline_surface=AgentInlineSurface.objects.create(agent_node=accountant),
        storage_file=files.report,
        can_edit="allow",
    )
    client = _reader(
        django_user_model, acme, files, email="limited@example.com", resource_types=resource_types
    )

    response = client.get(_url(flow.id))

    assert response.status_code == 200, response.content
    assert [
        (entry["path"], node["node_name"], node["actions"])
        for entry in response.json()
        for node in entry["nodes"]
    ] == shown


def test_a_hidden_surfaces_deny_still_takes_an_action_from_what_is_shown(
    django_user_model, acme, files
):
    # The reader cannot view the agent "Clerk": its surface's row is not shown, yet its deny
    # still holds, so the summary never shows edit on "data/q1.csv".
    (q1,) = store(acme, "data/q1.csv")
    flow = Graph.objects.create(name="Reports", org=acme)
    accountant = AgentNode.objects.create(graph=flow, node_name="Accountant")
    shared = Surface.objects.create(org=acme, name="Shared files")
    SurfaceStorageItem.objects.create(surface=shared, storage_file=files.data, can_edit="allow")
    clerk = AgentDefinition.objects.create(org=acme, name="Clerk")
    locked = Surface.objects.create(org=acme, name="Clerk lock", owner_agent=clerk)
    SurfaceStorageItem.objects.create(surface=locked, storage_file=q1, can_edit="deny")
    accountant.surface_list.set([shared, locked])
    AgentInlineSurfaceStorageItem.objects.create(
        agent_inline_surface=AgentInlineSurface.objects.create(agent_node=accountant),
        storage_file=q1,
        can_view="allow",
    )
    client = _reader(
        django_user_model,
        acme,
        files,
        email="no-clerk@example.com",
        resource_types=(ResourceType.FLOWS, ResourceType.FILES, ResourceType.SURFACES),
    )

    response = client.get(_url(flow.id))

    assert response.status_code == 200, response.content
    assert [
        (entry["path"], node["node_name"], node["actions"])
        for entry in response.json()
        for node in entry["nodes"]
    ] == [("data/", "Accountant", ["edit"]), ("data/q1.csv", "Accountant", ["view"])]
