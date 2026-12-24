"""GET /graph-versions/<id>/preview/ — the read-only view of what a restore would apply."""

from datetime import UTC, datetime

import pytest
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from rbac.authorship import record_last_edit, represent_authorship_time
from rbac.governance.memberships import MembershipManagementService
from rbac.identity.api_keys.principals import SystemServicePrincipal
from rbac.models import OrganizationUser, Role, RolePermission
from rbac.models.enums import BuiltInRole, Permission, ResourceType
from tables.graph_versioning.services import GraphVersioningService
from tables.models import GraphVersion, KeyValueNode, KeyValueTable, PythonCode, PythonNode, Secret
from tables.models.graph_models import Edge, Graph, SubGraphNode
from tables.services.secrets import secret_service
from tests.api_tests.graph_version_api_fixtures import *  # noqa: F401,F403
from tests.api_tests.graph_version_api_fixtures import save_version
from tests.human_approval_helpers import add_human_node, flow_with_start, org_client
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


def _preview(*, client, version_id):
    return client.get(reverse("graph-versions-preview", args=[version_id]))


def _graph_with_python_nodes(*, org, name, node_count):
    graph = Graph.objects.create(name=name, org=org)
    for index in range(node_count):
        PythonNode.objects.create(
            graph=graph,
            node_name=f"Python-Node #{index + 1}",
            python_code=PythonCode.objects.create(code="def main():\n    return 1\n"),
        )
    return graph


@pytest.mark.django_db
def test_preview_returns_the_snapshot_and_secret_declaration(
    client, graph_with_declared_secret
):
    graph, _ = graph_with_declared_secret
    version_id = save_version(client=client, graph=graph)

    response = _preview(client=client, version_id=version_id)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["warnings"] == []
    snapshot = response.data["snapshot"]
    assert len(snapshot["nodes"]) == 1
    node_id = str(snapshot["nodes"][0]["id"])
    assert snapshot["secret_declarations"]["nodes"][node_id]["python_code"] == [
        "STRIPE_KEY"
    ]


@pytest.mark.django_db
def test_preview_snapshot_omits_the_recorded_raw_authorship(client, graph_with_declared_secret):
    """The raw user ids recorded in the snapshot are only returned as resolved user
    summaries in `node_authorship`, never inside `snapshot` itself."""
    graph, _ = graph_with_declared_secret
    node = graph.python_node_list.get()
    record_last_edit(node, SystemServicePrincipal())
    version_id = save_version(client=client, graph=graph)

    response = _preview(client=client, version_id=version_id)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert "node_authorship" not in response.data["snapshot"]
    assert "node_last_edit" not in response.data["snapshot"]
    # Positive control: both are recorded, so their absence above is the omission.
    stored_snapshot = GraphVersion.objects.get(pk=version_id).snapshot
    assert set(stored_snapshot["node_authorship"]) == {str(node.id)}
    assert set(stored_snapshot["node_last_edit"]) == {str(node.id)}


@pytest.mark.django_db
def test_preview_never_persists_a_graph_or_python_node(
    client, graph_with_declared_secret
):
    """The entire point of /preview/: repeated calls must not create or consume
    any Graph/PythonNode/PythonCode row — unlike create-graph, which does."""
    graph, _ = graph_with_declared_secret
    version_id = save_version(client=client, graph=graph)

    graphs_before = Graph.objects.count()
    nodes_before = PythonNode.objects.count()
    codes_before = PythonCode.objects.count()

    for _ in range(3):
        response = _preview(client=client, version_id=version_id)
        assert response.status_code == status.HTTP_200_OK, response.content

    assert Graph.objects.count() == graphs_before
    assert PythonNode.objects.count() == nodes_before
    assert PythonCode.objects.count() == codes_before


