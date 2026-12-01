"""Per-item permissions in the request path, piloted on the flow endpoints.

The custom role "Support" may View flows by default. An own rule gives it View and Edit
on the flow "Refund bot", an own rule with no actions hides the flow "Payroll", and the
flow "Order status" has no rule, so it follows the Default Actions.
"""

import uuid
from types import SimpleNamespace

import pytest
from ai_models.models import LLMConfig
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.db.models import F
from django.test.utils import CaptureQueriesContext
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework.viewsets import ReadOnlyModelViewSet

from rbac.access.entity_permissions.errors import EntityPermissionDeniedError
from rbac.access.gates import HasOrgPermission
from rbac.models import OrganizationUser, Role, RoleFlowEntityPermission, RolePermission
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.entity_permission_mixins import EntityPermissionQuerysetMixin
from rbac.scoping.mixins import OrgScopedChildViewSetMixin
from tables.models import Graph, Session
from tables.models.graph_models import GraphNote
from tables.serializers.model_serializers.graph_serializers import GraphNoteSerializer
from tables.views.model_view_sets import GraphNoteViewSet, GraphViewSet
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE, EXPORT, USE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.EXPORT,
    Permission.USE,
)

GRAPHS_URL = "/api/graphs/"
GRAPH_LIGHT_URL = "/api/graph-light/"
MISSING_ID = 999_999
FLOW_RULES_TABLE = "rbac_role_flow_entity_permission"


def graph_url(flow_id, action=""):
    return f"{GRAPHS_URL}{flow_id}/{action}"


def make_role(org, name, default_actions, resource_type=ResourceType.FLOWS):
    role = Role.objects.create(name=name, org=org, is_built_in=False)
    RolePermission.objects.create(
        role=role,
        resource_type=resource_type.value,
        permissions=int(default_actions),
        allowed_permissions=int(default_actions),
    )
    return role


def give_rule(role, flow, actions):
    """Store the role's own rule on the flow and widen the computed mask, as saving a role does."""
    RoleFlowEntityPermission.objects.create(role=role, graph=flow, permissions=int(actions))
    RolePermission.objects.filter(role=role, resource_type=ResourceType.FLOWS.value).update(
        allowed_permissions=F("allowed_permissions").bitor(int(actions))
    )


def ids_in(response):
    return {item["id"] for item in response.json()["results"]}


def actions_by_id(response):
    return {item["id"]: item["entity_actions_allowed"] for item in response.json()["results"]}


def edit_body(flow, name):
    return {"name": name, "save_version": flow.save_version}


def send(client, method, url, body=None):
    if method == "get":
        return client.get(url)
    return getattr(client, method)(url, body, format="json")


def is_live(flow):
    return Graph.objects.filter(pk=flow.pk).exists()


def open_type_gate(role, org):
    """Give the role every action on one more flow, the flow "Old bot".

    The computed mask then lets every action through the resource-type gate, and what
    a test sees is decided by the flow it asks for.
    """
    old_bot = Graph.objects.create(name="Old bot", org=org)
    give_rule(role, old_bot, READ | UPDATE | DELETE | EXPORT | USE)
    return old_bot


@pytest.fixture
def member_of(django_user_model):
    """Factory → a user of `org` holding `role`."""

    def _make(role, org):
        user = django_user_model.objects.create_user(
            email=f"{role.name.lower().replace(' ', '-')}@example.com", password="StrongPass123!"
        )
        OrganizationUser.objects.create(user=user, org=org, role=role)
        return user

    return _make


@pytest.fixture
def flows(acme):
    return SimpleNamespace(
        refund_bot=Graph.objects.create(name="Refund bot", org=acme),
        order_status=Graph.objects.create(name="Order status", org=acme),
        payroll=Graph.objects.create(name="Payroll", org=acme),
    )


@pytest.fixture
def support(acme, flows):
    role = make_role(acme, "Support", READ)
    give_rule(role, flows.refund_bot, READ | UPDATE)
    give_rule(role, flows.payroll, 0)
    return role


@pytest.fixture
def support_user(support, acme, member_of):
    return member_of(support, acme)


