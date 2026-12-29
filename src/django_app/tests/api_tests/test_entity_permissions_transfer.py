"""Export jobs, import replace and copy, checked on each item.

The custom role "Support" may View, Create, Edit and Run flows and View and Create
agents, tools and knowledge sources by default, never Export. Of every exportable kind it sees
an item "A" without an own rule, an item "B" whose own rule adds Export, and an item
"C" hidden by an own rule with no actions. It may View secrets and files.
"""

import json
import re
from types import SimpleNamespace

import pytest
from agents.models import (
    AgentDefinition,
    InlineSurface,
    InlineSurfacePythonTool,
    InlineSurfaceStorageItem,
    Surface,
    SurfacePythonTool,
)

from rbac.access.entity_permissions.reference_guard import EntityReferenceGuard
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.graph_versioning.services import GraphVersioningService
from import_export.enums import EntityType
from import_export.registry import entity_registry
from import_export.services.export_service import ExportService
from tables.models import (
    ClassificationDecisionTableNode,
    Graph,
    GraphStorageFilePermission,
    PythonCode,
    Secret,
    Session,
)
from tables.models.graph_models import (
    KnowledgeNode,
    PythonNode,
    SubGraphNode,
    TaskNode,
    TelegramTriggerNode,
)
from import_export.models import TransferJob
from import_export.transfer_jobs import job_service
from tools.models import McpTool, PythonCodeTool
from tests.entity_permission_fixtures import (
    ITEM_FACTORIES,
    client_of,
    give_rule,
    make_python_tool,
    make_role,
    store,
    without_digits,
)
from tests.error_envelope import error_codes, error_context, error_text
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.transfer_job_helpers import run_job

READ, CREATE, UPDATE, EXPORT, USE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.EXPORT,
    Permission.USE,
)
MISSING_ID = 999_999

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def enqueued(monkeypatch):
    """Job ids handed to the background consumer; nothing reaches Redis."""
    job_ids = []
    monkeypatch.setattr(job_service, "enqueue_transfer_job", lambda job: job_ids.append(job.id))
    return job_ids