@pytest.mark.django_db
def test_preview_of_another_orgs_version_returns_404(
    client_as, admin_acme, acme, beta
):
    acme_version = GraphVersioningService().save_version(
        _graph_with_python_nodes(org=acme, name="acme-flow", node_count=1), name="acme"
    )
    beta_version = GraphVersioningService().save_version(
        _graph_with_python_nodes(org=beta, name="beta-flow", node_count=1), name="beta"
    )
    acme_client = client_as(admin_acme)
    acme_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    own_response = _preview(client=acme_client, version_id=acme_version.id)
    foreign_response = _preview(client=acme_client, version_id=beta_version.id)

    # Positive control: the same caller can preview its own org's version, so the
    # 404 below is the org filter and not a broken client.
    assert own_response.status_code == status.HTTP_200_OK, own_response.content
    assert foreign_response.status_code == status.HTTP_404_NOT_FOUND
    assert "snapshot" not in foreign_response.json()


@pytest.mark.django_db
def test_preview_without_flows_read_permission_returns_403(
    django_user_model, org, graph_with_declared_secret
):
    graph, _ = graph_with_declared_secret
    version = GraphVersioningService().save_version(graph, name="v1")
    role = Role.objects.create(name="role-no-flows", org=org, is_built_in=False)
    RolePermission.objects.create(
        role=role,
        resource_type=ResourceType.SECRETS.value,
        permissions=int(Permission.READ),
    )
    user = django_user_model.objects.create_user(
        email="no-flows-preview@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    no_flows_client = APIClient()
    no_flows_client.force_authenticate(user=user)
    no_flows_client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))

    response = _preview(client=no_flows_client, version_id=version.id)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert "snapshot" not in response.json()


@pytest.mark.django_db
def test_preview_nulls_the_reference_to_a_deleted_subflow_and_warns(client, org):
    """A missing dependency does not drop the node: its FK is nulled and reported,
    exactly as restore does."""
    subflow = Graph.objects.create(name="subflow", org=org)
    graph = Graph.objects.create(name="parent-flow", org=org)
    subgraph_node = SubGraphNode.objects.create(
        graph=graph, node_name="Subflow #1", subgraph=subflow
    )
    version_id = save_version(client=client, graph=graph)
    subflow_id = subflow.id
    subflow.delete()

    response = _preview(client=client, version_id=version_id)

    assert response.status_code == status.HTTP_200_OK, response.content
    [node] = response.data["snapshot"]["nodes"]
    assert node["id"] == subgraph_node.id
    assert node["subgraph"] is None
    [warning] = response.data["warnings"]
    assert warning["type"] == "fk_nulled"
    assert warning["missing_id"] == subflow_id


@pytest.mark.django_db
def test_preview_converts_a_legacy_snapshot_and_drops_unsupported_nodes_and_their_edges(
    client, org
):
    """A version saved before IMPORT_VERSION 3: the v2->v3 conversion strips
    PythonNode.stream_config, and a node type that no longer exists is removed
    together with every edge pointing at it."""
    graph = _graph_with_python_nodes(org=org, name="legacy-flow", node_count=1)
    python_node = graph.python_node_list.get()
    Edge.objects.create(graph=graph, start_node_id=python_node.id, end_node_id=python_node.id)
    version = GraphVersioningService().save_version(graph, name="legacy")

    legacy_snapshot = version.snapshot
    legacy_snapshot["version"] = 2
    [python_node_entry] = legacy_snapshot["nodes"]
    python_node_entry["stream_config"] = {"enabled": True}
    crew_node_id = python_node.id + 1000
    legacy_snapshot["nodes"].append(
        {"id": crew_node_id, "node_type": "CrewNode", "node_name": "Crew Node #1", "crew": 1}
    )
    legacy_snapshot["edge_list"].append(
        {"start_node_id": python_node.id, "end_node_id": crew_node_id}
    )
    GraphVersion.objects.filter(pk=version.pk).update(snapshot=legacy_snapshot)

    response = _preview(client=client, version_id=version.id)

    assert response.status_code == status.HTTP_200_OK, response.content
    snapshot = response.data["snapshot"]
    assert [node["id"] for node in snapshot["nodes"]] == [python_node.id]
    assert "stream_config" not in snapshot["nodes"][0]
    assert [(edge["start_node_id"], edge["end_node_id"]) for edge in snapshot["edge_list"]] == [
        (python_node.id, python_node.id)
    ]
    assert sorted(warning["type"] for warning in response.data["warnings"]) == [
        "edge_dropped",
        "node_type_unsupported",
    ]