@pytest.fixture
def support_client(support_user, acme, org_client_as):
    return org_client_as(support_user, acme)


# ---- lists show only what the role may View ----


@pytest.mark.django_db
def test_list_hides_a_flow_with_no_actions(support_client, flows):
    response = support_client.get(GRAPHS_URL)

    assert response.status_code == 200, response.content
    assert ids_in(response) == {flows.refund_bot.id, flows.order_status.id}
    assert response.json()["count"] == 2


@pytest.mark.django_db
def test_graph_light_list_is_filtered_too(support_client, flows):
    response = support_client.get(GRAPH_LIGHT_URL)

    assert response.status_code == 200, response.content
    assert actions_by_id(response) == {
        flows.refund_bot.id: ["read", "update"],
        flows.order_status.id: ["read"],
    }
    assert support_client.get(f"{GRAPH_LIGHT_URL}{flows.payroll.id}/").status_code == 404


@pytest.mark.django_db
def test_items_carry_entity_actions_allowed(support_client, flows):
    listed = support_client.get(GRAPHS_URL)
    opened = support_client.get(graph_url(flows.refund_bot.id))

    assert actions_by_id(listed) == {
        flows.refund_bot.id: ["read", "update"],
        flows.order_status.id: ["read"],
    }
    assert opened.json()["entity_actions_allowed"] == ["read", "update"]


@pytest.mark.django_db
def test_superadmin_sees_everything_and_all_actions(superadmin_in_acme, support, flows):
    response = superadmin_in_acme.get(GRAPHS_URL)

    every_flow_action = ["read", "update", "delete", "export", "use"]
    assert actions_by_id(response) == {
        flows.refund_bot.id: every_flow_action,
        flows.order_status.id: every_flow_action,
        flows.payroll.id: every_flow_action,
    }


@pytest.mark.django_db
def test_built_in_role_is_not_narrowed_by_rules_of_another_role(
    org_client_as, admin_acme, acme, support, flows
):
    response = org_client_as(admin_acme, acme).get(GRAPHS_URL)

    assert ids_in(response) == {flows.refund_bot.id, flows.order_status.id, flows.payroll.id}


# ---- a hidden flow answers like a missing one ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "action", "body"),
    [
        ("get", "", None),
        ("patch", "", {"name": "Renamed", "save_version": 1}),
        ("delete", "", None),
        ("get", "subflow-usage/", None),
        ("post", "save/", {"save_version": 1}),
        ("post", "partial-export-jobs/", {"python_node_list": [1]}),
    ],
    ids=["retrieve", "edit", "delete", "subflow-usage", "save", "partial-export"],
)
def test_hidden_flow_is_404_like_a_missing_one(
    support_client, support, acme, flows, method, action, body
):
    open_type_gate(support, acme)

    hidden = send(support_client, method, graph_url(flows.payroll.id, action), body)
    missing = send(support_client, method, graph_url(MISSING_ID, action), body)

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert is_live(flows.payroll)


@pytest.mark.django_db
def test_flow_of_another_organization_is_404_never_403(support_client, beta):
    foreign_flow = Graph.objects.create(name="Beta flow", org=beta)

    response = support_client.patch(
        graph_url(foreign_flow.id), edit_body(foreign_flow, "Renamed"), format="json"
    )

    assert response.status_code == 404, response.content
    assert response.json() == support_client.get(graph_url(MISSING_ID)).json()
    foreign_flow.refresh_from_db()
    assert foreign_flow.name == "Beta flow"


@pytest.mark.django_db
def test_a_rule_in_another_organization_opens_nothing_there(support_client, support, beta):
    foreign_flow = Graph.objects.create(name="Beta flow", org=beta)
    give_rule(support, foreign_flow, READ | UPDATE)

    assert support_client.get(graph_url(foreign_flow.id)).status_code == 404
    assert foreign_flow.id not in ids_in(support_client.get(GRAPHS_URL))


# ---- an action needs its bit on that flow ----