@pytest.fixture
def support_role(acme):
    return make_role(
        acme,
        "Support",
        **{
            ResourceType.FLOWS.value: int(READ | CREATE | UPDATE | USE),
            ResourceType.AGENTS.value: int(READ | CREATE),
            ResourceType.TOOLS.value: int(READ | CREATE),
            ResourceType.KNOWLEDGE_SOURCES.value: int(READ | CREATE),
            ResourceType.SECRETS.value: int(READ),
            ResourceType.FILES.value: int(READ),
            ResourceType.SURFACES.value: int(READ | CREATE),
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


KINDS = ("flow", "agent", "python_tool", "mcp_tool", "knowledge_source")


@pytest.fixture
def items(acme, support_role):
    """Per kind code: A (no rule), B (rule adds Export), C (hidden)."""
    by_kind = {}
    for kind_code in KINDS:
        visible, exportable, hidden = (
            ITEM_FACTORIES[kind_code](acme, f"{kind_code} {letter}") for letter in "ABC"
        )
        give_rule(support_role, exportable, READ | UPDATE | EXPORT)
        give_rule(support_role, hidden, 0)
        by_kind[kind_code] = SimpleNamespace(A=visible, B=exportable, C=hidden)
    return by_kind


# Each export-jobs endpoint: its URL, and from the items the row the body names and the
# item that row is checked on (a session and a node follow their flow).
EXPORT_ENDPOINTS = {
    "flows": ("/api/graphs/export-jobs/", lambda item: item, "flow"),
    "agents": ("/api/agent-definitions/export-jobs/", lambda item: item, "agent"),
    "python tools": ("/api/python-code-tool/export-jobs/", lambda item: item, "python_tool"),
    "MCP tools": ("/api/mcp-tools/export-jobs/", lambda item: item, "mcp_tool"),
    "knowledge sources": (
        "/api/source-collections/export-jobs/",
        lambda item: item,
        "knowledge_source",
    ),
    "sessions": (
        "/api/sessions/export-jobs/",
        lambda flow: Session.objects.create(graph=flow, status=Session.SessionStatus.END),
        "flow",
    ),
    "decision table nodes": (
        "/api/classification-decision-table-node/export-jobs/",
        lambda flow: ClassificationDecisionTableNode.objects.create(graph=flow, node_name="cdt"),
        "flow",
    ),
}


def start_export(client, endpoint, row_id):
    url, _, _ = EXPORT_ENDPOINTS[endpoint]
    return client.post(url, {"ids": [row_id]}, format="json")


def exported_row(items, endpoint, letter):
    _, row_of, kind_code = EXPORT_ENDPOINTS[endpoint]
    item = getattr(items[kind_code], letter)
    return row_of(item), item


@pytest.mark.parametrize("endpoint", EXPORT_ENDPOINTS)
def test_export_job_with_a_view_only_flow_is_refused(support_client, items, endpoint):
    row, item = exported_row(items, endpoint, "A")

    response = start_export(support_client, endpoint, row.pk)

    assert response.status_code == 403, response.content
    kind_code = EXPORT_ENDPOINTS[endpoint][2]
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": kind_code, "id": item.pk, "name": f"{kind_code} A", "action": "export"}
    ]
    assert not TransferJob.objects.exists()


@pytest.mark.parametrize("endpoint", EXPORT_ENDPOINTS)
def test_export_job_with_a_hidden_id_reports_not_found(support_client, items, endpoint):
    hidden_row, _ = exported_row(items, endpoint, "C")

    hidden = start_export(support_client, endpoint, hidden_row.pk)
    missing = start_export(support_client, endpoint, MISSING_ID)

    assert hidden.status_code == 404, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    assert not TransferJob.objects.exists()


@pytest.mark.parametrize("endpoint", EXPORT_ENDPOINTS)
def test_export_job_with_export_on_the_item_is_queued(support_client, items, endpoint, enqueued):
    row, _ = exported_row(items, endpoint, "B")

    response = start_export(support_client, endpoint, row.pk)

    assert response.status_code == 202, response.content
    assert TransferJob.objects.get().request["ids"] == [row.pk]


def test_dependency_without_export_is_excluded_and_named(support_client, items):
    """The flow's agents: one in view without Export, one hidden; both are left out, by name."""
    flow = items["flow"].B
    TaskNode.objects.create(graph=flow, node_name="a", agent_definition=items["agent"].A)
    TaskNode.objects.create(graph=flow, node_name="c", agent_definition=items["agent"].C)
    TaskNode.objects.create(graph=flow, node_name="b", agent_definition=items["agent"].B)

    response = start_export(support_client, "flows", flow.pk)
    finished = run_job(response.json()["job_id"])

    assert finished.job.status == TransferJob.Status.COMPLETED, finished.job.error
    assert sorted(
        (entry["entity_type"], entry["name"]) for entry in finished.job.result["excluded"]
    ) == [("AgentDefinition", "agent A"), ("AgentDefinition", "agent C")]
    exported_agents = [agent["name"] for agent in finished.envelope["AgentDefinition"]]
    assert exported_agents == ["agent B"]


def set_rule(role, item, actions):
    kind = kind_for_model(type(item))
    kind.rule_model.objects.filter(role=role, **{kind.link_field: item}).update(
        permissions=int(actions)
    )


def test_built_in_tool_is_bundled_with_a_flow_by_the_tools_export_gate(support_client, items):
    """A built-in tool takes no rule: the role's Export on tools, here from a rule on
    another tool, bundles it, while a custom tool without Export is left out."""
    flow = items["flow"].B
    built_in = make_python_tool("Built-in search", built_in=True)
    node = TaskNode.objects.create(graph=flow, node_name="tools")
    inline_surface = InlineSurface.objects.create(task_node=node)
    for tool in (built_in, items["python_tool"].A):
        InlineSurfacePythonTool.objects.create(
            inline_surface=inline_surface, python_tool=tool, mode="allow"
        )

    finished = run_job(start_export(support_client, "flows", flow.pk).json()["job_id"])

    assert finished.job.status == TransferJob.Status.COMPLETED, finished.job.error
    bundled = [tool["name"] for tool in finished.envelope.get("PythonCodeTool", [])]
    assert bundled == ["Built-in search"]
    assert [entry["name"] for entry in finished.job.result["excluded"]] == ["python_tool A"]


def test_runner_rechecks_per_entity_when_the_creator_lost_export(
    support_client, support_role, items
):
    flow = items["flow"].B
    job_id = start_export(support_client, "flows", flow.pk).json()["job_id"]
    set_rule(support_role, flow, READ)

    finished = run_job(job_id)

    assert finished.job.status == TransferJob.Status.FAILED
    assert finished.job.error["code"] == "permission_denied"
    assert '"flow B"' in finished.job.error["message"]
    assert finished.members == {}


def test_download_is_refused_after_export_was_removed(support_client, support_role, items):
    flow = items["flow"].B
    finished = run_job(start_export(support_client, "flows", flow.pk).json()["job_id"])
    assert finished.job.status == TransferJob.Status.COMPLETED, finished.job.error

    set_rule(support_role, flow, READ)
    view_only = support_client.get(f"/api/transfer-jobs/{finished.job.id}/download/")
    set_rule(support_role, flow, 0)
    hidden = support_client.get(f"/api/transfer-jobs/{finished.job.id}/download/")

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == [
        {"entity_type": "flow", "id": flow.pk, "name": "flow B", "action": "export"}
    ]
    assert hidden.status_code == 403, hidden.content
    assert "flow B" not in hidden.content.decode()


def _flow_file(flow):
    data = (
        ExportService(entity_registry)
        .export_entities(EntityType.GRAPH, [flow.pk], policy=UNRESTRICTED_EXPORT_POLICY)
        .data
    )
    for entry in data[EntityType.GRAPH]:
        entry["name"] = "Imported"
    return data_to_json_file(data=data, filename="flow.json")


def _import_replacing(client, flow):
    return client.post(
        "/api/graphs/import/",
        {"file": _flow_file(flow), "preserve_uuids": True, "replace_existing": True},
        format="multipart",
    )


def test_import_replace_needs_edit_on_the_replaced_flow(support_client, support_role, items):
    flows = items["flow"]
    give_rule(support_role, view_only := ITEM_FACTORIES["flow"](flows.A.org, "flow D"), READ)

    refused = _import_replacing(support_client, view_only)
    hidden = _import_replacing(support_client, flows.C)
    replaced = _import_replacing(support_client, flows.B)

    assert refused.status_code == 403, refused.content
    assert error_context(refused.json())["denied_entities"] == [
        {"entity_type": "flow", "id": view_only.pk, "name": "flow D", "action": "update"}
    ]
    # A hidden flow is never written over: the file lands as a new flow, as one whose
    # uuid another organization holds.
    assert hidden.status_code == 200, hidden.content
    for flow, name in ((view_only, "flow D"), (flows.C, "flow C")):
        flow.refresh_from_db()
        assert flow.name == name
    assert Graph.objects.get(name="Imported").uuid != flows.C.uuid
    assert replaced.status_code == 200, replaced.content
    flows.B.refresh_from_db()
    assert flows.B.name == "Imported #2"


# Each copy endpoint: its URL, by the kind of item it copies.
COPY_URLS = {
    "flow": "/api/graphs/{id}/copy/",
    "agent": "/api/agent-definitions/{id}/copy/",
    "python_tool": "/api/python-code-tool/{id}/copy/",
    "knowledge_source": "/api/source-collections/{id}/copy/",
}


@pytest.mark.parametrize("kind_code", COPY_URLS)
def test_copy_needs_view_on_the_source_and_never_export(support_client, items, kind_code):
    sources = items[kind_code]
    model = type(sources.A)

    def copy(item_id):
        return support_client.post(COPY_URLS[kind_code].format(id=item_id), {}, format="json")

    before = model.objects.count()
    hidden, missing = copy(sources.C.pk), copy(MISSING_ID)
    assert model.objects.count() == before
    # "A" has no own rule: View and Create by default, no Export.
    view_only = copy(sources.A.pk)

    assert hidden.status_code == 404, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    assert view_only.status_code == 201, view_only.content
    assert model.objects.count() == before + 1


def test_built_in_member_copies_a_flow_and_makes_one_from_a_version(member_only, acme):
    flow = ITEM_FACTORIES["flow"](acme, "Order status")
    version = GraphVersioningService().save_version(flow, "v1")
    client = client_of(member_only, acme)

    copied = client.post(f"/api/graphs/{flow.pk}/copy/", {}, format="json")
    from_version = client.post(f"/api/graph-versions/{version.pk}/create-graph/")

    assert copied.status_code == 201, copied.content
    assert from_version.status_code == 201, from_version.content
    assert Graph.objects.filter(org=acme).count() == 3


def _flow_using_hidden_agent(items):
    flow = items["flow"].B
    accountant = items["agent"].C
    accountant.name = "Accountant"
    accountant.save(update_fields=["name"])
    TaskNode.objects.create(graph=flow, node_name="pay", agent_definition=accountant)
    return f"/api/graphs/{flow.pk}/copy/", Graph, "flow", accountant


def _agent_with_surface_using_hidden_tool(items):
    agent = items["agent"].B
    tool = items["python_tool"].C
    surface = Surface.objects.create(name="Owned", org=agent.org, owner_agent=agent)
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode="allow")
    return f"/api/agent-definitions/{agent.pk}/copy/", AgentDefinition, "agent", tool