@pytest.mark.django_db
def test_preview_nulls_plaintext_credentials_in_graph_metadata_of_an_old_snapshot(
    client, org
):
    """Snapshots saved before the secret FKs landed can hold a Telegram bot key (and other
    credentials) in plaintext inside the graph-level metadata; preview must never return them."""
    graph = _graph_with_python_nodes(org=org, name="old-telegram-flow", node_count=1)
    version = GraphVersioningService().save_version(graph, name="old")

    old_snapshot = version.snapshot
    old_snapshot["metadata"] = {
        "nodes": [
            {
                "id": "telegram-node-uuid",
                "type": "telegram-trigger",
                "position": {"x": 10, "y": 20},
                "data": {"telegram_bot_api_key": "123456:PLAINTEXT-BOT-KEY", "fields": {}},
            },
            {
                "id": "llm-node-uuid",
                "type": "llm",
                "data": {"llm_config": {"api_key": "sk-PLAINTEXT-LLM-KEY", "model": "gpt"}},
            },
        ],
    }
    GraphVersion.objects.filter(pk=version.pk).update(snapshot=old_snapshot)

    response = _preview(client=client, version_id=version.id)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert "PLAINTEXT" not in response.content.decode()
    telegram_node, llm_node = response.data["snapshot"]["metadata"]["nodes"]
    assert telegram_node["data"]["telegram_bot_api_key"] is None
    assert telegram_node["position"] == {"x": 10, "y": 20}
    assert llm_node["data"]["llm_config"] == {"api_key": None, "model": "gpt"}


@pytest.mark.django_db
def test_viewer_can_preview_but_not_restore(
    django_user_model, org, graph_with_declared_secret
):
    graph, _ = graph_with_declared_secret
    version = GraphVersioningService().save_version(graph, name="v1")
    graph.refresh_from_db()
    save_version_before = graph.save_version
    viewer_role = Role.objects.get(
        name=BuiltInRole.VIEWER, is_built_in=True, org__isnull=True
    )
    user = django_user_model.objects.create_user(
        email="viewer-preview@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=viewer_role)
    viewer = APIClient()
    viewer.force_authenticate(user=user)
    viewer.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))

    preview_response = _preview(client=viewer, version_id=version.id)
    restore_response = viewer.post(
        reverse("graph-versions-restore", args=[version.id]),
        {"save_version": graph.save_version},
        format="json",
    )

    assert preview_response.status_code == status.HTTP_200_OK, preview_response.content
    assert restore_response.status_code == status.HTTP_403_FORBIDDEN
    graph.refresh_from_db()
    assert graph.save_version == save_version_before


@pytest.mark.django_db
def test_preview_resolves_declared_secrets_and_reports_a_deleted_one(client, org):
    graph = Graph.objects.create(name="flow-with-two-secrets", org=org)
    kept = secret_service.create(text="sk-kept", org=org, name="STRIPE_KEY")
    deleted = secret_service.create(text="sk-gone", org=org, name="GONE_KEY")
    python_code = PythonCode.objects.create(code="def main():\n    return 1\n")
    python_code.secrets.set([kept, deleted])
    node = PythonNode.objects.create(graph=graph, node_name="Python-Node #1", python_code=python_code)
    version_id = save_version(client=client, graph=graph)
    deleted.delete()
    Secret.all_objects.get(pk=deleted.pk).purge()  # deleting only moves it to the recycle bin

    response = _preview(client=client, version_id=version_id)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["resolved_secrets"] == {"STRIPE_KEY": kept.id}
    [warning] = response.data["warnings"]
    assert warning["type"] == "secret_declaration_dropped"
    assert warning["node_id"] == node.id
    assert warning["field"] == "python_code"
    assert warning["missing_name"] == "GONE_KEY"