@pytest.mark.django_db
def test_edit_allowed_on_the_flow_with_the_rule(support_client, flows):
    response = support_client.patch(
        graph_url(flows.refund_bot.id), edit_body(flows.refund_bot, "Refund bot v2"), format="json"
    )

    assert response.status_code == 200, response.content
    assert response.json()["name"] == "Refund bot v2"
    assert response.json()["entity_actions_allowed"] == ["read", "update"]
    flows.refund_bot.refresh_from_db()
    assert flows.refund_bot.name == "Refund bot v2"


@pytest.mark.django_db
def test_edit_refused_on_a_default_flow_with_denied_entities(support_client, flows):
    flow = flows.order_status

    response = support_client.patch(graph_url(flow.id), edit_body(flow, "Renamed"), format="json")

    assert response.status_code == 403, response.content
    assert response.json() == {
        "status_code": 403,
        "code": "entity_permission_denied",
        "message": (
            'You can\'t edit the flow "Order status": your role does not have Edit on it.'
        ),
        "denied_entities": [
            {"entity_type": "flow", "id": flow.id, "name": "Order status", "action": "update"}
        ],
        "hidden_denied_count": 0,
    }
    flow.refresh_from_db()
    assert flow.name == "Order status"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "action", "body", "refused_action"),
    [
        ("put", "", {"name": "Renamed", "save_version": 1}, "update"),
        ("delete", "", None, "delete"),
        ("post", "save/", {"save_version": 1}, "update"),
        ("post", "partial-export-jobs/", {"python_node_list": [1]}, "export"),
    ],
    ids=["replace", "delete", "save", "partial-export"],
)
def test_detail_action_without_its_bit_names_the_flow(
    support_client, support, acme, flows, method, action, body, refused_action
):
    open_type_gate(support, acme)
    flow = flows.order_status

    response = send(support_client, method, graph_url(flow.id, action), body)

    assert response.status_code == 403, response.content
    assert response.json()["denied_entities"] == [
        {"entity_type": "flow", "id": flow.id, "name": "Order status", "action": refused_action}
    ]
    assert is_live(flow)


@pytest.mark.django_db
def test_delete_allowed_on_the_flow_whose_rule_holds_delete(support_client, support, acme):
    old_bot = open_type_gate(support, acme)

    response = support_client.delete(graph_url(old_bot.id))

    assert response.status_code == 204, response.content
    assert not is_live(old_bot)


@pytest.mark.django_db
def test_view_only_flow_can_be_read_through_its_detail_actions(support_client, flows):
    response = support_client.get(graph_url(flows.order_status.id, "subflow-usage/"))

    assert response.status_code == 200, response.content
    assert response.json() == {"parent_flow_ids": []}


# ---- delete by uuid: the one single-flow action that does not look the flow up by id ----


@pytest.mark.django_db
def test_delete_by_uuid_of_a_hidden_flow_is_404_like_a_missing_one(
    support_client, support, acme, flows
):
    open_type_gate(support, acme)

    hidden = support_client.delete(f"{GRAPHS_URL}uuid/{flows.payroll.uuid}/")
    missing = support_client.delete(f"{GRAPHS_URL}uuid/{uuid.uuid4()}/")

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert is_live(flows.payroll)


@pytest.mark.django_db
def test_delete_by_uuid_without_delete_names_the_flow(support_client, support, acme, flows):
    open_type_gate(support, acme)
    flow = flows.order_status

    response = support_client.delete(f"{GRAPHS_URL}uuid/{flow.uuid}/")

    assert response.status_code == 403, response.content
    assert response.json()["denied_entities"] == [
        {"entity_type": "flow", "id": flow.id, "name": "Order status", "action": "delete"}
    ]
    assert is_live(flow)


@pytest.mark.django_db
def test_delete_by_uuid_with_delete_on_the_flow_deletes_it(support_client, support, acme):
    old_bot = open_type_gate(support, acme)

    response = support_client.delete(f"{GRAPHS_URL}uuid/{old_bot.uuid}/")

    assert response.status_code == 204, response.content
    assert not is_live(old_bot)


