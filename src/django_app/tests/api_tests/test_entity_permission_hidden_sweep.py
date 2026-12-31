"""Every route that names an item of the six kinds answers for a hidden item exactly as for a missing one.

The custom role "Support" holds every action by default on every resource type, so no
type-level check refuses anything. Its own rule with no actions hides one item of each
kind, live ("payroll") and in the recycle bin ("binned-payroll"): a flow, an agent, a
python tool, an MCP tool, a knowledge source, a secret, and the folder "payroll/" with
the file "payroll/report.csv". A route that names a hidden item, or a child of one, must
answer exactly as it answers once that item is deleted: the same status and the same
body, for every method the route accepts (HEAD runs GET, so it is not sent apart). The
hidden item must also come out of its requests unchanged.

Each request is also sent for the visible twin ("open") as a control: its answer must
differ from the missing one, or the request never reached the item (an invalid body,
a filter the route ignores) and the comparison would prove nothing.

Every route of the root URLconf is swept, allow-listed with a reason, or out of scope
with a reason; a new route in none of the three fails `test_every_route_is_classified`.
The sweep covers the item a route addresses (in its path, query or body). References
from one item to another inside a write body are pinned by
`test_entity_permission_references.py`, and the "#N" names of writes into a hidden
name by `storage_tests/test_entity_permissions_files.py`.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from urllib.parse import urlencode

import pytest
from agents.models import Surface
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import CASCADE
from django_filters import ModelChoiceFilter, ModelMultipleChoiceFilter
from django_filters.rest_framework import DjangoFilterBackend
from django.urls import get_resolver, reverse
from django.urls.resolvers import URLPattern, URLResolver

from rbac.access.entity_permissions.registry import ENTITY_PERMISSION_KINDS
from rbac.identity.tickets import sse_ticket_service
from rbac.models import Organization, OrganizationUser
from rbac.models.enums import Permission, ResourceType
from realtime.models import ConversationRecording, RealtimeAgentChat, RealtimeAgentDefinition, RealtimeChannel
from import_export.enums import EntityType
from import_export.registry import entity_registry
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import (
    GraphStorageFilePermission,
    PythonCode,
    PythonNode,
    StorageFile,
)
from tables.models.flow_assistant_models import FlowAssistant, FlowAssistantConversation
from tables.models.graph_models import (
    GraphOrganization,
    GraphOrganizationUser,
    GraphVersion,
)
from knowledge.models import NaiveRagChunk
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.storage_service.db_sync import StorageFileSync
from tables.services.storage_service.manager import StorageManager
from tables.services.storage_service.path_utils import storage_key
from tests.entity_permission_fixtures import (
    CHILD_ROUTES,
    ITEM_FACTORIES,
    client_of,
    give_rule,
    make_role,
    stocked,
    store,
)
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.knowledge_content import InMemoryKnowledgeBucket
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend

pytestmark = pytest.mark.django_db

EVERY_ACTION = int(
    Permission.CREATE
    | Permission.READ
    | Permission.UPDATE
    | Permission.DELETE
    | Permission.EXPORT
    | Permission.USE
    | Permission.LIST
)
# The order requests are sent in: a control DELETE must not remove the item before the
# control GET of the same route reads it.
METHOD_ORDER = ("options", "get", "post", "put", "patch", "delete")
_HANDLERS = ("get", "post", "put", "patch", "delete")
_JOB_ID = r'"job_id":\s*"[0-9a-f-]{36}"'


# ---- the route inventory ----


def _walk(patterns, prefix=""):
    for entry in patterns:
        if isinstance(entry, URLResolver):
            yield from _walk(entry.url_patterns, prefix + str(entry.pattern))
        elif isinstance(entry, URLPattern):
            yield prefix + str(entry.pattern), entry


def _route_inventory() -> tuple[dict[str, URLPattern], set[str]]:
    """Every route of the root URLconf by its name, and the names two paths share.

    The format-suffix copies are left out.
    """
    routes, paths, shared_names = {}, {}, set()
    for path, pattern in _walk(get_resolver().url_patterns):
        if "format" in pattern.pattern.regex.groupindex:
            continue
        name = pattern.name or path
        if paths.setdefault(name, path) != path:
            shared_names.add(name)
        routes.setdefault(name, pattern)
    return routes, shared_names


def _methods_of(pattern: URLPattern) -> list[str]:
    callback = pattern.callback
    actions = getattr(callback, "actions", None)
    if actions is not None:
        accepted = set(actions) & set(callback.cls.http_method_names)
    else:
        view_class = callback.view_class
        accepted = {
            method
            for method in _HANDLERS
            if method in view_class.http_method_names and hasattr(view_class, method)
        }
    return [method for method in METHOD_ORDER if method in accepted | {"options"}]


# ---- how a route names an item ----


@dataclass(frozen=True)
class _Request:
    kwargs: dict = field(default_factory=dict)
    query: dict = field(default_factory=dict)
    body: Any = None
    multipart: bool = False


def _pk(world, root):
    return root.pk


@dataclass(frozen=True)
class _Case:
    """How one route names an item of `kind`.

    `names` turns a stored root item into the value the request carries (its id, a
    child's id, a path, or a dict of them); `ask` builds the request for a method from
    that value, or answers None for a method that names no item (a plain list next to
    a create). `binned` asks about roots in the recycle bin. `no_control` says why the
    visible twin is not asked. A `stream` is an event stream: each request carries a
    fresh one-shot SSE ticket. `remove` deletes what the value names when deleting the
    root does not (a row the root points at). `state` reads what else of the hidden
    item its requests must leave unchanged, besides the item itself.
    """

    kind: str
    ask: Callable[[Any, str], _Request | None]
    names: Callable[[SimpleNamespace, Any], Any] = _pk
    binned: bool = False
    no_control: str = ""
    masks: tuple[str, ...] = ()
    stream: bool = False
    remove: Callable[[Any], None] | None = None
    state: Callable[[SimpleNamespace, Any], Any] | None = None


def _child(route):
    return lambda world, root: CHILD_ROUTES[route](root).pk


def _flow_holding(route):
    """The flow, once a row of `route` is stored in it: a list filtered by it is not empty."""

    def names(world, root):
        CHILD_ROUTES[route](root)
        return root.pk

    return names


def _detail(kind, names=_pk, kwarg="pk", bodies=None, query=None, multipart=False, **options):
    """A route with the item in its path.

    `names` gives the value, or a dict of the path parameters (keys starting with "_"
    are for the body only); `bodies` the body of a write method, or a function of the
    value; `query` the query of a read.
    """
    bodies = bodies or {}

    def ask(value, method):
        if isinstance(value, dict):
            kwargs = {key: item for key, item in value.items() if not key.startswith("_")}
        else:
            kwargs = {kwarg: value}
        body = bodies.get(method)
        body = body(value) if callable(body) else body
        return _Request(kwargs, query=query or {}, body=body, multipart=multipart)

    return _Case(kind, ask, names, **options)


def _listing(kind, names=_pk, filter_by=None, create=None, **options):
    """A list route: `filter_by` is the query parameter GET filters by, `create` the POST body."""

    def ask(value, method):
        if method in ("get", "options"):
            return _Request(query={filter_by: value}) if filter_by else None
        if method == "post":
            return _Request(body=create(value)) if create else None
        raise AssertionError(f"no request for {method}")

    return _Case(kind, ask, names, **options)


def _body(kind, build, names=_pk, **options):
    """A route with the item in its body (or, for GET, its query)."""

    def ask(value, method):
        if method in ("get", "options"):
            return _Request(query=build(value))
        return _Request(body=build(value))

    return _Case(kind, ask, names, **options)


def _ids(value):
    return {"ids": [value]}


# Names of children, built under the root each request is about.
def _stock(part):
    return lambda world, root: getattr(world.stocks[root.pk], part).pk


def _naive_rag_config(config_kwarg):
    def names(world, root):
        stock = world.stocks[root.pk]
        return {"naive_rag_id": stock.naive_rag.pk, config_kwarg: stock.config.pk}

    return names


def _graph_rag_and(kwarg, value):
    return lambda world, root: {"pk": world.stocks[root.pk].graph_rag.pk, kwarg: value}


def _graph_rag_document(world, root):
    stock = world.stocks[root.pk]
    return {"pk": stock.graph_rag.pk, "document_id": stock.document.pk}


def _graph_organization(world, root):
    return GraphOrganization.objects.create(graph=root).pk


def _graph_organization_user(world, root):
    return GraphOrganizationUser.objects.create(graph=root, organization_user=world.membership).pk


def _realtime_part(world, root):
    return RealtimeAgentDefinition.objects.create(agent_definition=root).pk


def _owned_surface(world, root):
    return Surface.objects.create(name=f"Surface of {root.name}", org=root.org, owner_agent=root).pk


def _binned_owned_surface(world, root):
    surface = Surface.objects.create(
        name=f"Binned surface of {root.name}", org=root.org, owner_agent=root
    )
    move_to_recycle_bin(surface, None)
    return surface.pk


def _realtime_chat(world, root):
    part = RealtimeAgentDefinition.objects.create(agent_definition=root)
    return RealtimeAgentChat.objects.create(
        rt_agent_definition=part, connection_key=f"chat-{root.pk}"
    ).pk


def _realtime_part_with_a_chat(world, root):
    return RealtimeAgentChat.objects.get(pk=_realtime_chat(world, root)).rt_agent_definition_id


def _recording(world, root):
    return ConversationRecording.objects.create(
        rt_agent_chat_id=_realtime_chat(world, root),
        file="recordings/sweep.wav",
        recording_type=ConversationRecording.RecordingType.INBOUND,
    ).pk


def _chat_with_a_recording(world, root):
    return ConversationRecording.objects.get(pk=_recording(world, root)).rt_agent_chat_id


def _python_code_of_node(world, root):
    return CHILD_ROUTES["pythonnodes"](root).python_code_id


def _python_code_of_tool(world, tool):
    return tool.python_code_id


def _remove_python_code(code_id):
    PythonCode.objects.filter(pk=code_id).delete()


def _agent_node_with_a_task(world, root):
    return CHILD_ROUTES["agentnodetasks"](root).agent_node_id


def _session_with_a_message(world, root):
    return CHILD_ROUTES["graph-session-messages"](root).session_id


def _flow_and_webhook_node(world, root):
    return {"_flow": root.pk, "_node": CHILD_ROUTES["webhook-trigger-nodes"](root).pk}


def _flow_and_node(world, root):
    return {"pk": root.pk, "_node": CHILD_ROUTES["pythonnodes"](root).pk}


def _flow_and_export(world, root):
    """The flow, and an export of one python node of the visible flow to import into it."""
    node = CHILD_ROUTES["pythonnodes"](world.roots["flow"].visible)
    export = GraphPartialExportService(entity_registry).export(
        [NodeRef(entity_type=EntityType.PYTHON_NODE, node_id=node.id)],
        org_id=world.org.id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    return {"pk": root.pk, "_export": export.data}


def _node_file(value):
    return {"file": data_to_json_file(data=value["_export"], filename="nodes.json")}


def _chunk(world, root):
    return NaiveRagChunk.objects.get(naive_rag_document_config=world.stocks[root.pk].config).pk


def _document_into_visible_collection(world, root):
    target = world.roots["knowledge_source"].visible
    return {"_document": world.stocks[root.pk].document.pk, "_target": target.pk}


def _visible_document_into(world, root):
    source = world.roots["knowledge_source"].visible
    return {"_document": world.stocks[source.pk].document.pk, "_target": root.pk}


def _document_copy(value):
    return {"document_ids": [value["_document"]], "collection_id": value["_target"]}


def _session(world, root):
    return CHILD_ROUTES["sessions"](root).pk


def _conversation(world, root):
    assistant = FlowAssistant.objects.create(graph=root)
    conversation = FlowAssistantConversation.objects.create(
        flow_assistant=assistant, user=world.user
    )
    return {"graph_id": root.pk, "conversation_id": conversation.pk}


def _channel(world, root):
    part = RealtimeAgentDefinition.objects.create(agent_definition=root)
    return RealtimeChannel.objects.create(
        org=root.org, name=f"Line of {root.name}", realtime_agent_definition=part
    ).pk


def _binned_channel(world, root):
    channel = RealtimeChannel.objects.get(pk=_channel(world, root))
    move_to_recycle_bin(channel, None)
    return channel.pk


def _realtime_part_with_a_channel(world, root):
    return RealtimeChannel.objects.get(pk=_channel(world, root)).realtime_agent_definition_id


def _remove_channel(channel_id):
    # The link to the realtime part is cleared when the agent goes, so the channel itself goes.
    RealtimeChannel.all_objects.filter(pk=channel_id).delete()


def _remove_surface(surface_id):
    Surface._base_manager.filter(pk=surface_id).delete()


def _file(world, folder):
    return f"{folder.path}report.csv"


def _folder(world, folder):
    return folder.path.rstrip("/")


# The node routes: each node's detail route and its list route, whose POST creates a
# node in the flow its body names. Only these list routes filter by flow.
_NODE_LIST_FILTERS_BY_FLOW = {
    "decisiontablenode",
    "classificationdecisiontablenode",
    "webhooktriggernode",
    "scheduletriggernode",
}
_NODE_ROUTES = {
    "pythonnode": ("pythonnodes", lambda flow: {
        "graph": flow, "node_name": "code",
        "python_code": {"code": "def main(): ...", "entrypoint": "main"},
    }),
    "fileextractornode": ("file-extractor-nodes", lambda flow: {"graph": flow, "node_name": "x"}),
    "knowledgenode": ("knowledge-nodes", lambda flow: {"graph": flow, "node_name": "k"}),
    "audiotranscriptionnode": (
        "audio-transcription-nodes", lambda flow: {"graph": flow, "node_name": "t"}
    ),
    "startnode": ("startnodes", lambda flow: {"graph": flow}),
    "endnode": ("endnodes", lambda flow: {"graph": flow, "output_map": {}}),
    "subgraphnode": ("subgraph-nodes", lambda flow: {"graph": flow, "node_name": "sub"}),
    "tasknode": ("tasknodes", lambda flow: {"graph": flow, "node_name": "task"}),
    "agentnode": ("agentnodes", lambda flow: {"graph": flow, "node_name": "agent"}),
    "edge": ("edges", lambda flow: {
        "graph": flow, "start_node_id": 1, "end_node_id": 2, "metadata": {}
    }),
    "decisiontablenode": (
        "decision-table-node", lambda flow: {"graph": flow, "node_name": "d", "condition_groups": []}
    ),
    "classificationdecisiontablenode": (
        "classification-decision-table-node", lambda flow: {"graph": flow, "node_name": "c"}
    ),
    "webhooktriggernode": ("webhook-trigger-nodes", lambda flow: {
        "graph": flow, "node_name": "hook",
        "python_code": {"code": "def main(): ...", "entrypoint": "main"},
    }),
    "telegramtriggernode": (
        "telegram-trigger-nodes", lambda flow: {"graph": flow, "node_name": "telegram"}
    ),
    "graphnote": ("graph-notes", lambda flow: {"graph": flow, "content": "note"}),
    "scheduletriggernode": ("schedule-trigger-nodes", lambda flow: {
        "graph": flow, "node_name": "schedule"
    }),
}  # fmt: skip

_NO_TELEGRAM = "the visible node's webhook would be sent to Telegram"
_NO_RUN = "the visible flow would start a run, which needs object storage"
_NO_LLM = "the visible item would be sent to an LLM"

SWEPT: dict[str, _Case | tuple[_Case, ...]] = {
    # ---- flows ----
    "graphs-detail": _detail("flow", bodies={"put": {"name": "x"}, "patch": {"name": "x"}}),
    "graphs-delete-by-uuid": _detail("flow", names=lambda w, root: root.uuid, kwarg="graph_uuid"),
    "graphs-bulk-delete": _body("flow", _ids),
    "graphs-bulk-restore": _body("flow", _ids, binned=True),
    "graphs-export-jobs": _body("flow", _ids, masks=(_JOB_ID,)),
    "graphs-copy": _detail("flow", bodies={"post": {}}),
    "graphs-partial-export-jobs": _detail(
        "flow", names=_flow_and_node,
        bodies={"post": lambda value: {"python_node_list": [value["_node"]]}}, masks=(_JOB_ID,),
    ),  # fmt: skip
    "graphs-partial-import": _detail(
        "flow", names=_flow_and_export, bodies={"post": _node_file}, multipart=True
    ),
    "graphs-recycle-bin-contents": _detail("flow", binned=True),
    "graphs-restore": _detail("flow", binned=True),
    "graphs-save-flow": _detail("flow", bodies={"post": {"save_version": 0}}),
    "graphs-subflow-usage": _detail("flow"),
    "graphs-run-check": _detail("flow"),
    "graphs-storage-access-summary": _detail("flow"),
    "graphs-storage-access-preview": _detail(
        "flow", bodies={"post": {"storage_file_permissions": []}}
    ),
    "graphs-light-detail": _detail("flow"),
    "approver-candidates": _detail("flow", kwarg="graph_id"),
    "graph-my-view-settings": _detail("flow", kwarg="graph_id", bodies={"put": {"settings": {}}}),
    **{
        f"{basename}-detail": _detail("flow", names=_child(route))
        for basename, (route, _) in _NODE_ROUTES.items()
    },
    **{
        f"{basename}-list": _listing(
            "flow", names=_flow_holding(route), filter_by="graph", create=create
        )
        if basename in _NODE_LIST_FILTERS_BY_FLOW
        else _listing("flow", create=create)
        for basename, (route, create) in _NODE_ROUTES.items()
    },
    "tasknode-combine": _detail("flow", names=_child("tasknodes")),
    "agentnode-combine": _detail("flow", names=_child("agentnodes")),
    "agentnodetask-detail": _detail("flow", names=_child("agentnodetasks")),
    "agentnodetask-list": _listing(
        "flow", names=_agent_node_with_a_task, filter_by="agent_node",
        create=lambda node: {"agent_node": node, "name": "task", "order": 0},
    ),  # fmt: skip
    "graphsessionmessage-detail": _detail("flow", names=_child("graph-session-messages")),
    "graphsessionmessage-list": _listing(
        "flow", names=_session_with_a_message, filter_by="session_id"
    ),
    "graph-versions-detail": _detail("flow", names=_child("graph-versions")),
    "graph-versions-list": _listing(
        "flow", names=_flow_holding("graph-versions"), filter_by="graph_id",
        create=lambda flow: {"graph_id": flow, "name": "v2"},
    ),  # fmt: skip
    "graph-versions-all": _listing(
        "flow", names=_flow_holding("graph-versions"), filter_by="graph_id"
    ),
    "graph-versions-bulk-delete": _body("flow", _ids, names=_child("graph-versions")),
    "graph-versions-create-graph": _detail("flow", names=_child("graph-versions"), bodies={"post": {}}),
    "graph-versions-preview": _detail("flow", names=_child("graph-versions")),
    "graph-versions-restore": _detail("flow", names=_child("graph-versions"), bodies={"post": {"save_version": 0}}),
    "session-detail": _detail("flow", names=_session),
    "session-get-session-warnings": _detail("flow", names=_session),
    "session-output-files": _detail("flow", names=_session),
    "session-list": _listing("flow", names=_flow_holding("sessions"), filter_by="graph_id"),
    "session-bulk-delete": _body("flow", _ids, names=_session),
    "session-export-jobs": _body("flow", _ids, names=_session, masks=(_JOB_ID,)),
    "get-updates": _detail("flow", names=_session, kwarg="session_id"),
    "stop-session": _detail("flow", names=_session, kwarg="session_id"),
    "run-session-subscribe": _detail("flow", names=_session, kwarg="session_id", stream=True),
    "session-statuses": _listing(
        "flow", names=_flow_holding("sessions"), filter_by="graph_id"
    ),
    "run-session": _body("flow", lambda flow: {"graph_id": flow}, no_control=_NO_RUN),
    "run-session-test": _body("flow", lambda value: {
        "graph_id": value["_flow"], "node_type": "webhook-trigger", "node_id": value["_node"],
        "payload": {},
    }, names=_flow_and_webhook_node, no_control=_NO_RUN),  # fmt: skip
    "run-python-code": (
        _body(
            "flow", lambda code: {"python_code_id": code}, names=_python_code_of_node,
            remove=_remove_python_code,
            no_control="the visible node's code would be sent to the sandbox",
        ),
        _body(
            "python_tool", lambda code: {"python_code_id": code}, names=_python_code_of_tool,
            remove=_remove_python_code,
            no_control="the visible tool's code would be sent to the sandbox",
        ),
        _body(
            "python_tool", lambda code: {"python_code_id": code}, names=_python_code_of_tool,
            binned=True, remove=_remove_python_code,
            no_control="the visible tool's code would be sent to the sandbox",
        ),
    ),  # fmt: skip
    "python-node-last-session-input": _detail("flow", names=_child("pythonnodes")),
    "telegramtriggernode-register-webhook": _detail(
        "flow", names=_child("telegram-trigger-nodes"), bodies={"post": {}}, no_control=_NO_TELEGRAM
    ),
    "telegramtriggernode-webhook-info": _detail(
        "flow", names=_child("telegram-trigger-nodes"), no_control=_NO_TELEGRAM
    ),
    "classificationdecisiontablenode-explain": _detail(
        "flow", names=_child("classification-decision-table-node"), bodies={"post": {
            "llm_config": 1, "table": {"node_name": "c"},
            "blocks": [{"id": "b1", "block": "condition"}],
        }}, no_control=_NO_LLM,
    ),  # fmt: skip
    "classificationdecisiontablenode-explanations": _detail(
        "flow", names=_child("classification-decision-table-node"),
        bodies={"put": {"save_version": 0, "explanations": {}}},
    ),  # fmt: skip
    "classificationdecisiontablenode-export-jobs": _body(
        "flow", _ids, names=_child("classification-decision-table-node"), masks=(_JOB_ID,)
    ),
    "graphorganization-detail": _detail("flow", names=_graph_organization),
    "graphorganizationuser-detail": _detail("flow", names=_graph_organization_user),
    "flow-assistant-config": _detail("flow", kwarg="graph_id", bodies={"patch": {}}),
    "flow-assistant-conversations": _detail("flow", kwarg="graph_id", bodies={"post": {}}),
    "flow-assistant-conversation": _detail("flow", names=_conversation),
    "flow-assistant-send-message": _detail(
        "flow", names=_conversation, bodies={"post": {"message": "hi"}}, no_control=_NO_LLM
    ),
    "flow-assistant-cancel": _detail("flow", names=_conversation, bodies={"post": {}}),
    "flow-assistant-stream": _detail("flow", names=_conversation, stream=True),
    # ---- agents ----
    "agentdefinition-detail": _detail(
        "agent", bodies={"put": {"name": "x"}, "patch": {"name": "x"}}
    ),
    "agentdefinition-copy": _detail("agent", bodies={"post": {}}),
    "agentdefinition-recycle-bin-contents": _detail("agent", binned=True),
    "agentdefinition-restore": _detail("agent", binned=True),
    "agentdefinition-bulk-restore": _body("agent", _ids, binned=True),
    "agentdefinition-export-jobs": _body("agent", _ids, masks=(_JOB_ID,)),
    "realtimeagentdefinition-detail": _detail("agent", names=_realtime_part),
    "realtimeagentdefinition-list": _listing(
        "agent", create=lambda agent: {"agent_definition": agent}
    ),
    "surface-detail": _detail("agent", names=_owned_surface, bodies={"patch": {"name": "x"}}),
    "surface-usage": _detail("agent", names=_owned_surface),
    "surface-recycle-bin-contents": _detail("agent", names=_binned_owned_surface),
    "surface-restore": (
        _detail("agent", names=_binned_owned_surface),
        # The owner is in the bin too: judged as if restored, it is still hidden.
        _detail("agent", names=_binned_owned_surface, binned=True),
    ),
    "surface-bulk-restore": _body("agent", _ids, names=_binned_owned_surface),
    "surface-recycle-bin": _Case(
        "agent", lambda value, method: _Request(), names=_binned_owned_surface,
        remove=_remove_surface,
        no_control="a list names no item: the visible surface is listed before and after",
    ),  # fmt: skip
    "surface-combine": _body(
        "agent", lambda surface: {"surface_ids": [surface]}, names=_owned_surface
    ),
    "surface-list": _listing(
        "agent", create=lambda agent: {"name": "Owned", "owner_agent": agent}
    ),
    "init-realtime": _body(
        "agent", lambda agent: {"agent_definition_id": agent},
        no_control="the visible agent would open a realtime session",
    ),  # fmt: skip
    "realtimeagentchat-detail": _detail("agent", names=_realtime_chat),
    "realtimeagentchat-list": _listing(
        "agent", names=_realtime_part_with_a_chat, filter_by="rt_agent_definition"
    ),
    "conversationrecording-list": _listing(
        "agent", names=_chat_with_a_recording, filter_by="rt_agent_chat"
    ),
    "conversationrecording-detail": _detail("agent", names=_recording),
    "realtimechannel-list": _listing(
        "agent", names=_realtime_part_with_a_channel, filter_by="realtime_agent_definition",
        create=lambda part: {"name": "Line", "realtime_agent_definition": part},
    ),  # fmt: skip
    "realtimechannel-detail": _detail(
        "agent", names=_channel, remove=_remove_channel,
        bodies={"put": {"name": "x"}, "patch": {"name": "x"}},
    ),  # fmt: skip
    "realtimechannel-recycle-bin-contents": _detail(
        "agent", names=_binned_channel, remove=_remove_channel
    ),
    "realtimechannel-restore": _detail("agent", names=_binned_channel, remove=_remove_channel),
    "realtimechannel-bulk-restore": _body(
        "agent", _ids, names=_binned_channel, remove=_remove_channel
    ),
    "realtimechannel-recycle-bin": _Case(
        "agent", lambda value, method: _Request(), names=_binned_channel,
        remove=_remove_channel,
        no_control="a list names no item: the visible channel is listed before and after",
    ),  # fmt: skip
    # ---- python tools ----
    "pythoncodetool-detail": _detail(
        "python_tool", bodies={"put": {"name": "x"}, "patch": {"name": "x"}}
    ),
    "pythoncodetool-copy": _detail("python_tool", bodies={"post": {}}),
    "pythoncodetool-recycle-bin-contents": _detail("python_tool", binned=True),
    "pythoncodetool-restore": _detail("python_tool", binned=True),
    "pythoncodetool-usage-detail": _detail("python_tool"),
    "pythoncodetool-usage": _body("python_tool", _ids),
    "pythoncodetool-bulk-delete": _body("python_tool", _ids),
    "pythoncodetool-bulk-restore": _body("python_tool", _ids, binned=True),
    "pythoncodetool-export-jobs": _body("python_tool", _ids, masks=(_JOB_ID,)),
    "pythoncodetool-list": _listing(
        "python_tool", names=_python_code_of_tool, filter_by="python_code",
        remove=_remove_python_code,
    ),  # fmt: skip
    # ---- MCP tools ----
    "mcptool-detail": _detail("mcp_tool", bodies={"put": {"name": "x"}, "patch": {"name": "x"}}),
    "mcptool-copy": _detail("mcp_tool", bodies={"post": {}}),
    "mcptool-recycle-bin-contents": _detail("mcp_tool", binned=True),
    "mcptool-restore": _detail("mcp_tool", binned=True),
    "mcptool-usage-detail": _detail("mcp_tool"),
    "mcptool-usage": _body("mcp_tool", _ids),
    "mcptool-bulk-delete": _body("mcp_tool", _ids),
    "mcptool-bulk-restore": _body("mcp_tool", _ids, binned=True),
    "mcptool-export-jobs": _body("mcp_tool", _ids, masks=(_JOB_ID,)),
    # ---- tools of either kind ----
    "tools-export-jobs": _body(
        "python_tool", lambda tool: {"python_code_tools": [tool]}, masks=(_JOB_ID,)
    ),
    # ---- knowledge sources ----
    "sourcecollection-detail": _detail(
        "knowledge_source",
        bodies={"put": {"collection_name": "x"}, "patch": {"collection_name": "x"}},
    ),
    "sourcecollection-available-rags": _detail("knowledge_source"),
    "sourcecollection-copy": _detail("knowledge_source", bodies={"post": {}}),
    "sourcecollection-recycle-bin-contents": _detail("knowledge_source", binned=True),
    "sourcecollection-restore": _detail("knowledge_source", binned=True),
    "sourcecollection-bulk-delete": _body(
        "knowledge_source", lambda collection: {"collection_ids": [collection]}
    ),
    "sourcecollection-bulk-restore": _body("knowledge_source", _ids, binned=True),
    "sourcecollection-export-jobs": _body("knowledge_source", _ids, masks=(_JOB_ID,)),
    "collection-documents": _detail("knowledge_source", kwarg="collection_id"),
    "document-upload": _detail("knowledge_source", kwarg="collection_id", bodies={"post": {}}),
    "document-import-from-storage": _detail(
        "knowledge_source", kwarg="collection_id", bodies={"post": {}}
    ),
    "document-detail": _detail("knowledge_source", names=_stock("document")),
    "document-preview": _detail("knowledge_source", names=_stock("document")),
    "document-content": _detail(
        "knowledge_source", names=_stock("document"), bodies={"put": {}}
    ),
    "document-list": _listing("knowledge_source", filter_by="collection_id"),
    "document-download": _listing(
        "knowledge_source", names=_stock("document"), filter_by="document_ids"
    ),
    "document-bulk-delete": _body(
        "knowledge_source", lambda document: {"document_ids": [document]}, names=_stock("document")
    ),
    "document-copy": (
        _body("knowledge_source", _document_copy, names=_document_into_visible_collection),
        _body("knowledge_source", _document_copy, names=_visible_document_into),
    ),
    "naive-rag-collection": _detail(
        "knowledge_source", kwarg="collection_id", bodies={"post": {}}
    ),
    "graph-rag-collection": _detail(
        "knowledge_source", kwarg="collection_id", bodies={"post": {}}
    ),
    "naive-rag-detail": _detail("knowledge_source", names=_stock("naive_rag")),
    "naive-rag-initialize-configs": _detail(
        "knowledge_source", names=_stock("naive_rag"), kwarg="naive_rag_id", bodies={"post": {}}
    ),
    "document-config-list": _detail(
        "knowledge_source", names=_stock("naive_rag"), kwarg="naive_rag_id"
    ),
    "document-config-bulk-update": _detail(
        "knowledge_source", names=_stock("naive_rag"), kwarg="naive_rag_id", bodies={"put": {}}
    ),
    "document-config-bulk-delete": _detail(
        "knowledge_source", names=_stock("naive_rag"), kwarg="naive_rag_id", bodies={"post": {}}
    ),
    "naiveragchunk-detail": _detail("knowledge_source", names=_chunk),
    "naiveragchunk-list": _listing(
        "knowledge_source", names=_stock("config"), filter_by="naive_rag_document_config"
    ),
    "document-config-detail": _detail(
        "knowledge_source", names=_naive_rag_config("pk"), bodies={"put": {}}
    ),
    "process-document-chunking": _detail(
        "knowledge_source", names=_naive_rag_config("document_config_id"), bodies={"post": {}}
    ),
    "cancel-document-chunking": _detail(
        "knowledge_source", names=_naive_rag_config("document_config_id")
    ),
    "naive-rag-chunks-preview": _detail(
        "knowledge_source", names=_naive_rag_config("document_config_id")
    ),
    "naive-rag-chunks-search": _detail(
        "knowledge_source", names=_naive_rag_config("document_config_id"), query={"q": "chunk"}
    ),
    "naive-rag-chunks-by-ids": _detail(
        "knowledge_source", names=_naive_rag_config("document_config_id"),
        bodies={"post": {"preview_chunk_ids": [1]}},
    ),  # fmt: skip
    "cancel-rag-indexing": _detail("knowledge_source", names=lambda world, root: {
        "rag_type": "naive", "rag_id": world.stocks[root.pk].naive_rag.pk,
    }),  # fmt: skip
    "graph-rag-document-delete": _detail("knowledge_source", names=_graph_rag_document),
    "graph-rag-entity-detail": _detail(
        "knowledge_source", names=_graph_rag_and("entity_id", "entity")
    ),
    "graph-rag-relationship-detail": _detail(
        "knowledge_source", names=_graph_rag_and("relationship_id", "relationship")
    ),
    "graph-rag-table-data": _detail(
        "knowledge_source", names=_graph_rag_and("table_name", "entities")
    ),
    "graph-rag-detail": _detail("knowledge_source", names=_stock("graph_rag")),
    "graph-rag-index-config": _detail(
        "knowledge_source", names=_stock("graph_rag"), bodies={"put": {}}
    ),
    "graph-rag-documents-bulk-delete": _detail(
        "knowledge_source", names=_stock("graph_rag"), bodies={"post": {}}
    ),
    "graph-rag-documents-list": _detail("knowledge_source", names=_stock("graph_rag")),
    "graph-rag-documents-initialize": _detail(
        "knowledge_source", names=_stock("graph_rag"), bodies={"post": {}}
    ),
    "graph-rag-visualization": _detail("knowledge_source", names=_stock("graph_rag")),
    "graph-rag-table-summary": _detail("knowledge_source", names=_stock("graph_rag")),
    "process-rag-indexing": _body("knowledge_source", lambda rag: {
        "rag_id": rag, "rag_type": "naive", "document_config_ids": [],
    }, names=_stock("naive_rag")),  # fmt: skip
    "process-rag-indexing-estimate": _body("knowledge_source", lambda rag: {
        "rag_id": rag, "rag_type": "naive", "document_config_ids": [],
    }, names=_stock("naive_rag")),  # fmt: skip
    "naive-rag-suggest-search-params": _body(
        "knowledge_source", lambda collection: {"knowledge_collection_id": collection},
        no_control=_NO_LLM,
    ),  # fmt: skip
    "graph-rag-suggest-search-params": _body(
        "knowledge_source",
        lambda collection: {"knowledge_collection_id": collection, "search_method": "local"},
        no_control=_NO_LLM,
    ),
    # ---- secrets ----
    "secret-detail": _detail("secret"),
    "secret-recycle-bin-contents": _detail("secret", binned=True),
    "secret-restore": _detail("secret", binned=True),
    "secret-usage": _detail("secret"),
    "secret-value": _detail("secret", bodies={"put": {}}),
    "secret-bulk-restore": _body("secret", _ids, binned=True),
    # ---- files and folders ----
    "storage-info": _body("file", lambda path: {"path": path}, names=_file),
    "storage-preview": _body("file", lambda path: {"path": path}, names=_file),
    "storage-download": _body("file", lambda path: {"path": path}, names=_file),
    "storage-list-files": _body("file", lambda path: {"path": path}, names=_folder),
    "storage-tree": _body("file", lambda path: {"path": path}, names=_folder),
    "storage-search": _body("file", lambda path: {"q": "report", "path": path}, names=_folder),
    "storage-download-zip": _body("file", lambda path: {"paths": [path]}, names=_file),
    "storage-usage": _body("file", lambda path: {"paths": [path]}, names=_file),
    "storage-delete-file": _body(
        "file", lambda path: {"paths": [path]}, names=_file,
        no_control="a delete answers 204 for a path that is not there; the hidden one must stay",
    ),  # fmt: skip
    "storage-rename": _body(
        "file", lambda path: {"from_path": path, "to_path": f"{path}.renamed"}, names=_file
    ),
    "storage-move": _body("file", lambda path: {"from_path": path, "to_path": "open"}, names=_file),
    "storage-copy": _body("file", lambda path: {"from_path": path, "to_path": "open"}, names=_file),
    "storage-files-by-ids": _body(
        "file", lambda file_id: {"ids": str(file_id)},
        names=lambda world, folder: StorageFile.objects.get(org=folder.org, path=_file(world, folder)).pk,
    ),  # fmt: skip
    "storage-recycle-bin-contents": _detail("file", kwarg="entry_id", binned=True),
    "storage-restore": _body("file", _ids, binned=True),
}

_SUPERADMIN_ONLY = (
    "superadmin only, refused before any lookup; a superadmin holds no role, so no item "
    "is hidden from it"
)
_ARCHIVE = (
    "takes an uploaded archive, not a stored item; which stored items an import reuses "
    "or replaces is pinned by the import tests"
)
_LABELS = "labels: type-level by decision"
_FILTER_PRESETS = "filter presets: type-level by decision"

# Swept cases that answer a hidden item unlike a missing one, left open by decision.
# Strict: a case that starts to pass fails until it leaves here.
OPEN_FINDINGS: dict[str, str] = {}

# In scope, and deliberately not swept.
ALLOW_LISTED: dict[str, str] = {
    **dict.fromkeys(
        [
            "graphs-purge", "graphs-bulk-purge", "agentdefinition-purge",
            "agentdefinition-bulk-purge", "pythoncodetool-purge", "pythoncodetool-bulk-purge",
            "mcptool-purge", "mcptool-bulk-purge", "sourcecollection-purge",
            "sourcecollection-bulk-purge", "secret-purge", "secret-bulk-purge", "surface-purge",
            "surface-bulk-purge", "storage-purge", "realtimechannel-purge",
            "realtimechannel-bulk-purge", "flow-versions-bin-purge", "flow-versions-bin-bulk-purge",
        ],
        _SUPERADMIN_ONLY,
    ),
    **dict.fromkeys(
        [
            "graphs-import-entity", "graphs-inspect-import", "agentdefinition-import-entity",
            "agentdefinition-inspect-import", "pythoncodetool-import-entity",
            "pythoncodetool-inspect-import", "mcptool-import-entity", "mcptool-inspect-import",
            "sourcecollection-inspect-import", "tools-import-entity", "tools-inspect-import",
        ],
        _ARCHIVE,
    ),
    **dict.fromkeys(["label-list", "label-detail", "tool-label-list", "tool-label-detail",
                     "agent-label-list", "agent-label-detail", "surface-label-list",
                     "surface-label-detail"], _LABELS),
    **dict.fromkeys(["flowfilterpreset-list", "flowfilterpreset-detail", "auditfilterpreset-list",
                     "auditfilterpreset-detail", "auditfilterpreset-copy",
                     "auditfilterpreset-export-jobs", "auditfilterpreset-import-presets"],
                    _FILTER_PRESETS),
    "python-code-result-detail": (
        "a result has no link to a flow: only whoever started the run reads it; pinned in "
        "test_org_scoping_global_runtime.py"
    ),
    "storage-mkdir": (
        "a folder made inside a hidden name lands under a numbered name by decision, so the "
        "answer differs from a missing name on purpose; pinned in "
        "storage_tests/test_entity_permissions_files.py"
    ),
    **dict.fromkeys(
        ["key-value-runtime-read", "key-value-runtime-write", "key-value-runtime-delete",
         "subflow-dispatch", "session-pause"],
        "the system API key of the crew service only; no role, so no item is hidden from it",
    ),
    "internal-sealed-secret-value": (
        "the system API key of the chat service only, asking for the user whose token it "
        "sends; pinned in test_internal_sealed_secret_value.py"
    ),
    **dict.fromkeys(
        ["run-session-subscribe-swagger", "approval-requests-subscribe-swagger"],
        "swagger docs only: the handler does nothing",
    ),
    **dict.fromkeys(
        ["approval-requests", "approval-request-decide", "approval-requests-subscribe"],
        "a member sees the requests that list them as an approver, whatever they may do on "
        "the flow; pinned in approval_api_test.py and approval_events_test.py",
    ),
    **dict.fromkeys(
        ["flow-versions-bin-recycle-bin-contents", "flow-versions-bin-restore",
         "flow-versions-bin-bulk-restore"],
        "a binned version is not an item of the six kinds; it follows its flow, pinned in "
        "test_entity_permissions_recycle_bin.py",
    ),
    **dict.fromkeys(
        ["realtimesessionitem-list", "realtimesessionitem-detail"],
        "an item reaches its agent only through the chat sharing its connection key, which "
        "the sweep cannot build; pinned in test_entity_permissions_agents.py",
    ),
}  # fmt: skip

# Routes that name no item of the six kinds, grouped by why.
OUT_OF_SCOPE: dict[str, tuple[str, ...]] = {
    "sign-in, tickets, the caller's profile and own API keys": (
        "login", "logout", "refresh", "sse_ticket", "ws_ticket", "token_introspect",
        "api_key_validate", "first_setup", "reset_user", "password_reset_request",
        "password_reset_confirm", "admin_password_reset", "swagger_token", "profile",
        "profile_avatar", "profile_tour_complete", "profile_password_change_request",
        "profile_password_change_confirm", "profile_api_keys", "profile_api_key_detail",
        "profile_api_key_revoke", "profile_preferences_section",
    ),
    "names a role, member, user, organization or API key": (
        "permissions_catalog", "permissions_me", "permissions_me_orgs", "admin-memberships",
        "admin-memberships-assignable-users", "admin-membership-detail",
        "organization-self-settings", "admin-organization-retention",
        "admin-role-entity-permissions", "admin-role-file-entity-permissions",
        "admin-new-role-entity-permissions", "admin-new-role-file-entity-permissions",
        "admin-organization-list", "admin-organization-detail",
        "admin-organization-deactivate", "admin-organization-reactivate", "admin-user-list",
        "admin-user-detail", "admin-user-deactivate", "admin-user-grant-superadmin",
        "admin-user-reactivate", "admin-user-revoke-superadmin", "admin-role-list",
        "admin-role-detail", "admin-role-duplicate", "admin-api-key-list",
        "admin-api-key-detail", "admin-api-key-revoke", "organization-spend",
        "admin-organization-model-policy", "admin-organization-model-policy-models",
    ),
    "model providers, LLM, embedding and realtime configuration, voice settings": (
        "provider-list", "provider-detail", "llmmodel-list", "llmmodel-detail",
        "llmconfig-list", "llmconfig-bulk-delete", "llmconfig-detail",
        "decisionconfig-list", "decisionconfig-bulk-delete", "decisionconfig-detail",
        "embeddingmodel-list", "embeddingmodel-detail", "embeddingconfig-list",
        "embeddingconfig-bulk-delete", "embeddingconfig-detail", "openairealtimeconfig-list", "openairealtimeconfig-bulk-delete",
        "openairealtimeconfig-detail", "elevenlabsrealtimeconfig-list",
        "elevenlabsrealtimeconfig-bulk-delete", "elevenlabsrealtimeconfig-detail",
        "geminirealtimeconfig-list", "geminirealtimeconfig-bulk-delete",
        "geminirealtimeconfig-detail", "realtime-voices", "realtime-models", "twiliochannel-list",
        "twiliochannel-phone-numbers", "twiliochannel-detail", "twilio-configure-webhook",
        "default_models",
        "execution_timeout_limits", "quickstart", "quickstart_apply", "ai-models-models",
        "ai-models-providers", "ai-models-schemas", "ai-models-favorite",
    ),
    "the system API key of the realtime service only; no role, so nothing is hidden from it": (
        "realtimeagentchat-end", "realtimechannel-lookup-by-token",
    ),
    "other resource types: key-value tables, webhook triggers, venvs, libraries, transfer jobs": (
        "key-value-tables-list", "key-value-tables-bulk-purge", "key-value-tables-bulk-restore",
        "key-value-tables-recycle-bin", "key-value-tables-detail",
        "key-value-tables-lookup-entries", "key-value-tables-purge",
        "key-value-tables-recycle-bin-contents", "key-value-tables-restore",
        "key-value-tables-usage", "key-value-table-entries-list",
        "key-value-table-entries-detail", "webhooktrigger-list", "webhooktrigger-bulk-purge",
        "webhooktrigger-bulk-restore", "webhooktrigger-recycle-bin", "webhooktrigger-detail",
        "webhooktrigger-flows-using-trigger", "webhooktrigger-purge",
        "webhooktrigger-recycle-bin-contents", "webhooktrigger-restore",
        "webhooktrigger-stop-legacy-url", "venv-list",
        "venv-detail", "venv-favorite", "venv-export-jobs", "venv-import-entity",
        "venv-inspect-import", "venv-recycle-bin", "venv-recycle-bin-contents", "venv-restore",
        "venv-bulk-restore", "venv-purge", "venv-bulk-purge", "custom-library-list", "custom-library-detail",
        "custom-library-favorite", "custom-library-export-jobs", "custom-library-import-entity",
        "custom-library-inspect-import",
        "custom-library-wheel-list", "custom-library-wheel-detail",
        "custom-library-wheel-download", "transfer-jobs-list", "transfer-jobs-clear",
        "transfer-jobs-detail", "transfer-jobs-download", "transfer-jobs-download-ticket",
    ),
    "lists and creates that name no item (each kind's list-omits-hidden test covers them)": (
        "graphs-list", "graphs-light-list", "graphs-recycle-bin", "flow-versions-bin-recycle-bin",
        "graphorganization-list",
        "graphorganizationuser-list", "agentdefinition-list", "agentdefinition-recycle-bin",
        "pythoncodetool-recycle-bin", "mcptool-list", "tool-list-list",
        "mcptool-recycle-bin", "sourcecollection-list", "sourcecollection-recycle-bin",
        "secret-list", "secret-recycle-bin", "storage-recycle-bin", "storage-upload-limits",
        "recycle-bin-settings", "recycle-bin-empty", "graph-rag-table-link-pairs",
        "telegram-trigger-available-fields", "flow-assistant-audit-conversations",
    ),
    "the dashboard is organization-wide by decision and is shown to whoever holds the "
    "Dashboard permission; no item is addressed": (
        "dashboard-report", "dashboard-stats", "dashboard-live", "dashboard-active-triggers",
        "dashboard-flows", "dashboard-sources",
    ),
    "service, health and documentation routes": (
        "audit_token", "system_info", "internal-user-actions", "health", "metrics",
        "schema", "swagger-ui", "rapidoc-ui",
        "api-root", "^static/(?P<path>.*)$",
    ),
}  # fmt: skip


# The plugin platform's routes exist only while it is on (`PLUGINS_ENABLED`). None names an
# item of the six kinds: they name plugins, their packages, grants and activity, and the
# plugin runtime, gateway and nodes (machines that run plugins, not flow nodes).
_PLUGIN_ROUTES: dict[str, tuple[str, ...]] = {
    "plugin administration: plugins, packages, grants, upgrades and backups, market "
    "sources and store installs, and what a role may do in a plugin": (
        "admin-plugins", "admin-plugin-packages", "admin-plugin-package-upload-permission",
        "admin-plugin-package-review", "admin-plugin-package-approve",
        "admin-plugin-package-reject", "admin-plugin-detail", "admin-plugin-grants",
        "admin-plugin-uninstall", "admin-plugin-reinstall", "admin-plugin-purge-preview",
        "admin-plugin-retry-removal", "admin-plugin-upgrade-cancel",
        "admin-plugin-upgrade-retry", "admin-plugin-backups", "admin-plugin-backup-restore",
        "admin-plugin-grant-detail", "admin-plugin-grant-purge-preview",
        "admin-plugin-org-removed-jobs", "admin-plugin-org-removed-job-retry",
        "admin-plugin-org-removed-job-skip", "admin-plugin-grant-retry-hook",
        "admin-plugin-grant-suspend-preview", "admin-plugin-grant-suspend",
        "admin-plugin-grant-resume", "admin-plugin-activity", "admin-plugin-settings",
        "admin-plugin-limits", "admin-plugin-runtime", "admin-plugin-restart",
        "admin-plugin-development", "admin-plugin-development-runtime-file",
        "admin-plugin-role-permission-rows", "admin-plugin-role-permissions",
        "admin-plugin-market-sources", "admin-plugin-market-source-detail",
        "admin-plugin-market-source-key-confirm", "admin-plugin-market-source-preview",
        "admin-plugin-market-source-read-token", "admin-plugin-market-source-sync",
        "admin-plugin-store-install",
    ),
    "the plugin platform: available plugins, the plugin store, a plugin's organizations, "
    "activity, login, public config, gateway, plugin nodes and the plugin runtime": (
        "plugins-available", "plugin-activity-list", "plugin-activity-detail",
        "plugin-service-accounts", "plugin-login-organizations", "plugin-authorize",
        "plugin-token", "plugin-public-jwks", "plugin-public-config", "plugin-public-icon",
        "plugin-public-navigation-icon", "plugin-gateway-check", "plugin-gateway-instance",
        "plugin-gateway-development-spa", "plugin-node-desired-state", "plugin-node-package",
        "plugin-node-runtime-credentials", "plugin-node-reports", "plugin-node-hook-job-claim",
        "plugin-node-hook-job-result", "plugin-node-upgrade-advance", "plugin-runtime-me",
        "plugin-runtime-people-lookup", "plugin-runtime-person", "plugin-store",
        "plugin-store-facets", "plugin-store-media", "plugin-store-plugin",
        "plugin-organization", "plugin-organization-removal-preview",
        "plugin-organization-remove", "plugin-organization-requests",
        "plugin-organization-resume",
    ),
}  # fmt: skip
if settings.PLUGINS_ENABLED:
    OUT_OF_SCOPE.update(_PLUGIN_ROUTES)


# ---- the stored world, built once for the module ----

_KNOWLEDGE_BUCKET = "knowledge.services.document_content_storage.knowledge_bucket"


def _bin(kind, item):
    if kind == "file":
        StorageFileSync.on_soft_delete(item.org_id, item.path, user=None)
        return StorageFile.deleted_objects.get(pk=item.pk)
    move_to_recycle_bin(item, None)
    return type(item)._base_manager.get(pk=item.pk)


@pytest.fixture(scope="module")
def world(django_db_setup, django_db_blocker):
    """The organization, the role "Support" and its client, and a visible and a hidden
    item of each kind, live and in the recycle bin; rolled back after the module.

    The stored documents' files go to an in-memory bucket kept for the module: the
    per-test bucket of the root conftest does not exist yet while the world is built.
    """
    documents_bucket = InMemoryKnowledgeBucket()
    with (
        django_db_blocker.unblock(),
        transaction.atomic(),
        patch(_KNOWLEDGE_BUCKET, return_value=documents_bucket),
    ):
        org = Organization.objects.create(name="Acme-hidden-sweep")
        role = make_role(org, "Support", **{rt.value: EVERY_ACTION for rt in ResourceType})
        user = get_user_model().objects.create_user(
            email="support-sweep@example.com", password="StrongPass123!"
        )
        membership = OrganizationUser.objects.create(user=user, org=org, role=role)
        roots, binned, stocks = {}, {}, {}

        def stocked_collection(org, name):
            stock = stocked(org, name)
            stocks[stock.collection.pk] = stock
            return stock.collection

        factories = {**ITEM_FACTORIES, "knowledge_source": stocked_collection}
        for kind, make in factories.items():
            # A file root is a folder holding "report.csv".
            name = "{}/" if kind == "file" else "{}"
            pair = {}
            for twin, word in (("visible", "open"), ("hidden", "payroll")):
                live = make(org, name.format(word))
                gone = make(org, name.format(f"binned-{word}"))
                if kind == "file":
                    ITEM_FACTORIES["file"](org, f"{word}/report.csv")
                    ITEM_FACTORIES["file"](org, f"binned-{word}/report.csv")
                if twin == "hidden":
                    give_rule(role, live, 0)
                    give_rule(role, gone, 0)
                pair[twin] = (live, gone)
            roots[kind] = SimpleNamespace(visible=pair["visible"][0], hidden=pair["hidden"][0])
            binned[kind] = SimpleNamespace(
                visible=_bin(kind, pair["visible"][1]), hidden=_bin(kind, pair["hidden"][1])
            )
        # A node of a flow picks rows viewing both reports: the usage of a file says something.
        PythonNode.objects.create(
            graph=roots["flow"].visible,
            python_code=PythonCode.objects.create(code="def main(): pass"),
        ).graph_storage_file_permissions.add(
            *(
                GraphStorageFilePermission.objects.create(
                    graph=roots["flow"].visible,
                    storage_file=StorageFile.objects.get(org=org, path=path),
                    permissions=int(Permission.READ),
                )
                for path in ("open/report.csv", "payroll/report.csv")
            )
        )
        client = client_of(user, org)
        # A view that fails answers 500 here instead of raising: a control may fail on
        # what this host lacks, and a 500 of the hidden or missing item fails the assertion.
        client.raise_request_exception = False
        yield SimpleNamespace(
            org=org, role=role, user=user, membership=membership, roots=roots, binned=binned,
            stocks=stocks, client=client, documents_bucket=documents_bucket,
        )  # fmt: skip
        transaction.set_rollback(True)


_LIVE_PATHS = ("open/", "open/report.csv", "payroll/", "payroll/report.csv")


@pytest.fixture(autouse=True)
def storage(world, knowledge_bucket):
    """A fresh in-memory object store per test holding the live files; nothing reaches the real one.

    Documents read their files from the world's bucket, in place of the root conftest's
    empty one (`knowledge_bucket`, asked for so that this patch comes after it).
    """
    backend = InMemoryStorageBackend(organization_prefix="")
    for path in _LIVE_PATHS:
        if not path.endswith("/"):
            backend.put_bytes(storage_key(world.org.id, path), f"content of {path}".encode())
    manager = StorageManager(backend)
    with (
        patch(_KNOWLEDGE_BUCKET, return_value=world.documents_bucket),
        patch("tables.views.storage_views.get_storage_manager", return_value=manager),
        patch(
            "knowledge.views.document_management_views.get_storage_manager",
            return_value=manager,
        ),
    ):
        yield backend


def _remove(world, case, root, value, backend):
    """Delete what the request names for good: from then on it is missing."""
    if case.remove is not None:
        case.remove(value)
    elif case.kind == "file":
        StorageFile._base_manager.filter(org=world.org, path__startswith=root.path).delete()
        backend.delete_prefix(storage_key(world.org.id, root.path))
    else:
        type(root)._base_manager.filter(pk=root.pk).delete()


def _state(world, case, root):
    """The stored root as it is now: the whole row, or every row of a folder, and the case's own state."""
    if case.kind == "file":
        rows = StorageFile._base_manager.filter(org=world.org, path__startswith=root.path)
        stored = list(rows.order_by("path").values())
    else:
        stored = type(root)._base_manager.filter(pk=root.pk).values().first()
    return stored, case.state(world, root) if case.state else None


def _send(world, case, route, method, request: _Request):
    url = reverse(route, kwargs=request.kwargs)
    query = request.query
    if case.stream:
        query = {**query, "ticket": sse_ticket_service.issue(world.user)[0]}
    if method == "get":
        return world.client.get(url, query)
    if query:
        url = f"{url}?{urlencode(query, doseq=True)}"
    if method == "options":
        return world.client.options(url)
    body_format = "multipart" if request.multipart else "json"
    return getattr(world.client, method)(url, request.body, format=body_format)


def _answer(response, value, masks=()):
    """Status and body, with the values the request carried and the masked parts blanked."""
    if response.streaming:
        return response.status_code, "<an open event stream>"
    body = response.content.decode(errors="replace")
    for mask in masks:
        body = re.sub(mask, "<masked>", body)
    for carried in value.values() if isinstance(value, dict) else [value]:
        if isinstance(carried, (dict, list)):
            continue
        body = re.sub(rf"(?<![\w/]){re.escape(str(carried))}(?![\w/])", "<item>", body)
    return response.status_code, body


def _cases():
    for route, cases in SWEPT.items():
        cases = cases if isinstance(cases, tuple) else (cases,)
        for number, case in enumerate(cases):
            case_id = f"{route}[{case.kind}]" if len(cases) == 1 else f"{route}[{number}]"
            finding = OPEN_FINDINGS.get(case_id)
            marks = [pytest.mark.xfail(strict=True, reason=finding)] if finding else []
            yield pytest.param(route, case, id=case_id, marks=marks)


ROUTES, _SHARED_ROUTE_NAMES = _route_inventory()


@pytest.mark.parametrize(("route", "case"), list(_cases()))
def test_a_hidden_item_answers_exactly_like_a_missing_one(world, storage, route, case):
    roots = (world.binned if case.binned else world.roots)[case.kind]
    visible, hidden = case.names(world, roots.visible), case.names(world, roots.hidden)
    methods = [
        method for method in _methods_of(ROUTES[route]) if case.ask(hidden, method) is not None
    ]
    assert methods, f"{route}: no method of the route names the item"

    def send_all(value, methods):
        return {
            method: _send(world, case, route, method, case.ask(value, method))
            for method in methods
        }

    controls = {} if case.no_control else send_all(visible, [m for m in methods if m != "options"])
    before = _state(world, case, roots.hidden)
    hidden_answers = send_all(hidden, methods)
    after = _state(world, case, roots.hidden)
    _remove(world, case, roots.hidden, hidden, storage)
    missing_answers = send_all(hidden, methods)

    problems = []
    for method in methods:
        missing = _answer(missing_answers[method], hidden, case.masks)
        hidden_answer = _answer(hidden_answers[method], hidden, case.masks)
        if missing[0] >= 500:
            problems.append((method, "the missing item fails", missing))
        elif hidden_answer != missing:
            problems.append((method, "hidden", hidden_answer, "missing", missing))
        if method in controls and _answer(controls[method], visible, case.masks) == missing:
            problems.append((method, "the visible twin answers like a missing item", missing))
    assert not problems, problems
    assert before == after, "a request about the hidden item changed it"


def test_every_route_is_classified():
    out_of_scope = {route for routes in OUT_OF_SCOPE.values() for route in routes}
    lists = {"swept": set(SWEPT), "allow-listed": set(ALLOW_LISTED), "out of scope": out_of_scope}

    unclassified = set(ROUTES) - set().union(*lists.values())
    stale = set().union(*lists.values()) - set(ROUTES)
    twice = {
        route
        for name, routes in lists.items()
        for other, others in lists.items()
        if name < other
        for route in routes & others
    }

    assert not unclassified, f"sweep, allow-list or rule out: {sorted(unclassified)}"
    assert not stale, f"no longer routes: {sorted(stale)}"
    assert not twice, f"in two lists: {sorted(twice)}"
    # A route is classified by its name: two paths under one name would share one entry.
    # The router roots of the three apps answer no item.
    assert _SHARED_ROUTE_NAMES <= {"api-root"}, sorted(_SHARED_ROUTE_NAMES)
    assert set(OPEN_FINDINGS) <= {param.id for param in _cases()}, "a finding names no case"


_ITEM_MODELS = {kind.model for kind in ENTITY_PERMISSION_KINDS.values()}


def _belongs_to_an_item(model, hops: int = 3) -> bool:
    """Whether rows of `model` are items of a kind, or go with one: deleted with an item
    they belong to (a foreign key that cascades), or holding what an item runs (its code).

    A row that only points at an item by a key that does not cascade (an LLM config's
    secret) is a reference, not part of the item.
    """
    if model in _ITEM_MODELS or model is PythonCode:
        return True
    return hops > 0 and any(
        _belongs_to_an_item(field.related_model, hops - 1)
        for field in model._meta.concrete_fields
        if field.is_relation and field.remote_field.on_delete is CASCADE
    )


def test_no_routed_list_filters_by_an_item_through_a_choice_of_items():
    """A choice filter answers an id that does not exist with a 400 and any other with a
    list, so it tells a hidden item from a missing one: filter by the id as a number."""
    choice_filters = set()
    for pattern in ROUTES.values():
        view_class = getattr(pattern.callback, "cls", None)
        for backend_class in getattr(view_class, "filter_backends", ()):
            if not issubclass(backend_class, DjangoFilterBackend):
                continue
            filterset_class = backend_class().get_filterset_class(view_class(), view_class.queryset)
            for name, item_filter in (filterset_class.base_filters if filterset_class else {}).items():
                if isinstance(item_filter, ModelChoiceFilter | ModelMultipleChoiceFilter):
                    model = item_filter.extra["queryset"].model
                    if _belongs_to_an_item(model):
                        choice_filters.add((view_class.__name__, name, model.__name__))

    assert not choice_filters, sorted(choice_filters)


# ---- a folder path ending with "/" and a hidden file of the same name ----

@pytest.mark.parametrize(
    ("route", "folder_status"),
    [
        ("storage-info", 200),
        ("storage-list-files", 200),
        ("storage-tree", 200),
        # A folder has no content to serve: the file of its name is never served instead.
        ("storage-download", 404),
        ("storage-preview", 404),
    ],
)
def test_a_folder_asked_with_a_trailing_slash_answers_as_if_a_hidden_file_of_its_name_were_missing(
    world, storage, route, folder_status
):
    """A path ending with "/" names the folder only, so a hidden file of its name tells nothing."""
    folder, _, hidden_file = store(world.org, "reports/", "reports/q1.csv", "reports")
    for path in ("reports/q1.csv", "reports"):
        storage.put_bytes(storage_key(world.org.id, path), b"data")
    give_rule(world.role, hidden_file, 0)
    url = reverse(route)

    beside_a_hidden_file = world.client.get(url, {"path": "reports/"})
    StorageFile._base_manager.filter(pk=hidden_file.pk).delete()
    storage.delete(storage_key(world.org.id, "reports"))
    alone = world.client.get(url, {"path": "reports/"})

    assert alone.status_code == folder_status, alone.content
    assert (beside_a_hidden_file.status_code, beside_a_hidden_file.content) == (
        alone.status_code,
        alone.content,
    )


# ---- a path without "/" naming a file and a folder of the same name ----


def _file_and_folder_of_one_name(world, storage, hidden_form):
    """The file "reports" and the folder "reports/" holding "reports/q1.csv"; the one in
    `hidden_form` hidden. Returns the hidden and the visible row."""
    folder, _, file = store(world.org, "reports/", "reports/q1.csv", "reports")
    for path in ("reports/q1.csv", "reports"):
        storage.put_bytes(storage_key(world.org.id, path), b"data")
    hidden, visible = (file, folder) if hidden_form == "reports" else (folder, file)
    give_rule(world.role, hidden, 0)
    return hidden, visible


_EITHER_FORM_HIDDEN = pytest.mark.parametrize(
    "hidden_form", ["reports", "reports/"], ids=["hidden file", "hidden folder"]
)


@_EITHER_FORM_HIDDEN
@pytest.mark.parametrize(
    "route", ["storage-info", "storage-list-files", "storage-tree"]
)
def test_a_path_without_a_slash_answers_for_the_form_the_caller_can_view(
    world, storage, route, hidden_form
):
    """Asked without "/", the file or the folder of that name the caller can view answers,
    exactly as if the hidden one were missing."""
    hidden, _ = _file_and_folder_of_one_name(world, storage, hidden_form)
    url = reverse(route)

    beside_the_hidden_one = world.client.get(url, {"path": "reports"})
    gone = StorageFile._base_manager.filter(org=world.org, path__startswith=hidden.path)
    # A folder goes with what it holds; a file of the folder's name goes alone.
    (gone if hidden.path.endswith("/") else gone.filter(pk=hidden.pk)).delete()
    alone = world.client.get(url, {"path": "reports"})

    assert alone.status_code != 404, alone.content
    assert (beside_the_hidden_one.status_code, beside_the_hidden_one.content) == (
        alone.status_code,
        alone.content,
    )


@_EITHER_FORM_HIDDEN
def test_deleting_a_path_without_a_slash_bins_the_form_the_caller_can_view(
    world, storage, hidden_form
):
    hidden, visible = _file_and_folder_of_one_name(world, storage, hidden_form)

    response = world.client.delete(
        reverse("storage-delete-file"), {"paths": ["reports"]}, format="json"
    )

    assert response.status_code == 204, response.content
    assert StorageFile.objects.filter(pk=hidden.pk).exists()
    assert not StorageFile.objects.filter(pk=visible.pk).exists()
    # The object store follows the rows: the hidden one's object stays where it was.
    objects = {"reports": "reports", "reports/": "reports/q1.csv"}
    assert storage.exists(storage_key(world.org.id, objects[hidden.path]))
    assert not storage.exists(storage_key(world.org.id, objects[visible.path]))