def _acme_flow_declaring(*, acme, secret_name):
    graph = Graph.objects.create(name="acme-flow-with-secret", org=acme)
    secret = secret_service.create(text="sk-acme", org=acme, name=secret_name)
    python_code = PythonCode.objects.create(code="def main():\n    return 1\n")
    python_code.secrets.set([secret])
    PythonNode.objects.create(graph=graph, node_name="Python-Node #1", python_code=python_code)
    return graph, secret


@pytest.mark.django_db
@pytest.mark.parametrize("caller", ["member_only", "viewer_only"])
def test_a_caller_without_secrets_read_gets_the_resolved_secrets(
    request, client_as, acme, admin_acme, caller
):
    """A restore re-links by name with no secrets permission, so the preview reports the
    same to every caller who may read the flow."""
    graph, secret = _acme_flow_declaring(acme=acme, secret_name="STRIPE_KEY")
    version = GraphVersioningService().save_version(graph, name="v1")
    caller_client = client_as(request.getfixturevalue(caller))
    caller_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    secrets_response = caller_client.get("/api/secrets/")
    response = _preview(client=caller_client, version_id=version.id)

    # Positive control: this caller really cannot list secrets.
    assert secrets_response.status_code == status.HTTP_403_FORBIDDEN
    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["resolved_secrets"] == {"STRIPE_KEY": secret.id}
    assert response.data["warnings"] == []


@pytest.mark.django_db
def test_preview_counts_a_name_that_exists_only_in_another_org_as_missing(
    client_as, admin_acme, acme, beta
):
    graph, secret = _acme_flow_declaring(acme=acme, secret_name="SHARED_NAME")
    version = GraphVersioningService().save_version(graph, name="v1")
    secret.delete()
    type(secret).all_objects.get(pk=secret.pk).purge()
    secret_service.create(text="sk-beta", org=beta, name="SHARED_NAME")
    acme_client = client_as(admin_acme)
    acme_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = _preview(client=acme_client, version_id=version.id)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["resolved_secrets"] == {}
    assert [warning["missing_name"] for warning in response.data["warnings"]] == [
        "SHARED_NAME"
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("caller", "sees_emails"),
    [
        pytest.param("admin_acme", True, id="with-member-view"),
        pytest.param("viewer_only", False, id="without-member-view"),
    ],
)
def test_preview_shows_approver_emails_only_to_a_caller_who_may_view_members(
    request, acme, admin_acme, member_only, caller, sees_emails
):
    """The stored snapshot keeps the emails either way: a restore re-links approvers by them."""
    graph, _start = flow_with_start(acme, "Refunds")
    add_human_node(
        org_client(admin_acme, acme), graph, approver_user_ids=[admin_acme.id, member_only.id]
    )
    version = GraphVersioningService().save_version(graph, name="v1")
    approver_emails = sorted([admin_acme.email, member_only.email])

    response = _preview(
        client=org_client(request.getfixturevalue(caller), acme), version_id=version.id
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    (node,) = [
        snapshot_node
        for snapshot_node in response.data["snapshot"]["nodes"]
        if snapshot_node["node_type"] == "HumanApprovalNode"
    ]
    if sees_emails:
        assert sorted(node["approver_member_emails"]) == approver_emails
    else:
        # The count stays visible, the emails do not.
        assert node["approver_member_emails"] == [None, None]
        assert admin_acme.email not in response.content.decode()
        assert member_only.email not in response.content.decode()
    (stored_node,) = [
        snapshot_node
        for snapshot_node in GraphVersion.objects.get(pk=version.pk).snapshot["nodes"]
        if snapshot_node["node_type"] == "HumanApprovalNode"
    ]
    assert sorted(stored_node["approver_member_emails"]) == approver_emails


@pytest.mark.django_db
def test_preview_returns_key_value_node_bound_to_its_live_table(client, org):
    graph = Graph.objects.create(name="flow-with-key-value", org=org)
    table = KeyValueTable.objects.create(org=org, name="Customers")
    KeyValueNode.objects.create(
        graph=graph,
        node_name="Key-Value #1",
        key_value_table=table,
        mode="write",
        entries=[{"key": "k", "value": "variables.v"}],
    )
    version_id = save_version(client=client, graph=graph)

    response = _preview(client=client, version_id=version_id)

    assert response.status_code == status.HTTP_200_OK, response.content
    (node,) = response.data["snapshot"]["nodes"]
    assert node["node_type"] == "KeyValueNode"
    assert node["key_value_table"] == table.id
    assert node["key_value_table_name"] == "Customers"
    assert node["mode"] == "write"
    assert node["entries"] == [{"key": "k", "value": "variables.v"}]


# ---- recorded node authorship ----

NODE_CREATED_AT = datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)
NODE_EDITED_AT = datetime(2024, 2, 3, 4, 5, 6, tzinfo=UTC)