def _mcp_tool_with_hidden_secret(items, acme, support_role):
    tool = items["mcp_tool"].B
    secret = ITEM_FACTORIES["secret"](acme, "Payroll key")
    give_rule(support_role, secret, 0)
    tool.auth_secret = secret
    tool.save(update_fields=["auth_secret"])
    return f"/api/mcp-tools/{tool.pk}/copy/", McpTool, "mcp tool", secret


COPIES_WITH_A_HIDDEN_REFERENCE = {
    "flow using an agent": lambda items, acme, role: _flow_using_hidden_agent(items),
    "agent whose surface uses a tool": lambda items, acme, role: (
        _agent_with_surface_using_hidden_tool(items)
    ),
    "MCP tool sending a secret": _mcp_tool_with_hidden_secret,
}


@pytest.mark.parametrize("source", COPIES_WITH_A_HIDDEN_REFERENCE)
def test_copy_is_refused_naming_an_agent_the_copier_cannot_access(
    support_client, support_role, acme, items, source
):
    url, model, noun, referenced = COPIES_WITH_A_HIDDEN_REFERENCE[source](
        items, acme, support_role
    )
    before = model.objects.count()

    response = support_client.post(url, {}, format="json")

    assert response.status_code == 403, response.content
    body = response.json()
    referenced_noun = {"AgentDefinition": "agent", "PythonCodeTool": "python tool"}.get(
        type(referenced).__name__, "secret"
    )
    assert error_text(body) == (
        f'Can\'t copy: this {noun} uses the {referenced_noun} "{referenced.name}", '
        "which you can't access."
    )
    assert {(entry["id"], entry["name"]) for entry in error_context(body)["denied_entities"]} == {
        (None, referenced.name)
    }
    assert model.objects.count() == before


