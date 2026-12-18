"""References from one item to another, checked on the item they point at.

The custom role "Support" may View, Create and Edit flows, View and Create agents, and View
tools, knowledge sources, files and secrets by default. An own rule gives it Run on the flow "Refund bot";
"Order status" has no rule, so it can be viewed and not run; an own rule with no actions
hides the flow "Payroll", the agent "Payroll agent", the MCP tool "Payroll API", the
knowledge source "Payroll docs", the secret "Payroll key" and the file
"payroll/salaries.csv".
"""

import re
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from agents.models import (
    AgentDefinition,
    InlineSurface,
    InlineSurfaceMcpTool,
    Surface,
    SurfaceKnowledge,
    SurfaceMcpTool,
)
from asgiref.sync import async_to_sync
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ai_models.models import LLMConfig, LLMModel, Provider
from rbac.access.entity_permissions.reference_guard import EntityReferenceGuard
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.resolver import PermissionResolver
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, Session, SessionStorageFile
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.import_service import ImportService
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.graph_versioning.services import GraphVersioningService
from tables.models.graph_models import AgentNode, KnowledgeNode, SubGraphNode, TaskNode
from tables.models.flow_assistant_models import (
    FlowAssistant,
    FlowAssistantConversation,
    FlowAssistantMessage,
)
from tables.services.flow_assistant import FlowAssistantService
from tables.services.flow_assistant.tools import _TOOL_CALLABLES
from tables.services.llm_clients.base import DoneEvent, TokenEvent, ToolCallEvent
from tests.entity_permission_fixtures import (
    ITEM_FACTORIES,
    client_of,
    give_rule,
    make_python_tool,
    make_role,
    store,
    without_digits,
)
from tests.error_envelope import error_context, error_text
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, USE = Permission.READ, Permission.CREATE, Permission.UPDATE, Permission.USE
MISSING_ID = 999_999