# ---- Create is held for the whole type, in the Default Actions only ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("action", "body"),
    [("", {"name": "New flow"}), ("{id}/copy/", {"name": "New flow"})],
    ids=["create", "copy"],
)
def test_create_is_refused_when_only_the_computed_mask_holds_it(
    acme, member_of, org_client_as, action, body
):
    source = Graph.objects.create(name="Refund bot", org=acme)
    role = make_role(acme, "Support", READ)
    # A rule can store Create, and the computed mask then carries it.
    give_rule(role, source, READ | CREATE)
    client = org_client_as(member_of(role, acme), acme)

    response = client.post(GRAPHS_URL + action.format(id=source.id), body, format="json")

    assert response.status_code == 403, response.content
    assert response.json()["code"] == "permission_denied"
    assert not Graph.objects.filter(name="New flow").exists()


@pytest.mark.django_db
def test_create_and_copy_pass_with_create_in_the_default_actions(acme, member_of, org_client_as):
    source = Graph.objects.create(name="Refund bot", org=acme)
    role = make_role(acme, "Builder", READ | CREATE)
    # The source's own rule holds no Create: Create is not asked of a single flow.
    give_rule(role, source, READ)
    client = org_client_as(member_of(role, acme), acme)

    created = client.post(GRAPHS_URL, {"name": "New flow"}, format="json")
    copied = client.post(graph_url(source.id, "copy/"), {"name": "Refund bot 2"}, format="json")

    assert created.status_code == 201, created.content
    assert copied.status_code == 201, copied.content
    assert Graph.objects.filter(org=acme, name__in=["New flow", "Refund bot 2"]).count() == 2


@pytest.mark.django_db
def test_copy_of_a_hidden_flow_is_404_like_a_missing_one(acme, member_of, org_client_as):
    hidden_flow = Graph.objects.create(name="Payroll", org=acme)
    role = make_role(acme, "Builder", READ | CREATE)
    give_rule(role, hidden_flow, 0)
    client = org_client_as(member_of(role, acme), acme)

    hidden = client.post(graph_url(hidden_flow.id, "copy/"), {"name": "Copy"}, format="json")
    missing = client.post(graph_url(MISSING_ID, "copy/"), {"name": "Copy"}, format="json")

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert not Graph.objects.filter(name="Copy").exists()


# ---- a view that names no kind keeps the resource-type gate alone ----


@pytest.mark.django_db
def test_view_without_a_kind_is_unchanged(acme, member_of, org_client_as):
    config = LLMConfig.objects.create(org=acme, custom_name="Main model")
    reader = make_role(acme, "Model reader", READ, ResourceType.LLM_CONFIGS)
    client = org_client_as(member_of(reader, acme), acme)

    listed = client.get("/api/llm-configs/")
    opened = client.get(f"/api/llm-configs/{config.id}/")
    edited = client.patch(
        f"/api/llm-configs/{config.id}/", {"custom_name": "Renamed"}, format="json"
    )

    assert [item["id"] for item in listed.json()["results"]] == [config.id]
    assert opened.status_code == 200, opened.content
    assert "entity_actions_allowed" not in opened.json()
    assert edited.status_code == 403, edited.content
    assert edited.json() == {
        "status_code": 403,
        "code": "permission_denied",
        "message": "You do not have permission to update llm_configs.",
    }


# ---- the cost: no query per item, none for the object check ----


def queries_of(send):
    with CaptureQueriesContext(connection) as captured:
        response = send()
    assert response.status_code == 200, response.content
    return captured.captured_queries


def reads_of_flow_rules(queries):
    return [query for query in queries if FLOW_RULES_TABLE in query["sql"]]


@pytest.mark.django_db
@pytest.mark.parametrize("url", [GRAPHS_URL, GRAPH_LIGHT_URL], ids=["graphs", "graph-light"])
def test_list_reads_the_rules_inside_its_own_queries(support_client, support, acme, url):
    for number in range(5):
        give_rule(support, Graph.objects.create(name=f"Flow {number}", org=acme), READ | UPDATE)

    queries = queries_of(lambda: support_client.get(url))

    # The page of rows and its count; no query of its own for the rules.
    assert len(reads_of_flow_rules(queries)) == 2
    assert all("tables_graph" in query["sql"] for query in reads_of_flow_rules(queries))


