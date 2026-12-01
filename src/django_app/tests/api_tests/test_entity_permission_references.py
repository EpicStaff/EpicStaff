"""References from one item to another, checked on the item they point at.

The custom role "Support" may View, Create and Edit flows, and View agents, tools, knowledge
sources, files and secrets by default. An own rule gives it Run on the flow "Refund bot";
"Order status" has no rule, so it can be viewed and not run; an own rule with no actions
hides the flow "Payroll", the agent "Payroll agent", the MCP tool "Payroll API", the
secret "Payroll key" and the file "payroll/salaries.csv".
"""

import re
from types import SimpleNamespace

import pytest
from agents.models import AgentDefinition
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ai_models.models import LLMConfig
from rbac.access.entity_permissions.errors import EntityPermissionDeniedError
from rbac.access.resolver import PermissionResolver
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, Session, SessionStorageFile
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.import_service import ImportService
from tables.models.graph_models import AgentNode, SubGraphNode, TaskNode
from tests.entity_permission_fixtures import (
    ITEM_FACTORIES,
    client_of,
    give_rule,
    make_python_tool,
    make_role,
    store,
)
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, USE = Permission.READ, Permission.CREATE, Permission.UPDATE, Permission.USE
MISSING_ID = 999_999


def without_digits(response):
    """Status and body with ids blanked, for answers that repeat the id they were asked about."""
    return response.status_code, re.sub(r"\d", "", response.content.decode())


@pytest.fixture
def support_role(acme):
    return make_role(
        acme,
        "Support",
        **{
            ResourceType.FLOWS.value: int(READ | CREATE | UPDATE),
            ResourceType.AGENTS.value: int(READ),
            ResourceType.TOOLS.value: int(READ),
            ResourceType.KNOWLEDGE_SOURCES.value: int(READ),
            ResourceType.FILES.value: int(READ),
            ResourceType.SECRETS.value: int(READ),
            ResourceType.SURFACES.value: int(READ | CREATE | UPDATE),
            ResourceType.LLM_CONFIGS.value: int(READ | CREATE),
        },
    )