@pytest.fixture
def support_role(acme):
    return make_role(
        acme,
        "Support",
        **{
            ResourceType.FLOWS.value: int(READ | CREATE | UPDATE),
            ResourceType.AGENTS.value: int(READ | CREATE),
            ResourceType.TOOLS.value: int(READ),
            ResourceType.KNOWLEDGE_SOURCES.value: int(READ),
            ResourceType.FILES.value: int(READ),
            ResourceType.SECRETS.value: int(READ),
            ResourceType.SURFACES.value: int(READ | CREATE | UPDATE),
            ResourceType.LLM_CONFIGS.value: int(READ | CREATE),
            ResourceType.VOICE.value: int(READ),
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
        hidden_knowledge_source=ITEM_FACTORIES["knowledge_source"](acme, "Payroll docs"),
    )
    give_rule(support_role, items.runnable_subflow, READ | USE)
    for hidden in (
        items.hidden_subflow,
        items.hidden_agent,
        items.hidden_mcp_tool,
        items.hidden_secret,
        items.hidden_knowledge_source,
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


# Each referencing field: a write that sets it to an id, and the rows that write stores.
REFERENCE_WRITES = {
    "agent on a task node": (
        lambda items, target_id: (
            "/api/tasknodes/",
            {"graph": items.flow.id, "node_name": "triage", "agent_definition": target_id},
        ),
        lambda items: TaskNode.objects.filter(graph=items.flow),
    ),
    "MCP tool on a surface": (
        lambda items, target_id: (
            "/api/surfaces/",
            {"name": "Triage", "mcp_tools": [{"mcp_tool": target_id, "mode": "allow"}]},
        ),
        lambda items: Surface.objects.filter(name="Triage"),
    ),
}
HIDDEN_TARGETS = {"agent on a task node": "hidden_agent", "MCP tool on a surface": "hidden_mcp_tool"}
VISIBLE_TARGETS = {"agent on a task node": "agent", "MCP tool on a surface": "mcp_tool"}


@pytest.mark.django_db
@pytest.mark.parametrize("reference", REFERENCE_WRITES)
def test_attaching_a_hidden_item_is_400_like_a_missing_one(support_client, items, reference):
    write, stored = REFERENCE_WRITES[reference]
    hidden_id = getattr(items, HIDDEN_TARGETS[reference]).id

    hidden = support_client.post(*write(items, hidden_id), format="json")
    missing = support_client.post(*write(items, MISSING_ID), format="json")

    assert hidden.status_code == 400, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    assert not stored(items).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("reference", REFERENCE_WRITES)
def test_attaching_a_visible_agent_passes(support_client, items, reference):
    visible_id = getattr(items, VISIBLE_TARGETS[reference]).id

    write, stored = REFERENCE_WRITES[reference]

    response = support_client.post(*write(items, visible_id), format="json")

    assert response.status_code == 201, response.content
    assert stored(items).count() == 1


@pytest.mark.django_db
def test_a_surface_of_a_hidden_agent_answers_like_a_missing_one(support_client, items, acme):
    """A surface follows its owner agent: neither attached nor combined for a caller who
    cannot view that agent, and no message names the agent."""
    hidden_agents_surface = Surface.objects.create(
        name="Payroll surface", org=acme, owner_agent=items.hidden_agent
    )
    SurfaceMcpTool.objects.create(
        surface=hidden_agents_surface, mcp_tool=items.mcp_tool, mode="allow"
    )

    def attach(surface_id):
        return support_client.post(
            "/api/tasknodes/",
            {
                "graph": items.flow.id,
                "node_name": "triage",
                "agent_definition": items.agent.id,
                "surface_list": [surface_id],
            },
            format="json",
        )

    hidden, missing = attach(hidden_agents_surface.id), attach(MISSING_ID)
    node = TaskNode.objects.create(
        graph=items.flow, node_name="held", agent_definition=items.hidden_agent
    )
    node.surface_list.add(hidden_agents_surface)
    combined = support_client.get(f"/api/tasknodes/{node.id}/combine/")

    assert hidden.status_code == 400, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    assert not TaskNode.objects.filter(node_name="triage").exists()
    assert combined.status_code == 200, combined.content
    assert combined.json()["mcp_tools"] == []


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
    assert error_context(view_only.json())["denied_entities"] == [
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


def _knowledge_node_file(acme, collection_id):
    """A pasted knowledge node that names a collection by id alone, as an old or crafted file does."""
    source = Graph.objects.create(name=f"Docs source {collection_id}", org=acme)
    node = KnowledgeNode.objects.create(graph=source, node_name="docs")
    export_data = (
        GraphPartialExportService(entity_registry)
        .export(
            [NodeRef(entity_type=EntityType.KNOWLEDGE_NODE, node_id=node.id)],
            org_id=acme.id,
            policy=UNRESTRICTED_EXPORT_POLICY,
        )
        .data
    )
    for entry in export_data[EntityType.KNOWLEDGE_NODE]:
        entry.pop("source_collection_name", None)
        entry["source_collection"] = collection_id
    return export_data


@pytest.mark.django_db
def test_import_treats_a_hidden_item_like_a_missing_one(support_client, acme, items):
    """A file can name an existing collection by id; a hidden one must not relink or be named."""

    def paste(collection_id):
        node_file = data_to_json_file(data=_knowledge_node_file(acme, collection_id), filename="n.json")
        return support_client.post(
            f"/api/graphs/{items.flow.id}/partial-import/", {"file": node_file}, format="multipart"
        )

    hidden = paste(items.hidden_knowledge_source.pk)
    missing = paste(MISSING_ID)

    def outcome(response):
        """What the paste did with the link, and what it created; ids and times left out."""
        assert response.status_code == 200, response.content
        body = response.json()
        return (
            [
                (node["source_collection"], node["reference_names"])
                for node in body["content"]["knowledge_node_list"]
            ],
            body["summary"],
        )

    assert outcome(hidden) == outcome(missing)
    assert outcome(hidden)[0] == [(None, {"source_collection": None})]
    assert "Payroll docs" not in hidden.content.decode()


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
    """Neither the node nor the light flow tells more than the name, nor follows a hidden flow."""
    SubGraphNode.objects.create(graph=items.flow, node_name="hidden", subgraph=items.hidden_subflow)
    SubGraphNode.objects.create(graph=items.flow, node_name="shown", subgraph=items.view_only_subflow)
    # Reached only through the hidden flow: the caller never learns what "Payroll" uses.
    SubGraphNode.objects.create(
        graph=items.hidden_subflow, node_name="inner", subgraph=items.runnable_subflow
    )

    flow = support_client.get(f"/api/graphs/{items.flow.id}/")
    light = support_client.get(f"/api/graph-light/{items.flow.id}/")

    assert flow.status_code == 200, flow.content
    details = {node["node_name"]: node["subgraph_detail"] for node in flow.json()["subgraph_node_list"]}
    assert details["hidden"] == {"id": None, "name": "Payroll"}
    assert details["shown"]["name"] == "Order status" and "description" in details["shown"]
    assert light.status_code == 200, light.content
    subflows = sorted(light.json()["subflows"], key=lambda subflow: subflow["name"])
    assert [subflow["name"] for subflow in subflows] == ["Order status", "Payroll"]
    assert subflows[0]["id"] == items.view_only_subflow.id
    assert subflows[1] == {"id": None, "name": "Payroll"}


def _assistant_of(flow, acme):
    model = LLMModel.objects.create(
        name="gpt-4o", llm_provider=Provider.objects.get_or_create(name="openai")[0]
    )
    return FlowAssistant.objects.create(
        graph=flow,
        llm_config=LLMConfig.objects.create(custom_name="Assistant", model=model, org=acme),
    )


def _reply(conversation, user_message, turns):
    """Run one Flow Assistant turn on a fake model; return the messages of every model call."""
    turns = iter(turns)
    sent = []

    async def stream_completion(messages, tools):
        sent.append(messages)
        for event in next(turns):
            yield event

    async def reply():
        return [
            event
            async for event in FlowAssistantService().stream_reply(conversation, user_message)
        ]

    llm_client = MagicMock(stream_completion=stream_completion)
    with patch("tables.services.flow_assistant.service.get_llm_client", return_value=llm_client):
        async_to_sync(reply)()
    return sent


@pytest.mark.django_db
def test_flow_assistant_tools_show_what_the_owner_cannot_view_by_name_only(
    support_user, support_client, acme, items
):
    """Tool results are stored in the conversation: they tell the owner no more than the API does.

    The system prompt, previewed and stored as a conversation's first message, names the
    hidden subflow only.
    """
    items.hidden_agent.description = "Pays salaries"
    items.hidden_agent.save(update_fields=["description"])
    items.hidden_subflow.description = "Monthly payroll"
    items.hidden_subflow.save(update_fields=["description"])
    owned = Surface.objects.create(name="Payroll surface", org=acme, owner_agent=items.hidden_agent)
    SurfaceMcpTool.objects.create(surface=owned, mcp_tool=items.mcp_tool, mode="allow")
    shared = Surface.objects.create(name="Shared", org=acme)
    SurfaceKnowledge.objects.create(surface=shared, collection=items.hidden_knowledge_source)
    node = TaskNode.objects.create(
        graph=items.flow, node_name="pay", agent_definition=items.hidden_agent
    )
    node.surface_list.add(owned, shared)
    subflow_node = SubGraphNode.objects.create(
        graph=items.flow, node_name="payroll", subgraph=items.hidden_subflow
    )
    resolver = EntityPermissionResolver.for_user(support_user, acme.id)

    def call(tool, **arguments):
        return _TOOL_CALLABLES[tool](items.flow.pk, **arguments, _resolver=resolver)

    found = call("get_node", node_id=str(node.pk))
    overview = call("get_flow_overview")
    subflow = call("get_subflow", subgraph_node_id=str(subflow_node.pk))
    by_flow_id = call("get_subflow", subgraph_node_id=str(items.hidden_subflow.pk))
    assistant_route = f"/api/flow-assistants/{items.flow.id}/"
    preview = support_client.get(assistant_route)
    started = support_client.post(f"{assistant_route}conversations/", {}, format="json")
    conversation = support_client.get(
        f"{assistant_route}conversations/{started.json()['conversation_id']}/"
    )

    assert found["agent_definition"] == {"id": None, "name": "Payroll agent"}
    # The hidden agent's own surface gives no tool; the shared one is shown.
    assert found["tools"] == []
    assert found["knowledge_sources"] == [
        {"id": None, "name": "Payroll docs", "description": None, "document_count": None}
    ]
    hidden_subflow = {"id": None, "name": "Payroll", "description": None}
    assert overview["subflows"] == [hidden_subflow]
    assert subflow == {**hidden_subflow, "subgraph_graph_id": None}
    assert "error" in by_flow_id
    assert preview.status_code == 200, preview.content
    assert "Payroll" in preview.json()["system_prompt_preview"]
    assert "Monthly payroll" not in preview.content.decode()
    assert conversation.status_code == 200, conversation.content
    assert "Monthly payroll" not in conversation.content.decode()
    assert "system" not in {message["role"] for message in conversation.json()["messages"]}


# Transactional: the stream closes stale database connections, which a test transaction forbids.
@pytest.mark.django_db(transaction=True)
def test_a_flow_assistant_turn_sends_a_rebuilt_system_prompt_not_the_stored_one(
    support_user, acme, items
):
    """A conversation started before the rule still stores the hidden description; no turn sends it."""
    items.hidden_subflow.description = "Monthly payroll"
    items.hidden_subflow.save(update_fields=["description"])
    SubGraphNode.objects.create(graph=items.flow, node_name="payroll", subgraph=items.hidden_subflow)
    conversation = FlowAssistantConversation.objects.create(
        flow_assistant=_assistant_of(items.flow, acme), user=support_user
    )
    FlowAssistantMessage.objects.create(
        conversation=conversation,
        message_index=0,
        role="system",
        content="Subflows:\n  - Payroll: Monthly payroll",
    )
    FlowAssistantMessage.objects.create(
        conversation=conversation, message_index=1, role="user", content="What runs here?"
    )

    sent = _reply(conversation, "What runs here?", [[TokenEvent(content="A flow."), DoneEvent()]])

    system_prompt = sent[0][0]
    assert system_prompt["role"] == "system"
    assert "Payroll" in system_prompt["content"]
    assert "Monthly payroll" not in str(sent)


# Transactional: the stream closes stale database connections, which a test transaction forbids.
@pytest.mark.django_db(transaction=True)
def test_a_flow_assistant_conversation_stores_no_detail_of_an_agent_its_owner_cannot_view(
    support_user, support_client, acme, items
):
    """Through the stream: the stored tool result, read back by the owner, names the agent only."""
    items.hidden_agent.instruction_list = [{"name": "ledger", "content": "Read the payroll ledger"}]
    items.hidden_agent.save(update_fields=["instruction_list"])
    node = TaskNode.objects.create(
        graph=items.flow, node_name="pay", agent_definition=items.hidden_agent
    )
    conversation = FlowAssistantConversation.objects.create(
        flow_assistant=_assistant_of(items.flow, acme), user=support_user
    )
    FlowAssistantMessage.objects.create(
        conversation=conversation, message_index=0, role="user", content="Explain node pay"
    )

    _reply(
        conversation,
        "Explain node pay",
        [
            [ToolCallEvent(id="call_1", name="get_node", args={"node_id": str(node.pk)}), DoneEvent()],
            [TokenEvent(content="It pays."), DoneEvent()],
        ],
    )
    read_back = support_client.get(
        f"/api/flow-assistants/{items.flow.id}/conversations/{conversation.id}/"
    )

    assert read_back.status_code == 200, read_back.content
    stored = read_back.content.decode()
    assert "Payroll agent" in stored
    assert "Read the payroll ledger" not in stored
    assert FlowAssistantMessage.objects.filter(conversation=conversation, role="tool").exists()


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
    assert "api_key_secret_id" in error_text(hidden.json())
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


# ---- version restore, flow fields, subflow usage, surfaces, Twilio ----


def _version_using(flow, subflow):
    """A version of `flow` holding a subflow node to `subflow`; the live flow then drops it."""
    node = SubGraphNode.objects.create(graph=flow, node_name="sub", subgraph=subflow)
    version = GraphVersioningService().save_version(graph=flow, name="with subflow")
    node.delete()
    return version


def _bring_back(client, version, route):
    version.graph.refresh_from_db()
    return client.post(
        f"/api/graph-versions/{version.id}/{route}/",
        {"save_version": version.graph.save_version},
        format="json",
    )


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["restore", "create-graph"])
def test_restore_refuses_a_subflow_the_restorer_cannot_run(
    support_client, support_role, items, route
):
    version = _version_using(items.flow, items.view_only_subflow)

    response = _bring_back(support_client, version, route)

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == [
        {
            "entity_type": "flow",
            "id": items.view_only_subflow.id,
            "name": "Order status",
            "action": "use",
        }
    ]
    assert not SubGraphNode.objects.filter(subgraph=items.view_only_subflow).exists()


@pytest.mark.django_db
def test_an_import_checks_its_references_once_whatever_the_number_of_nodes(
    support_user, acme, items
):
    """Every task node of the file reuses the agent "Order agent"; the agents' reference
    check runs once for the whole import (one query per kind), not once per node."""
    check_references = EntityReferenceGuard.assert_may_reference

    def reference_checks_of_importing(node_count):
        flow = Graph.objects.create(name=f"Triage {node_count}", org=acme)
        for index in range(node_count):
            TaskNode.objects.create(graph=flow, node_name=f"task {index}", agent_definition=items.agent)
        export_data = (
            ExportService(entity_registry)
            .export_entities(EntityType.GRAPH, [flow.id], policy=UNRESTRICTED_EXPORT_POLICY)
            .data
        )
        with patch.object(
            EntityReferenceGuard,
            "assert_may_reference",
            autospec=True,
            side_effect=check_references,
        ) as checks:
            id_mapper, _ = ImportService(entity_registry).import_data(
                export_data,
                EntityType.GRAPH,
                org_id=acme.id,
                user=support_user,
                effective_permissions=PermissionResolver().resolve(user=support_user, org_id=acme.id),
            )
        assert not id_mapper.was_created(EntityType.AGENT_DEFINITION, items.agent.pk)
        _, references = checks.call_args.args
        assert set(references["agent"]) == {items.agent.pk}
        return checks.call_count

    assert reference_checks_of_importing(1) == reference_checks_of_importing(3) == 1


def _tool_node(flow, tool):
    node = TaskNode.objects.create(graph=flow, node_name="tools")
    inline_surface = InlineSurface.objects.create(task_node=node)
    InlineSurfaceMcpTool.objects.create(inline_surface=inline_surface, mcp_tool=tool, mode="allow")
    return node


# A hidden item a flow's node can reference: the item, a node referencing it, and what the
# flow references of its kind.
HIDDEN_REFERENCES = {
    "subflow": (
        "hidden_subflow",
        lambda flow, item: SubGraphNode.objects.create(graph=flow, node_name="sub", subgraph=item),
        lambda flow: set(
            SubGraphNode.objects.filter(graph=flow).values_list("subgraph", flat=True)
        ),
    ),
    "agent": (
        "hidden_agent",
        lambda flow, item: TaskNode.objects.create(
            graph=flow, node_name="task", agent_definition=item
        ),
        lambda flow: set(
            TaskNode.objects.filter(graph=flow).values_list("agent_definition", flat=True)
        ),
    ),
    "MCP tool": (
        "hidden_mcp_tool",
        _tool_node,
        lambda flow: set(
            InlineSurfaceMcpTool.objects.filter(inline_surface__task_node__graph=flow).values_list(
                "mcp_tool", flat=True
            )
        ),
    ),
    "knowledge source": (
        "hidden_knowledge_source",
        lambda flow, item: KnowledgeNode.objects.create(
            graph=flow, node_name="docs", source_collection=item
        ),
        lambda flow: set(
            KnowledgeNode.objects.filter(graph=flow).values_list("source_collection", flat=True)
        ),
    ),
}


@pytest.mark.django_db
@pytest.mark.parametrize("reference", HIDDEN_REFERENCES)
@pytest.mark.parametrize("held_now", [False, True], ids=["new", "held"])
def test_restore_brings_back_a_hidden_item_only_where_the_flow_holds_it(
    support_client, items, reference, held_now
):
    """A hidden item the live flow no longer references comes back as a deleted one does;
    one the flow still references is kept: keeping a reference needs nothing."""
    attribute, add_node, referenced = HIDDEN_REFERENCES[reference]
    item = getattr(items, attribute)
    node = add_node(items.flow, item)
    version = GraphVersioningService().save_version(graph=items.flow, name="with the item")
    if not held_now:
        node.delete()

    response = _bring_back(support_client, version, "restore")

    assert response.status_code == 200, response.content
    assert referenced(items.flow) - {None} == ({item.pk} if held_now else set())
    assert "Payroll" not in response.content.decode()


@pytest.mark.django_db
def test_import_never_reuses_a_hidden_agent_it_matches(support_user, acme, items):
    """The file's agent matches the hidden "Payroll agent" by content; a new agent is created."""
    exported_flow = Graph.objects.create(name="Payroll run", org=acme)
    AgentNode.objects.create(
        graph=exported_flow, node_name="pay", agent_definition=items.hidden_agent
    )
    export_data = (
        ExportService(entity_registry)
        .export_entities(EntityType.GRAPH, [exported_flow.id], policy=UNRESTRICTED_EXPORT_POLICY)
        .data
    )

    id_mapper, _ = ImportService(entity_registry).import_data(
        export_data,
        EntityType.GRAPH,
        org_id=acme.id,
        user=support_user,
        effective_permissions=PermissionResolver().resolve(user=support_user, org_id=acme.id),
    )

    imported_flow = Graph.objects.get(pk=id_mapper.get_new_ids(EntityType.GRAPH)[0])
    imported_agent_id = imported_flow.agent_node_list.get().agent_definition_id
    assert imported_agent_id not in (None, items.hidden_agent.pk)
    assert id_mapper.was_created(EntityType.AGENT_DEFINITION, items.hidden_agent.pk)
    assert not AgentNode.objects.filter(
        graph=imported_flow, agent_definition=items.hidden_agent
    ).exists()


@pytest.mark.django_db
def test_versioning_a_hidden_or_foreign_flow_answers_like_a_missing_one(support_client, items, beta):
    foreign = Graph.objects.create(name="Beta flow", org=beta)

    def save_version(flow_id):
        return support_client.post(
            "/api/graph-versions/", {"graph_id": flow_id, "name": ""}, format="json"
        )

    hidden = save_version(items.hidden_subflow.id)

    assert hidden.status_code == 400, hidden.content
    assert "graph_id" in hidden.content.decode()
    assert without_digits(hidden) == without_digits(save_version(foreign.id))
    assert without_digits(hidden) == without_digits(save_version(MISSING_ID))


@pytest.mark.django_db
def test_subflow_usage_names_a_hidden_parent_without_its_id(support_client, items):
    SubGraphNode.objects.create(graph=items.flow, node_name="sub", subgraph=items.runnable_subflow)
    SubGraphNode.objects.create(
        graph=items.hidden_subflow, node_name="sub", subgraph=items.runnable_subflow
    )

    response = support_client.get(f"/api/graphs/{items.runnable_subflow.id}/subflow-usage/")

    assert response.status_code == 200, response.content
    assert response.json() == {
        "parent_flow_ids": [items.flow.id],
        "parent_flows": [
            {"id": items.flow.id, "name": "Support flow"},
            {"id": None, "name": "Payroll"},
        ],
    }


@pytest.mark.django_db
def test_patching_a_surface_keeps_its_hidden_tool(support_client, acme, items):
    surface = Surface.objects.create(name="Triage", org=acme)
    SurfaceMcpTool.objects.create(surface=surface, mcp_tool=items.hidden_mcp_tool, mode="allow")

    response = support_client.patch(
        f"/api/surfaces/{surface.id}/",
        {
            "name": "Triage 2",
            "mcp_tools": [{"mcp_tool": items.hidden_mcp_tool.id, "mode": "allow"}],
        },
        format="json",
    )

    assert response.status_code == 200, response.content
    assert list(surface.mcp_tools.values_list("mcp_tool", flat=True)) == [items.hidden_mcp_tool.id]
    assert response.json()["mcp_tools"][0]["reference_names"] == {"mcp_tool": "Payroll API"}


@pytest.mark.django_db
def test_twilio_lookup_needs_use_on_the_secret(support_client, items):
    def look_up(secret_id):
        return support_client.get(
            "/api/twilio-channels/phone-numbers/",
            {"sid": "AC" + "0" * 32, "auth_token_secret_id": secret_id},
        )

    view_only = look_up(items.secret.id)
    hidden = look_up(items.hidden_secret.id)

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == [
        {"entity_type": "secret", "id": items.secret.id, "name": "Orders key", "action": "use"}
    ]
    assert hidden.status_code == 400, hidden.content
    assert without_digits(hidden) == without_digits(look_up(MISSING_ID))