def test_built_in_tool_is_exportable_by_a_role_with_rules(acme, items, django_user_model):
    """A built-in tool takes no rule: whoever passes the tools export gate exports it,
    here a role whose only Export on tools comes from a rule on another tool."""
    built_in = make_python_tool("Built-in search", built_in=True)
    role = make_role(acme, "Tool exporter", **{ResourceType.TOOLS.value: int(READ)})
    give_rule(role, items["python_tool"].B, READ | EXPORT)
    user = django_user_model.objects.create_user(email="tools@example.com", password="x-Pass123!")
    OrganizationUser.objects.create(user=user, org=acme, role=role)

    response = start_export(client_of(user, acme), "python tools", built_in.pk)

    assert response.status_code == 202, response.content
    finished = run_job(response.json()["job_id"])
    assert finished.job.status == TransferJob.Status.COMPLETED, finished.job.error


# ---- a version's secrets ----

PAYROLL_CODE = 'def main():\n    return get_secret("Payroll key")\n'

# The rule on the secret the version's code declares; whether the live flow's code still
# declares it, and with the version's code or changed since; what the restore answers;
# and whether the secret is linked afterwards.
DECLARED_SECRETS = {
    "new, usable": (READ | USE, "no", 200, True),
    "new, view only": (READ, "no", 403, False),
    "new, hidden": (0, "no", 200, False),
    "held under the same code, view only": (READ, "same code", 200, True),
    "held under the same code, hidden": (0, "same code", 200, True),
    "held under changed code, view only": (READ, "changed code", 403, True),
    "held under changed code, hidden": (0, "changed code", 403, True),
}


