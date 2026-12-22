"""Shared helpers for the per-item permission tests: stored items of every kind, roles, clients.

Star-imported by the test modules next to `tests.rbac_cross_org_fixtures`, whose
`client_as` and `admin_acme` the fixtures here build on.
"""

import re
import uuid
from types import SimpleNamespace

import pytest
from agents.models import AgentDefinition
from django.db.models import F
from django.utils import timezone
from rest_framework.test import APIClient

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role, RolePermission
from tables.services.storage_service.access import StoragePathAccess
from tables.models import (
    DocumentMetadata,
    Graph,
    PythonCode,
    Secret,
    Session,
    SourceCollection,
    StorageFile,
    WebhookTrigger,
)
from tables.models.graph_models import (
    AgentNode,
    AgentNodeTask,
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    DecisionTableNode,
    Edge,
    EndNode,
    FileExtractorNode,
    GraphNote,
    GraphSessionMessage,
    GraphVersion,
    KnowledgeNode,
    PythonNode,
    ScheduleTriggerNode,
    StartNode,
    SubGraphNode,
    TaskNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.models.knowledge_models import (
    BaseRagType,
    GraphRag,
    NaiveRag,
    NaiveRagChunk,
    NaiveRagDocumentConfig,
)
from tables.services.storage_service.db_sync import StorageFileSync
from tools.models import McpTool, PythonCodeTool
from tests.knowledge_content import stored_document_content
from tests.error_envelope import error_context

# Only these reach a module that star-imports this one.
__all__ = [
    "CHILD_ROUTES",
    "ITEM_FACTORIES",
    "NODE_ROUTES",
    "admin_client",
    "assert_tells_of_hidden_items_without_a_number",
    "assert_use_denied",
    "client_of",
    "give_rule",
    "make_python_tool",
    "make_role",
    "stocked",
    "store",
]


def make_role(org, name, auto_grant_off=(), **default_actions):
    """Store a custom role with these Default Actions and the computed mask in step with them.

    `auto_grant_off` names the resource types whose new-items setting is off.
    """
    role = Role.objects.create(name=name, org=org, is_built_in=False)
    for resource_type, mask in default_actions.items():
        RolePermission.objects.create(
            role=role,
            resource_type=resource_type,
            permissions=mask,
            allowed_permissions=mask,
            auto_grant_new_entities=resource_type not in auto_grant_off,
        )
    return role


def give_rule(role, item, actions):
    """Store the role's own rule on the item and widen the computed mask, as saving a role does."""
    kind = kind_for_model(type(item))
    kind.rule_model.objects.create(role=role, **{kind.link_field: item}, permissions=int(actions))
    RolePermission.objects.filter(role=role, resource_type=kind.resource_type.value).update(
        allowed_permissions=F("allowed_permissions").bitor(int(actions))
    )


def assert_use_denied(response, *secrets):
    """The write was refused once, naming exactly these secrets: ones the caller may view and lacks Use on."""
    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "secret", "id": secret.id, "name": secret.name, "action": "use"}
        for secret in secrets
    ]


def client_of(user, org):
    """Return a client of `user` acting in `org`, for code that cannot take a fixture."""
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def admin_client(client_as, admin_acme):
    """A client of the built-in Org Admin of Acme."""
    return client_as(admin_acme)


def store(org, *paths):
    """Put files and folders (paths ending with "/") into storage the way an upload does."""
    StorageFileSync.on_bulk_upload(
        org.id,
        files=[(path, 1) for path in paths if not path.endswith("/")],
        folders=[path for path in paths if path.endswith("/")],
    )
    return [StorageFile.objects.get(org=org, path=path) for path in paths]


def make_python_tool(name, **fields):
    code = PythonCode.objects.create(
        code="def main(): return 1", entrypoint="main", global_kwargs={}
    )
    return PythonCodeTool.objects.create(name=name, description="", python_code=code, **fields)


# One minimal stored item per kind, by the kind's code; a new kind fails the tests that
# go over the registry until it gets its line.
ITEM_FACTORIES = {
    "flow": lambda org, name: Graph.objects.create(name=name, org=org),
    "agent": lambda org, name: AgentDefinition.objects.create(name=name, org=org),
    "python_tool": lambda org, name: make_python_tool(name, org=org),
    "mcp_tool": lambda org, name: McpTool.objects.create(
        name=name, org=org, transport="https://example.com/mcp", tool_name="search"
    ),
    "knowledge_source": lambda org, name: SourceCollection.objects.create(
        collection_name=name, org=org
    ),
    "secret": lambda org, name: Secret.objects.create(name=name, value="ciphertext", org=org),
    "file": lambda org, name: store(org, name)[0],
}