@pytest.mark.django_db
@pytest.mark.parametrize("flow_count", [5, 50])
def test_rules_add_no_query_to_the_flow_list(
    acme, member_of, org_client_as, admin_acme, flow_count
):
    """A role with a rule on every flow lists them in as many queries as a role without rules.

    Measured against an org admin, not against a shorter list: the flow list asks the
    database per flow on its own (labels, deferred columns), whoever calls it.
    """
    role = make_role(acme, "Support", READ)
    for number in range(flow_count):
        give_rule(role, Graph.objects.create(name=f"Flow {number}", org=acme), READ | UPDATE)
    support_client = org_client_as(member_of(role, acme), acme)
    admin_client = org_client_as(admin_acme, acme)

    as_support = queries_of(lambda: support_client.get(GRAPHS_URL, {"limit": 100}))
    as_admin = queries_of(lambda: admin_client.get(GRAPHS_URL, {"limit": 100}))

    assert len(reads_of_flow_rules(as_support)) == 2
    assert len(as_support) == len(as_admin)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "reads_of_the_flow"),
    # An edit reads the flow twice: the lookup, then the saved flow for the response.
    [("get", 1), ("patch", 2)],
    ids=["retrieve", "edit"],
)
def test_object_check_adds_no_query(support_client, flows, method, reads_of_the_flow):
    flow = flows.refund_bot

    queries = queries_of(
        lambda: send(support_client, method, graph_url(flow.id), edit_body(flow, "Refund bot v2"))
    )

    # The mask comes along with every read of the flow; nothing asks for it separately.
    assert len(reads_of_flow_rules(queries)) == reads_of_the_flow
    assert all("tables_graph" in query["sql"] for query in reads_of_flow_rules(queries))


# ---- paths without a lookup by the view ask for the action themselves ----


def as_view_request(user, org, method="get", data=None):
    request = getattr(APIRequestFactory(), method)(
        "/", data, format="json", HTTP_X_ORGANIZATION_ID=str(org.id)
    )
    force_authenticate(request, user=user)
    return request


@pytest.fixture
def graph_view(support_user, acme):
    """`GraphViewSet` in the middle of a request of the Support user."""
    view = GraphViewSet()
    view.request = Request(as_view_request(support_user, acme))
    view.kwargs = {}
    return view


@pytest.mark.django_db
def test_assert_entity_action_passes_when_every_flow_holds_the_action(graph_view, flows):
    graph_view.assert_entity_action([flows.refund_bot.id], UPDATE)
    graph_view.assert_entity_action([flows.refund_bot.id, flows.order_status.id], READ)


@pytest.mark.django_db
def test_assert_entity_action_answers_a_hidden_flow_as_not_found(graph_view, flows):
    with pytest.raises(NotFound):
        graph_view.assert_entity_action([flows.refund_bot.id, flows.payroll.id], READ)


@pytest.mark.django_db
def test_assert_entity_action_names_every_flow_lacking_the_action(graph_view, flows):
    with pytest.raises(EntityPermissionDeniedError) as refusal:
        graph_view.assert_entity_action([flows.refund_bot.id, flows.order_status.id], UPDATE)

    assert refusal.value.extra_response_data["denied_entities"] == [
        {
            "entity_type": "flow",
            "id": flows.order_status.id,
            "name": "Order status",
            "action": "update",
        }
    ]


# ---- a child follows the flow it belongs to ----


class FlowNoteViewSet(EntityPermissionQuerysetMixin, GraphNoteViewSet):
    """`GraphNoteViewSet` wired the way a child viewset is: a note follows its flow."""

    entity_permission_kind = "flow"
    entity_permission_root_path = "graph"


@pytest.fixture
def notes(flows):
    return SimpleNamespace(
        on_refund_bot=GraphNote.objects.create(graph=flows.refund_bot, content="Editable"),
        on_order_status=GraphNote.objects.create(graph=flows.order_status, content="View only"),
        on_payroll=GraphNote.objects.create(graph=flows.payroll, content="Hidden"),
    )


@pytest.fixture
def call_notes(support_user, acme):
    """Send a request of the Support user to `FlowNoteViewSet`."""

    def _call(method, action, data=None, note=None):
        request = as_view_request(support_user, acme, method, data)
        view = FlowNoteViewSet.as_view({method: action})
        return view(request, **({"pk": note.pk} if note else {}))

    return _call