@pytest.mark.parametrize("case", DECLARED_SECRETS)
def test_restore_needs_use_on_each_secret_the_version_newly_declares(
    support_client, support_role, acme, items, case
):
    """No Use on any secret: each newly declared secret, and each held one whose code the
    restore changes, needs Use itself; held ones under unchanged code need nothing."""
    rule, held_now, status, linked = DECLARED_SECRETS[case]
    flow = items["flow"].B
    secret = ITEM_FACTORIES["secret"](acme, "Payroll key")
    give_rule(support_role, secret, rule)
    code = PythonCode.objects.create(code=PAYROLL_CODE, entrypoint="main")
    code.secrets.set([secret])
    node = PythonNode.objects.create(graph=flow, node_name="pay", python_code=code)
    version = GraphVersioningService().save_version(graph=flow, name="declares the key")
    if held_now == "no":
        code.secrets.clear()
    if held_now == "changed code":
        code.code = PAYROLL_CODE + "# edited since\n"
        code.save(update_fields=["code"])
    flow.refresh_from_db()

    response = support_client.post(
        f"/api/graph-versions/{version.id}/restore/",
        {"save_version": flow.save_version},
        format="json",
    )

    assert response.status_code == status, response.content
    restored_code = PythonNode.objects.get(graph=flow).python_code
    assert (secret.pk in restored_code.secrets.values_list("pk", flat=True)) is linked
    if status == 403:
        # Out of sight, it is named without its id, as the flow's reference to it shows it.
        refused = ("use",) if rule & READ else ("read", "use")
        assert error_context(response.json())["denied_entities"] == [
            {
                "entity_type": "secret",
                "id": secret.pk if rule & READ else None,
                "name": "Payroll key",
                "action": action,
            }
            for action in refused
        ]
        assert PythonNode.objects.get(graph=flow).pk == node.pk
    elif not linked:
        # Out of sight, the secret comes back as a deleted one does.
        assert [warning["reason"] for warning in response.json()["warnings"]] == [
            'Secret "Payroll key" was declared when this version was saved, but it no '
            "longer exists in this organization. The declaration is dropped."
        ]


def test_restore_needs_use_on_a_secret_another_node_holds(
    support_client, support_role, acme, items
):
    """A declaration is compared with its own code's only: under unchanged code, a secret
    held by another node of the flow is a new reference for this one."""
    flow = items["flow"].B
    secret = ITEM_FACTORIES["secret"](acme, "Payroll key")
    give_rule(support_role, secret, READ)
    codes = []
    for node_name in ("holder", "reader"):
        code = PythonCode.objects.create(code=PAYROLL_CODE, entrypoint="main")
        code.secrets.set([secret])
        PythonNode.objects.create(graph=flow, node_name=node_name, python_code=code)
        codes.append(code)
    version = GraphVersioningService().save_version(graph=flow, name="both declare the key")
    codes[1].secrets.clear()
    flow.refresh_from_db()

    response = support_client.post(
        f"/api/graph-versions/{version.id}/restore/",
        {"save_version": flow.save_version},
        format="json",
    )

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "secret", "id": secret.pk, "name": "Payroll key", "action": "use"}
    ]
    assert not PythonNode.objects.get(node_name="reader").python_code.secrets.exists()