def stocked(org, name):
    """A collection with a document, a naive RAG configuring and chunking it, and a graph RAG."""
    collection = SourceCollection.objects.create(collection_name=name, org=org)
    document = DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=stored_document_content(f"{name} text".encode(), org_id=org.id),
        file_name=f"{name}.txt",
        file_type="txt",
        file_size=12,
    )
    naive_rag = NaiveRag.objects.create(
        base_rag_type=BaseRagType.objects.create(
            rag_type=BaseRagType.RagType.NAIVE, source_collection=collection
        )
    )
    # A signal configures every document of the collection for a new naive RAG.
    config = NaiveRagDocumentConfig.objects.get(naive_rag=naive_rag, document=document)
    NaiveRagChunk.objects.create(
        naive_rag_document_config=config, text=f"{name} chunk", chunk_index=0, token_count=2
    )
    graph_rag = GraphRag.objects.create(
        base_rag_type=BaseRagType.objects.create(
            rag_type=BaseRagType.RagType.GRAPH, source_collection=collection
        )
    )
    return SimpleNamespace(
        collection=collection,
        document=document,
        naive_rag=naive_rag,
        config=config,
        graph_rag=graph_rag,
    )


def _python_code():
    return PythonCode.objects.create(code="def main(**kwargs): return None")


def _agent_node_task(flow):
    agent_node = AgentNode.objects.create(graph=flow, node_name="agent")
    return AgentNodeTask.objects.create(agent_node=agent_node, name="task", order=0)


def _webhook_trigger_node(flow):
    trigger = WebhookTrigger.objects.create(path=f"hook-{flow.id}", org=flow.org)
    return WebhookTriggerNode.objects.create(
        graph=flow, node_name="hook", python_code=_python_code(), webhook_trigger=trigger
    )


# Every node route, with a row of it stored in a flow.
NODE_ROUTES = {
    "pythonnodes": lambda flow: PythonNode.objects.create(
        graph=flow, node_name="code", python_code=_python_code()
    ),
    "file-extractor-nodes": lambda flow: FileExtractorNode.objects.create(
        graph=flow, node_name="extract"
    ),
    "knowledge-nodes": lambda flow: KnowledgeNode.objects.create(graph=flow),
    "audio-transcription-nodes": lambda flow: AudioTranscriptionNode.objects.create(
        graph=flow, node_name="transcribe"
    ),
    "startnodes": lambda flow: StartNode.objects.create(graph=flow),
    "endnodes": lambda flow: EndNode.objects.create(graph=flow, output_map={}),
    "subgraph-nodes": lambda flow: SubGraphNode.objects.create(graph=flow, node_name="sub"),
    "tasknodes": lambda flow: TaskNode.objects.create(graph=flow, node_name="task"),
    "agentnodes": lambda flow: AgentNode.objects.create(graph=flow, node_name="agent"),
    "agentnodetasks": _agent_node_task,
    "edges": lambda flow: Edge.objects.create(graph=flow, start_node_id=1, end_node_id=2),
    "decision-table-node": lambda flow: DecisionTableNode.objects.create(
        graph=flow, node_name="decide"
    ),
    "classification-decision-table-node": lambda flow: (
        ClassificationDecisionTableNode.objects.create(graph=flow, node_name="classify")
    ),
    "webhook-trigger-nodes": _webhook_trigger_node,
    "telegram-trigger-nodes": lambda flow: TelegramTriggerNode.objects.create(
        graph=flow, node_name="telegram"
    ),
    "graph-notes": lambda flow: GraphNote.objects.create(graph=flow, content="note"),
    "schedule-trigger-nodes": lambda flow: ScheduleTriggerNode.objects.create(
        graph=flow, node_name="schedule"
    ),
}


def _session_message(flow):
    session = Session.objects.create(graph=flow, status=Session.SessionStatus.END)
    return GraphSessionMessage.objects.create(
        session=session, created_at=timezone.now(), message_data={}, uuid=uuid.uuid4()
    )


# The node routes and the other rows that follow a flow, for the hidden-is-missing check.
CHILD_ROUTES = {
    **NODE_ROUTES,
    "graph-session-messages": _session_message,
    "graph-versions": lambda flow: GraphVersion.objects.create(
        graph=flow, org=flow.org, name="v1", snapshot={}
    ),
    "sessions": lambda flow: Session.objects.create(graph=flow, status=Session.SessionStatus.END),
}


def unrestricted_storage_access(org_id: int) -> StoragePathAccess:
    """The storage access of code acting for the organization itself: every action, everywhere."""
    return StoragePathAccess(
        EntityPermissionResolver(EffectivePermissions(is_superadmin=True, role=None), org_id)
    )


def rows_of(response):
    """The rows of a list response, paginated or not."""
    body = response.json()
    return body["results"] if isinstance(body, dict) and "results" in body else body


def without_digits(response):
    """Status and body with every digit blanked, for answers that repeat the id they were asked about."""
    return response.status_code, re.sub(r"\d", "", response.content.decode())


def assert_tells_of_hidden_items_without_a_number(line, told_before_hidden):
    """The line starts with `told_before_hidden` (the part about items the reader can view,
    counted), then tells of the hidden items as ones "you don't have access to", never with
    a number."""
    assert line.startswith(told_before_hidden), line
    about_hidden = line[len(told_before_hidden) :]
    assert "you don't have access to" in about_hidden, line
    assert "can't see" not in line, line
    assert not re.search(r"\d", about_hidden), line


def denied(item, action):
    """The `denied_entities` of a refusal of `action` on `item`, which the caller can view."""
    kind = kind_for_model(type(item))
    return [
        {
            "entity_type": kind.code,
            "id": item.pk,
            "name": getattr(item, kind.name_field),
            "action": action,
        }
    ]