@pytest.fixture
def node_author(db, django_user_model):
    return django_user_model.objects.create_user(
        email="preview-author@example.com", password="StrongPass123!", display_name="Ada Author"
    )


@pytest.fixture
def node_editor(db, django_user_model):
    return django_user_model.objects.create_user(
        email="preview-editor@example.com", password="StrongPass123!", display_name="Ed Editor"
    )


def _flow_with_authored_node(*, org, author, editor, name="authored-flow"):
    graph = _graph_with_python_nodes(org=org, name=name, node_count=1)
    node = graph.python_node_list.get()
    PythonNode.objects.filter(pk=node.pk).update(created_by=author, created_at=NODE_CREATED_AT)
    record_last_edit(node, editor, edited_at=NODE_EDITED_AT)
    return graph, node


@pytest.mark.django_db
def test_preview_returns_each_nodes_recorded_authorship_as_user_summaries(
    client, org, node_author, node_editor
):
    graph, node = _flow_with_authored_node(org=org, author=node_author, editor=node_editor)
    version = GraphVersioningService().save_version(graph, name="v1")

    response = _preview(client=client, version_id=version.id)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["node_authorship"] == {
        str(node.id): {
            "created_by": {"id": node_author.id, "display_name": "Ada Author", "avatar_url": None},
            "created_at": represent_authorship_time(NODE_CREATED_AT),
            "last_edited_by": {
                "id": node_editor.id,
                "display_name": "Ed Editor",
                "avatar_url": None,
            },
            "last_edited_at": represent_authorship_time(NODE_EDITED_AT),
        }
    }
    snapshot_node_ids = {
        str(snapshot_node["id"]) for snapshot_node in response.data["snapshot"]["nodes"]
    }
    assert str(node.id) in snapshot_node_ids


@pytest.mark.django_db
def test_preview_returns_empty_node_authorship_for_a_legacy_version(
    client, org, node_author, node_editor
):
    graph, _ = _flow_with_authored_node(org=org, author=node_author, editor=node_editor)
    version = GraphVersioningService().save_version(graph, name="legacy")
    legacy_snapshot = version.snapshot
    del legacy_snapshot["node_authorship"]
    del legacy_snapshot["node_last_edit"]
    GraphVersion.objects.filter(pk=version.pk).update(snapshot=legacy_snapshot)

    response = _preview(client=client, version_id=version.id)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["node_authorship"] == {}


@pytest.mark.django_db
def test_preview_shows_a_removed_member_as_null_and_keeps_the_times(
    client, org, node_author, node_editor, role_member, superadmin
):
    membership = OrganizationUser.objects.create(user=node_author, org=org, role=role_member)
    graph, node = _flow_with_authored_node(org=org, author=node_author, editor=node_editor)
    version = GraphVersioningService().save_version(graph, name="v1")
    MembershipManagementService().remove_member(actor=superadmin, membership_id=membership.id)

    response = _preview(client=client, version_id=version.id)

    assert response.status_code == status.HTTP_200_OK, response.content
    entry = response.data["node_authorship"][str(node.id)]
    assert entry["created_by"] is None
    assert entry["created_at"] == represent_authorship_time(NODE_CREATED_AT)
    assert entry["last_edited_by"]["id"] == node_editor.id