# The rule on a Telegram trigger's bot token, whether the live flow still holds the
# trigger, and what the restore answers.
BOT_TOKENS = {
    "new, usable": (READ | USE, False, 200),
    "new, view only": (READ, False, 403),
    "held, view only": (READ, True, 200),
}


@pytest.mark.parametrize("case", BOT_TOKENS)
def test_restore_needs_use_on_a_bot_token_the_flow_does_not_hold(
    support_client, support_role, acme, items, case
):
    rule, held_now, status = BOT_TOKENS[case]
    # A Telegram trigger lands in the flow restored into, which needs Run on it: flow A
    # takes Edit and Run from the Default Actions.
    flow = items["flow"].A
    token = ITEM_FACTORIES["secret"](acme, "Bot key")
    give_rule(support_role, token, rule)
    trigger = TelegramTriggerNode.objects.create(
        graph=flow, node_name="bot", telegram_bot_api_key_secret=token
    )
    version = GraphVersioningService().save_version(graph=flow, name="with the bot")
    if not held_now:
        trigger.delete()
    flow.refresh_from_db()

    response = support_client.post(
        f"/api/graph-versions/{version.id}/restore/",
        {"save_version": flow.save_version},
        format="json",
    )

    assert response.status_code == status, response.content
    held = TelegramTriggerNode.objects.filter(graph=flow, telegram_bot_api_key_secret=token)
    if status == 403:
        assert error_context(response.json())["denied_entities"] == [
            {"entity_type": "secret", "id": token.pk, "name": "Bot key", "action": "use"}
        ]
        assert not held.exists()
    else:
        assert held.count() == 1


def test_restore_without_run_on_the_flow_is_refused_before_its_bot_token(
    support_client, support_role, acme, items
):
    """Both refuse: Run on the flow restored into answers, as on every restore path."""
    flow = items["flow"].B
    token = ITEM_FACTORIES["secret"](acme, "Bot key")
    give_rule(support_role, token, READ)
    trigger = TelegramTriggerNode.objects.create(
        graph=flow, node_name="bot", telegram_bot_api_key_secret=token
    )
    version = GraphVersioningService().save_version(graph=flow, name="with the bot")
    trigger.delete()
    flow.refresh_from_db()

    response = support_client.post(
        f"/api/graph-versions/{version.id}/restore/",
        {"save_version": flow.save_version},
        format="json",
    )

    assert response.status_code == 403, response.content
    assert error_codes(response.json())[0] == "flow_with_trigger_nodes_requires_use_permission"
    assert not TelegramTriggerNode.objects.filter(graph=flow).exists()


# ---- what a flow copy references ----


def _referencing(flow, acme, support_role, reference, rule=0):
    """Make `flow` reference one item of the kind `reference` names, with `rule` on it; return it."""
    if reference == "subflow":
        target = Graph.objects.create(name="Payroll run", org=acme)
        SubGraphNode.objects.create(graph=flow, node_name="sub", subgraph=target)
    elif reference == "knowledge source":
        target = ITEM_FACTORIES["knowledge_source"](acme, "Payroll docs")
        KnowledgeNode.objects.create(graph=flow, node_name="docs", source_collection=target)
    elif reference == "bot token":
        target = ITEM_FACTORIES["secret"](acme, "Bot key")
        TelegramTriggerNode.objects.create(
            graph=flow, node_name="bot", telegram_bot_api_key_secret=target
        )
    else:  # a secret the code declares
        target = ITEM_FACTORIES["secret"](acme, "Payroll key")
        code = PythonCode.objects.create(code=PAYROLL_CODE, entrypoint="main")
        code.secrets.set([target])
        PythonNode.objects.create(graph=flow, node_name="pay", python_code=code)
    give_rule(support_role, target, rule)
    return target


