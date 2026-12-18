"""Per-item permissions on the flow root endpoints that the pilot left out.

The custom role "Support" may View flows by default. The flow "Order status" has no own
rule, so it is view-only; an own rule gives the role View, Edit and Delete on the flow
"Refund bot"; an own rule with no actions hides the flow "Payroll".
"""

import uuid
from types import SimpleNamespace

import pytest
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import Graph, PythonCode
from tables.models.graph_models import PythonNode
from tests.entity_permission_fixtures import client_of, give_rule, make_role, without_digits
from tests.error_envelope import error_context
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
)
FLOWS = ResourceType.FLOWS.value
GRAPHS_URL = "/api/graphs/"
BULK_DELETE_URL = f"{GRAPHS_URL}bulk-delete/"
MISSING_ID = 999_999


def member_client(django_user_model, role, org):
    user = django_user_model.objects.create_user(
        email=f"{role.name.lower()}@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return client_of(user, org)


def is_live(flow):
    return Graph.objects.filter(pk=flow.pk).exists()


def denied_delete_of(flow):
    return [{"entity_type": "flow", "id": flow.id, "name": flow.name, "action": "delete"}]


@pytest.fixture
def flows(acme):
    return SimpleNamespace(
        order_status=Graph.objects.create(name="Order status", org=acme),
        refund_bot=Graph.objects.create(name="Refund bot", org=acme),
        payroll=Graph.objects.create(name="Payroll", org=acme),
    )


@pytest.fixture
def support_client(django_user_model, acme, flows):
    role = make_role(acme, "Support", **{FLOWS: int(READ)})
    give_rule(role, flows.refund_bot, READ | UPDATE | DELETE)
    give_rule(role, flows.payroll, 0)
    return member_client(django_user_model, role, acme)


# ---- bulk delete: hidden is not found, view-only refuses the whole request ----


@pytest.mark.django_db
def test_bulk_delete_with_one_hidden_id_reports_it_as_not_found(support_client, flows):
    response = support_client.post(
        BULK_DELETE_URL,
        {"ids": [flows.refund_bot.id, flows.payroll.id, MISSING_ID]},
        format="json",
    )

    assert response.status_code == 207, response.content
    assert response.json()["deleted_ids"] == [flows.refund_bot.id]
    assert response.json()["not_found_ids"] == [flows.payroll.id, MISSING_ID]
    assert not is_live(flows.refund_bot)
    assert is_live(flows.payroll)


@pytest.mark.django_db
def test_bulk_delete_with_one_view_only_id_is_refused_as_a_whole(support_client, flows):
    response = support_client.post(
        BULK_DELETE_URL,
        {"ids": [flows.refund_bot.id, flows.order_status.id, flows.payroll.id]},
        format="json",
    )

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == denied_delete_of(flows.order_status)
    assert error_context(response.json())["has_hidden_denied_entities"] is False
    assert all(map(is_live, vars(flows).values()))


@pytest.mark.django_db
def test_bulk_delete_preview_follows_the_same_rule(support_client, flows):
    preview_url = f"{BULK_DELETE_URL}?dry_run=true"

    refused = support_client.post(
        preview_url, {"ids": [flows.refund_bot.id, flows.order_status.id]}, format="json"
    )
    with_hidden = support_client.post(
        preview_url, {"ids": [flows.refund_bot.id, flows.payroll.id]}, format="json"
    )

    assert refused.status_code == 403, refused.content
    assert error_context(refused.json())["denied_entities"] == denied_delete_of(flows.order_status)
    assert with_hidden.status_code == 200, with_hidden.content
    assert with_hidden.json()["deletable_ids"] == [flows.refund_bot.id]
    assert with_hidden.json()["not_found_ids"] == [flows.payroll.id]
    assert set(with_hidden.json()["usage"]) == {str(flows.refund_bot.id)}
    assert all(map(is_live, vars(flows).values()))


# ---- delete by uuid ----


@pytest.mark.django_db
def test_delete_by_uuid_of_a_hidden_flow_is_404(support_client, flows):
    hidden = support_client.delete(f"{GRAPHS_URL}uuid/{flows.payroll.uuid}/")
    missing = support_client.delete(f"{GRAPHS_URL}uuid/{uuid.uuid4()}/")

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert is_live(flows.payroll)


# ---- Create is read from the Default Actions; names stay unique across hidden flows ----


@pytest.mark.django_db
def test_create_needs_create_in_default_actions(support_client):
    response = support_client.post(GRAPHS_URL, {"name": "New flow"}, format="json")

    assert response.status_code == 403, response.content
    assert not Graph.objects.filter(name="New flow").exists()


@pytest.mark.django_db
def test_flow_name_of_a_hidden_flow_is_reported_as_taken(django_user_model, acme, flows):
    builder = make_role(acme, "Builder", **{FLOWS: int(READ | CREATE)})
    give_rule(builder, flows.payroll, 0)
    client = member_client(django_user_model, builder, acme)

    response = client.post(GRAPHS_URL, {"name": "Payroll"}, format="json")

    assert response.status_code == 400, response.content
    assert "A flow with this name already exists." in response.content.decode()
    assert Graph.objects.filter(name="Payroll").count() == 1


# ---- detail actions that edit the flow: partial import ----


@pytest.fixture
def one_node_export(acme):
    """An export of one python node, as `partial-import` takes it."""
    source = Graph.objects.create(name="Node source", org=acme)
    node = PythonNode.objects.create(
        graph=source,
        node_name="work",
        python_code=PythonCode.objects.create(code="def main(**kwargs): return None"),
    )
    result = GraphPartialExportService(entity_registry).export(
        [NodeRef(entity_type=EntityType.PYTHON_NODE, node_id=node.id)],
        org_id=acme.id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    return result.data


def partial_import(client, flow_id, export_data):
    return client.post(
        f"{GRAPHS_URL}{flow_id}/partial-import/",
        {"file": data_to_json_file(data=export_data, filename="nodes.json")},
        format="multipart",
    )


@pytest.mark.django_db
def test_partial_import_of_a_hidden_flow_is_404_like_a_missing_one(
    support_client, flows, one_node_export
):
    hidden = partial_import(support_client, flows.payroll.id, one_node_export)
    missing = partial_import(support_client, MISSING_ID, one_node_export)

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()


@pytest.mark.django_db
def test_partial_import_without_edit_names_the_flow(support_client, flows, one_node_export):
    flow = flows.order_status

    response = partial_import(support_client, flow.id, one_node_export)

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "flow", "id": flow.id, "name": "Order status", "action": "update"}
    ]