@pytest.mark.django_db
def test_child_list_hides_rows_of_a_hidden_flow(call_notes, notes):
    response = call_notes("get", "list")

    assert response.status_code == 200, response.data
    assert {item["id"] for item in response.data["results"]} == {
        notes.on_refund_bot.id,
        notes.on_order_status.id,
    }


@pytest.mark.django_db
def test_child_of_a_hidden_flow_is_404_like_a_missing_one(call_notes, notes):
    hidden = call_notes("get", "retrieve", note=notes.on_payroll)
    missing = call_notes("get", "retrieve", note=SimpleNamespace(pk=MISSING_ID))

    assert hidden.status_code == 404, hidden.data
    assert hidden.data == missing.data


@pytest.mark.django_db
def test_child_edit_needs_edit_on_its_flow(call_notes, notes, flows):
    allowed = call_notes("patch", "partial_update", {"content": "Edited"}, notes.on_refund_bot)
    refused = call_notes("patch", "partial_update", {"content": "Edited"}, notes.on_order_status)

    assert allowed.status_code == 200, allowed.data
    assert refused.status_code == 403, refused.data
    assert refused.data["denied_entities"] == [
        {
            "entity_type": "flow",
            "id": flows.order_status.id,
            "name": "Order status",
            "action": "update",
        }
    ]
    notes.on_order_status.refresh_from_db()
    assert notes.on_order_status.content == "View only"


@pytest.mark.django_db
def test_child_object_check_costs_one_query(call_notes, notes):
    with CaptureQueriesContext(connection) as captured:
        response = call_notes("get", "retrieve", note=notes.on_refund_bot)

    assert response.status_code == 200, response.data
    # The note's own lookup narrows by the flow; the object check reads the flow once.
    assert len(reads_of_flow_rules(captured.captured_queries)) == 2


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("flow_name", "expected_status"),
    [("refund_bot", 201), ("order_status", 403), ("payroll", 400)],
    ids=["edit-on-the-flow", "view-only-flow", "hidden-flow"],
)
def test_child_create_needs_edit_on_the_flow_it_goes_into(
    call_notes, flows, flow_name, expected_status
):
    flow = getattr(flows, flow_name)

    response = call_notes(
        "post", "create", {"graph": flow.id, "content": "New note", "metadata": {}}
    )

    assert response.status_code == expected_status, response.data
    assert GraphNote.objects.filter(graph=flow).exists() == (expected_status == 201)


@pytest.mark.django_db
def test_child_cannot_be_moved_into_a_flow_without_edit(call_notes, notes, flows):
    response = call_notes(
        "patch", "partial_update", {"graph": flows.order_status.id}, notes.on_refund_bot
    )

    assert response.status_code == 403, response.data
    assert response.data["denied_entities"][0]["id"] == flows.order_status.id
    notes.on_refund_bot.refresh_from_db()
    assert notes.on_refund_bot.graph_id == flows.refund_bot.id


def refusal_of(response, parent_id):
    """The status and body of a refusal, without the parent id the caller sent.

    The message echoes that id back, so two refusals are the same answer when they
    differ in nothing else.
    """
    message = response.data["message"].replace(f'"{parent_id}"', '"<parent id>"')
    return response.status_code, {**response.data, "message": message}


@pytest.mark.django_db
@pytest.mark.parametrize("write", ["create", "move"])
def test_child_under_a_hidden_flow_is_refused_like_a_missing_or_foreign_one(
    call_notes, notes, flows, beta, write
):
    foreign_flow = Graph.objects.create(name="Beta flow", org=beta)

    def write_under(parent_id):
        if write == "create":
            body = {"graph": parent_id, "content": "New note", "metadata": {}}
            return call_notes("post", "create", body)
        return call_notes("patch", "partial_update", {"graph": parent_id}, notes.on_refund_bot)

    hidden = refusal_of(write_under(flows.payroll.id), flows.payroll.id)
    missing = refusal_of(write_under(MISSING_ID), MISSING_ID)
    foreign = refusal_of(write_under(foreign_flow.id), foreign_flow.id)

    assert hidden == missing == foreign
    assert hidden == (
        400,
        {
            "status_code": 400,
            "code": "invalid",
            "message": 'graph: Invalid pk "<parent id>" - object does not exist.',
        },
    )
    assert GraphNote.objects.filter(graph=flows.payroll).count() == 1
    notes.on_refund_bot.refresh_from_db()
    assert notes.on_refund_bot.graph_id == flows.refund_bot.id