@pytest.mark.parametrize(
    ("reference", "noun"),
    [
        ("subflow", "flow"),
        ("knowledge source", "knowledge source"),
        ("bot token", "secret"),
        ("secret the code declares", "secret"),
    ],
)
def test_flow_copy_is_refused_for_each_reference_it_would_carry(
    support_client, support_role, acme, items, reference, noun
):
    flow = items["flow"].B
    target = _referencing(flow, acme, support_role, reference)
    name = getattr(target, "collection_name", None) or target.name
    flows_before = Graph.objects.count()

    response = support_client.post(f"/api/graphs/{flow.pk}/copy/", {}, format="json")

    assert response.status_code == 403, response.content
    assert error_text(response.json()) == (
        f'Can\'t copy: this flow uses the {noun} "{name}", which you can\'t access.'
    )
    assert {(entry["id"], entry["name"]) for entry in error_context(response.json())["denied_entities"]} == {
        (None, name)
    }
    assert Graph.objects.count() == flows_before


def test_flow_copy_gives_no_access_to_a_file_the_copier_cannot_view(
    support_client, support_role, acme, items
):
    """A file is no reference a copy refuses on: the copy keeps only the Flow files actions
    the copier holds, so it gives none on a file they cannot view. The node's own surface
    row is copied as it is, and the file reads as null on it for the copier."""
    flow = items["flow"].B
    [salaries] = store(acme, "payroll/salaries.csv")
    give_rule(support_role, salaries, 0)
    GraphStorageFilePermission.objects.create(
        graph=flow, storage_file=salaries, permissions=int(READ)
    )
    node = TaskNode.objects.create(graph=flow, node_name="files")
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=node),
        storage_file=salaries,
        can_view="allow",
    )

    copied = support_client.post(f"/api/graphs/{flow.pk}/copy/", {}, format="json")

    assert copied.status_code == 201, copied.content
    copy = Graph.objects.get(pk=copied.json()["id"])
    assert not GraphStorageFilePermission.objects.filter(graph=copy).exists()
    copied_node = support_client.get(f"/api/tasknodes/{TaskNode.objects.get(graph=copy).pk}/")
    assert copied_node.status_code == 200, copied_node.content
    [inline_row] = copied_node.json()["inline_surface"]["storage_items"]
    assert inline_row["storage_file"] is None


def test_flow_copy_names_a_declared_secret_in_view_without_use(
    support_client, support_role, acme, items
):
    flow = items["flow"].B
    secret = _referencing(flow, acme, support_role, "secret the code declares", rule=READ)

    response = support_client.post(f"/api/graphs/{flow.pk}/copy/", {}, format="json")

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "secret", "id": secret.pk, "name": "Payroll key", "action": "use"}
    ]


@pytest.mark.parametrize("rule", [READ, 0], ids=["view only", "hidden"])
def test_python_tool_copy_names_a_declared_secret_without_use(
    support_client, support_role, acme, items, rule
):
    tool = items["python_tool"].B
    secret = ITEM_FACTORIES["secret"](acme, "Payroll key")
    give_rule(support_role, secret, rule)
    tool.python_code.secrets.set([secret])
    tools_before = PythonCodeTool.objects.count()

    response = support_client.post(f"/api/python-code-tool/{tool.pk}/copy/", {}, format="json")

    assert response.status_code == 403, response.content
    assert error_text(response.json()) == (
        'Can\'t copy: this python tool uses the secret "Payroll key", which you can\'t access.'
    )
    assert {(entry["id"], entry["action"]) for entry in error_context(response.json())["denied_entities"]} == (
        {(secret.pk, "use")} if rule else {(None, "read"), (None, "use")}
    )
    assert PythonCodeTool.objects.count() == tools_before


def test_a_refused_reference_never_names_an_internal_secret(support_user, acme):
    internal = Secret.all_objects.create(
        name="storage admin", value="ciphertext", org=acme, system=True
    )
    guard = EntityReferenceGuard(EntityPermissionResolver.for_user(support_user, acme.id))

    guard.assert_may_reference({"secret": [internal.pk]})