@pytest.fixture
def support_user(django_user_model, acme, support_role):
    user = django_user_model.objects.create_user(
        email="support@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=support_role)
    return user


@pytest.fixture
def support_client(support_user, acme):
    return client_of(support_user, acme)


@pytest.fixture
def items(acme, support_role):
    items = SimpleNamespace(
        flow=Graph.objects.create(name="Support flow", org=acme),
        runnable_subflow=Graph.objects.create(name="Refund bot", org=acme),
        view_only_subflow=Graph.objects.create(name="Order status", org=acme),
        hidden_subflow=Graph.objects.create(name="Payroll", org=acme),
        agent=AgentDefinition.objects.create(name="Order agent", org=acme),
        hidden_agent=AgentDefinition.objects.create(name="Payroll agent", org=acme),
        mcp_tool=ITEM_FACTORIES["mcp_tool"](acme, "Orders API"),
        hidden_mcp_tool=ITEM_FACTORIES["mcp_tool"](acme, "Payroll API"),
        python_tool=make_python_tool("Order lookup", org=acme),
        secret=ITEM_FACTORIES["secret"](acme, "Orders key"),
        hidden_secret=ITEM_FACTORIES["secret"](acme, "Payroll key"),
    )
    give_rule(support_role, items.runnable_subflow, READ | USE)
    for hidden in (
        items.hidden_subflow,
        items.hidden_agent,
        items.hidden_mcp_tool,
        items.hidden_secret,
    ):
        give_rule(support_role, hidden, 0)
    return items


def save_flow(client, flow, **node_lists):
    flow.refresh_from_db()
    return client.post(
        f"/api/graphs/{flow.id}/save/",
        {"save_version": flow.save_version, **node_lists},
        format="json",
    )


# Each referencing field, with a write that sets it to an id.
REFERENCE_WRITES = {
    "agent on a task node": lambda items, target_id: (
        "/api/tasknodes/",
        {"graph": items.flow.id, "node_name": "triage", "agent_definition": target_id},
    ),
    "MCP tool on a surface": lambda items, target_id: (
        "/api/surfaces/",
        {"name": "Triage", "mcp_tools": [{"mcp_tool": target_id, "mode": "allow"}]},
    ),
}
HIDDEN_TARGETS = {"agent on a task node": "hidden_agent", "MCP tool on a surface": "hidden_mcp_tool"}
VISIBLE_TARGETS = {"agent on a task node": "agent", "MCP tool on a surface": "mcp_tool"}


@pytest.mark.django_db
@pytest.mark.parametrize("reference", REFERENCE_WRITES)
def test_attaching_a_hidden_agent_to_a_node_is_400_not_found(support_client, items, reference):
    hidden_id = getattr(items, HIDDEN_TARGETS[reference]).id

    hidden = support_client.post(*REFERENCE_WRITES[reference](items, hidden_id), format="json")
    missing = support_client.post(*REFERENCE_WRITES[reference](items, MISSING_ID), format="json")

    assert hidden.status_code == 400, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    assert not TaskNode.objects.filter(graph=items.flow).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("reference", REFERENCE_WRITES)
def test_attaching_a_visible_agent_passes(support_client, items, reference):
    visible_id = getattr(items, VISIBLE_TARGETS[reference]).id

    response = support_client.post(*REFERENCE_WRITES[reference](items, visible_id), format="json")

    assert response.status_code == 201, response.content


@pytest.mark.django_db
def test_saving_a_node_whose_agent_became_hidden_keeps_working(support_client, items):
    node = TaskNode.objects.create(
        graph=items.flow, node_name="triage", agent_definition=items.hidden_agent
    )

    patched = support_client.patch(
        f"/api/tasknodes/{node.id}/",
        {"node_name": "triage 2", "agent_definition": items.hidden_agent.id},
        format="json",
    )
    saved = save_flow(
        support_client,
        items.flow,
        task_node_list=[
            {"id": node.id, "node_name": "triage 3", "agent_definition": items.hidden_agent.id}
        ],
    )

    assert patched.status_code == 200, patched.content
    assert saved.status_code == 200, saved.content
    node.refresh_from_db()
    assert (node.node_name, node.agent_definition_id) == ("triage 3", items.hidden_agent.id)


@pytest.mark.django_db
def test_subflow_reference_needs_view_and_run_on_the_subflow(support_client, items):
    def add_subflow(subflow_id):
        return support_client.post(
            "/api/subgraph-nodes/",
            {"graph": items.flow.id, "node_name": "sub", "subgraph": subflow_id},
            format="json",
        )

    hidden = add_subflow(items.hidden_subflow.id)
    missing = add_subflow(MISSING_ID)
    view_only = add_subflow(items.view_only_subflow.id)
    runnable = add_subflow(items.runnable_subflow.id)

    assert hidden.status_code == 400, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    assert view_only.status_code == 403, view_only.content
    assert view_only.json()["denied_entities"] == [
        {
            "entity_type": "flow",
            "id": items.view_only_subflow.id,
            "name": "Order status",
            "action": "use",
        }
    ]
    assert runnable.status_code == 201, runnable.content
    assert list(SubGraphNode.objects.filter(graph=items.flow).values_list("subgraph", flat=True)) == [
        items.runnable_subflow.id
    ]


@pytest.mark.django_db
def test_bulk_save_checks_new_references_in_the_lookup_it_already_ran(
    support_client, admin_acme, acme, items
):
    """The bulk save checks each reference inside the lookup its field always ran: a hidden
    agent answers like a missing one, and checking a role's own rules adds no query, per
    node or at all, to what a role without rules (an Org Admin) pays."""
    nodes = [
        TaskNode.objects.create(graph=items.flow, node_name=f"triage {index}") for index in range(3)
    ]

    hidden = save_flow(
        support_client,
        items.flow,
        task_node_list=[{"node_name": "a", "agent_definition": items.hidden_agent.id}],
    )
    missing = save_flow(
        support_client,
        items.flow,
        task_node_list=[{"node_name": "a", "agent_definition": MISSING_ID}],
    )

    def queries_of_pointing_every_node_at(client, agent):
        with CaptureQueriesContext(connection) as queries:
            response = save_flow(
                client,
                items.flow,
                task_node_list=[
                    {"id": node.id, "node_name": node.node_name, "agent_definition": agent.id}
                    for node in nodes
                ],
            )
        assert response.status_code == 200, response.content
        return len(queries)

    assert hidden.status_code == 400, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    other_agent = AgentDefinition.objects.create(name="Refund agent", org=acme)
    with_rules = queries_of_pointing_every_node_at(support_client, items.agent)
    without_rules = queries_of_pointing_every_node_at(client_of(admin_acme, acme), other_agent)
    assert with_rules <= without_rules


@pytest.mark.django_db
def test_import_refuses_a_reference_the_importer_cannot_access(support_user, acme, items):
    """The import reuses the organization's agent it matches; the importer cannot view it."""
    exported_flow = Graph.objects.create(name="Payroll run", org=acme)
    AgentNode.objects.create(graph=exported_flow, node_name="pay", agent_definition=items.hidden_agent)
    export_data = (
        ExportService(entity_registry)
        .export_entities(EntityType.GRAPH, [exported_flow.id], policy=UNRESTRICTED_EXPORT_POLICY)
        .data
    )
    flows_before = Graph.objects.count()

    with pytest.raises(EntityPermissionDeniedError) as refusal:
        ImportService(entity_registry).import_data(
            export_data,
            EntityType.GRAPH,
            org_id=acme.id,
            user=support_user,
            effective_permissions=PermissionResolver().resolve(user=support_user, org_id=acme.id),
        )

    assert refusal.value.extra_response_data["denied_entities"] == [
        {"entity_type": "agent", "id": items.hidden_agent.id, "name": "Payroll agent", "action": "read"}
    ]
    assert Graph.objects.count() == flows_before


@pytest.mark.django_db
def test_reference_names_shows_the_name_of_a_hidden_target(support_client, items):
    TaskNode.objects.create(graph=items.flow, node_name="triage", agent_definition=items.hidden_agent)
    TaskNode.objects.create(graph=items.flow, node_name="orders", agent_definition=items.agent)

    response = support_client.get(f"/api/graphs/{items.flow.id}/")

    assert response.status_code == 200, response.content
    assert {
        node["node_name"]: (node["agent_definition"], node["reference_names"])
        for node in response.json()["task_node_list"]
    } == {
        "triage": (items.hidden_agent.id, {"agent_definition": "Payroll agent"}),
        "orders": (items.agent.id, {"agent_definition": "Order agent"}),
    }


@pytest.mark.django_db
def test_hidden_subflow_detail_is_name_only(support_client, items):
    """Item 1 of the flows review: neither the node nor the light flow tells more than the name."""
    SubGraphNode.objects.create(graph=items.flow, node_name="hidden", subgraph=items.hidden_subflow)
    SubGraphNode.objects.create(graph=items.flow, node_name="shown", subgraph=items.view_only_subflow)

    flow = support_client.get(f"/api/graphs/{items.flow.id}/")
    light = support_client.get(f"/api/graph-light/{items.flow.id}/")

    assert flow.status_code == 200, flow.content
    details = {node["node_name"]: node["subgraph_detail"] for node in flow.json()["subgraph_node_list"]}
    assert details["hidden"] == {"id": items.hidden_subflow.id, "name": "Payroll"}
    assert details["shown"]["name"] == "Order status" and "description" in details["shown"]
    assert light.status_code == 200, light.content
    subflows = sorted(light.json()["subflows"], key=lambda subflow: subflow["name"])
    assert subflows[0]["name"] == "Order status" and subflows[0]["id"] == items.view_only_subflow.id
    assert subflows[1] == {"id": None, "name": "Payroll"}


# ---- carried over from the secrets and files tasks ----


@pytest.mark.django_db
def test_python_node_error_lists_only_the_secrets_the_caller_may_view(support_client, items):
    response = support_client.post(
        "/api/pythonnodes/",
        {
            "graph": items.flow.id,
            "node_name": "code",
            "python_code": {
                "code": 'def main(**kwargs):\n    return get_secret("Orders key")\n',
                "entrypoint": "main",
            },
        },
        format="json",
    )

    assert response.status_code == 400, response.content
    assert "Available in this organization: Orders key." in response.content.decode()
    assert "Payroll key" not in response.content.decode()


@pytest.mark.django_db
def test_hidden_secret_is_refused_like_a_missing_one_next_to_another_invalid_field(
    support_client, items
):
    def create_config(secret_id):
        return support_client.post(
            "/api/llm-configs/",
            # An unknown model: refused by its own field, next to the secret.
            {"custom_name": "Payroll model", "model": MISSING_ID, "api_key_secret_id": secret_id},
            format="json",
        )

    hidden = create_config(items.hidden_secret.id)
    missing = create_config(MISSING_ID - 1)

    assert hidden.status_code == 400, hidden.content
    assert "api_key_secret_id" in hidden.json()["message"]
    assert without_digits(hidden) == without_digits(missing)
    assert not LLMConfig.objects.filter(custom_name="Payroll model").exists()


@pytest.mark.django_db
def test_session_output_file_the_caller_cannot_view_is_shown_by_name_only(
    support_client, support_role, acme, items
):
    shown, hidden = store(acme, "reports/orders.csv", "payroll/salaries.csv")
    give_rule(support_role, hidden, 0)
    session = Session.objects.create(graph=items.flow, status=Session.SessionStatus.END)
    for storage_file in (shown, hidden):
        SessionStorageFile.objects.create(session=session, storage_file=storage_file)

    response = support_client.get(f"/api/sessions/{session.id}/output-files/")

    assert response.status_code == 200, response.content
    assert [(row["id"], row["path"], row["name"]) for row in response.json()] == [
        (shown.id, "reports/orders.csv", "orders.csv"),
        (None, None, "salaries.csv"),
    ]