# ---- a row several steps away from its flow ----


class SubSessionViewSet(
    EntityPermissionQuerysetMixin, OrgScopedChildViewSetMixin, ReadOnlyModelViewSet
):
    """A two-step root path over real models: a run follows the flow of its parent run."""

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    org_filter_path = "parent_session__graph__org_id"
    entity_permission_kind = "flow"
    entity_permission_root_path = "parent_session__graph"
    queryset = Session.objects.all()


def run_of(flow, parent_session=None):
    return Session.objects.create(
        graph=flow, parent_session=parent_session, status=Session.SessionStatus.RUN
    )


@pytest.fixture
def sub_session_view(support_user, acme):
    """`SubSessionViewSet` in the middle of a retrieve by the Support user."""
    view = SubSessionViewSet()
    view.request = Request(as_view_request(support_user, acme))
    view.kwargs = {}
    view.action = "retrieve"
    return view


@pytest.mark.django_db
def test_row_two_steps_away_follows_its_flow(sub_session_view, flows):
    viewable = run_of(None, parent_session=run_of(flows.order_status))
    hidden = run_of(None, parent_session=run_of(flows.payroll))

    sub_session_view.check_object_permissions(sub_session_view.request, viewable)
    with pytest.raises(NotFound):
        sub_session_view.check_object_permissions(sub_session_view.request, hidden)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "has_parent_run", [False, True], ids=["no-parent-run", "parent-run-without-a-flow"]
)
def test_row_with_an_empty_link_to_its_flow_answers_as_missing(sub_session_view, has_parent_run):
    row = run_of(None, parent_session=run_of(None) if has_parent_run else None)

    with pytest.raises(NotFound):
        sub_session_view.check_object_permissions(sub_session_view.request, row)


# ---- a view wired wrongly is refused where it is defined, not on the request that trips it ----


def test_child_view_is_refused_when_its_root_path_does_not_start_at_its_parent_field():
    """A note is created under `graph`; a path starting elsewhere would check another flow."""
    with pytest.raises(ImproperlyConfigured, match="entity_permission_root_path.*'graph'"):

        class NoteFollowingAnotherFlow(EntityPermissionQuerysetMixin, GraphNoteViewSet):
            entity_permission_kind = "flow"
            entity_permission_root_path = "session__graph"


def test_child_view_is_refused_when_its_parent_is_not_named_by_primary_key():
    """A hidden parent is answered in the words of a primary key that does not exist."""

    class NoteByFlowNameSerializer(GraphNoteSerializer):
        graph = serializers.SlugRelatedField(slug_field="name", queryset=Graph.objects.all())

    with pytest.raises(ImproperlyConfigured, match="'graph'.*primary key"):

        class NoteByFlowNameViewSet(EntityPermissionQuerysetMixin, GraphNoteViewSet):
            serializer_class = NoteByFlowNameSerializer
            entity_permission_kind = "flow"
            entity_permission_root_path = "graph"


@pytest.mark.django_db
def test_view_naming_a_kind_without_the_mixin_fails_loudly(support_user, acme, notes):
    class NoteViewSetWithoutTheMixin(GraphNoteViewSet):
        entity_permission_kind = "flow"

    view = NoteViewSetWithoutTheMixin()
    view.request = Request(as_view_request(support_user, acme))
    view.kwargs = {}
    view.action = "retrieve"

    with pytest.raises(ImproperlyConfigured, match="EntityPermissionQuerysetMixin"):
        view.check_permissions(view.request)
    with pytest.raises(ImproperlyConfigured, match="EntityPermissionQuerysetMixin"):
        view.check_object_permissions(view.request, notes.on_refund_bot)