# ---- sessions ----


def test_session_export_leaves_out_sub_sessions_of_flows_not_exportable(support_client, items):
    """A sub-session follows its own flow: one of a flow the creator may not export is
    left out, named by its flow; a hidden flow's id is not told."""
    flows = items["flow"]
    parent = Session.objects.create(graph=flows.B, status=Session.SessionStatus.END)
    exported_child = Session.objects.create(
        graph=flows.B, status=Session.SessionStatus.END, parent_session=parent
    )
    for flow in (flows.A, flows.C):
        Session.objects.create(graph=flow, status=Session.SessionStatus.END, parent_session=parent)
    # A sub-session whose flow is gone follows no flow, so nothing leaves it out.
    flowless_child = Session.objects.create(
        graph=None, status=Session.SessionStatus.END, parent_session=parent
    )
    binned = Graph.objects.create(name="Archived flow", org=flows.B.org)
    Session.objects.create(graph=binned, status=Session.SessionStatus.END, parent_session=parent)
    binned.delete()

    finished = run_job(start_export(support_client, "sessions", parent.pk).json()["job_id"])

    assert finished.job.status == TransferJob.Status.COMPLETED, finished.job.error
    exported = json.loads(finished.members["sessions.json"])[EntityType.SESSION]
    assert sorted(entry["session"]["id"] for entry in exported) == sorted(
        [parent.pk, exported_child.pk, flowless_child.pk]
    )
    excluded = finished.job.result["excluded"]
    assert len(excluded) == 3
    assert {(entry["entity_id"], entry["name"]) for entry in excluded} == {
        (flows.A.pk, "flow A"),
        (None, "flow C"),
        (None, "Archived flow"),
    }


def test_exporting_all_sessions_takes_only_flows_the_caller_may_export(support_client, items):
    flows = items["flow"]
    sessions = {
        letter: Session.objects.create(
            graph=getattr(flows, letter), status=Session.SessionStatus.END
        )
        for letter in "ABC"
    }

    def export_all(**filters):
        return support_client.post("/api/sessions/export-jobs/", filters, format="json")

    every_session = export_all()
    of_a_view_only_flow = export_all(graph_id=flows.A.pk)
    of_a_hidden_flow = export_all(graph_id=flows.C.pk)
    of_a_missing_flow = export_all(graph_id=MISSING_ID)

    assert every_session.status_code == 202, every_session.content
    assert TransferJob.objects.get().request["ids"] == [sessions["B"].pk]
    assert of_a_view_only_flow.status_code == 403, of_a_view_only_flow.content
    assert error_context(of_a_view_only_flow.json())["denied_entities"] == [
        {"entity_type": "flow", "id": flows.A.pk, "name": "flow A", "action": "export"}
    ]
    assert of_a_hidden_flow.status_code == 404, of_a_hidden_flow.content
    assert without_digits(of_a_hidden_flow) == without_digits(of_a_missing_flow)
def test_node_export_reaches_only_nodes_of_its_own_flow(support_client, items):
    """Nodes follow their flow: one of a hidden flow, named under an exportable one, is not found."""
    flows = items["flow"]
    own = TaskNode.objects.create(graph=flows.B, node_name="own")
    hidden = TaskNode.objects.create(graph=flows.C, node_name="hidden")

    def export_nodes(node_id):
        response = support_client.post(
            f"/api/graphs/{flows.B.pk}/partial-export-jobs/",
            {"task_node_list": [node_id]},
            format="json",
        )
        assert response.status_code == 202, response.content
        return run_job(response.json()["job_id"])

    of_a_hidden_flow, of_its_own_flow = export_nodes(hidden.pk), export_nodes(own.pk)

    assert of_a_hidden_flow.job.status == TransferJob.Status.FAILED
    assert of_a_hidden_flow.job.error["code"] == "not_found"
    assert of_a_hidden_flow.members == {}
    assert of_its_own_flow.job.status == TransferJob.Status.COMPLETED, of_its_own_flow.job.error