@pytest.mark.django_db
def test_partial_import_with_edit_on_the_flow_passes(support_client, flows, one_node_export):
    response = partial_import(support_client, flows.refund_bot.id, one_node_export)

    assert response.status_code == 200, response.content
    # The nodes come back unsaved, for the editor to place and save with the flow.
    assert [node["node_name"] for node in response.json()["content"]["python_node_list"]] == [
        "work"
    ]


# ---- the chat service's check of a desk's flow ----


@pytest.mark.django_db
def test_the_chat_check_of_a_hidden_flow_answers_like_a_missing_or_foreign_one(
    django_user_model, acme, beta, flows
):
    # The chat service checks the flow a desk binds (`?graph_id=`) by reading it from here as
    # the operator: their own token, in the organization the desk belongs to.
    role = make_role(acme, "Support", **{FLOWS: int(READ)})
    give_rule(role, flows.payroll, 0)
    operator = django_user_model.objects.create_user(
        email="operator@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=operator, org=acme, role=role)
    chat_service = APIClient()
    chat_service.credentials(
        HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(operator).access_token}",
        HTTP_X_ORGANIZATION_ID=str(acme.id),
    )
    foreign = Graph.objects.create(name="Beta flow", org=beta)

    def read(flow_id):
        return chat_service.get(f"{GRAPHS_URL}{flow_id}/")

    assert read(flows.order_status.id).status_code == 200
    hidden = read(flows.payroll.id)
    assert hidden.status_code == 404
    assert without_digits(hidden) == without_digits(read(MISSING_ID))
    assert without_digits(hidden) == without_digits(read(foreign.id))
