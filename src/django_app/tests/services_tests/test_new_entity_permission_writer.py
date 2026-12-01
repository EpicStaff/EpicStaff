"""What a role's access to an item is at the moment the item is created.

The custom roles "Support" and "Auditors" of Acme have the checkbox "apply the Default
Actions to new items" off for every resource type that has it; "Sales" has it on. An item
created by a member of another role is hidden from a role with the checkbox off by an own
rule with no actions; the role of whoever created the item never gets that rule.
"""

import json
import os
from itertools import count
from unittest.mock import patch

import pytest
from agents.models import AgentDefinition
from agents.services.agent_definition_copy_service import AgentDefinitionCopyService
from ai_models.models import Provider
from django.db import connection, transaction
from django.db.models.signals import post_save
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient
from storage_credentials.services.org_credential_store import org_credential_store

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions import ENTITY_PERMISSION_KINDS, kind_for, kind_for_model
from rbac.access.entity_permissions.editor import RolePermissionEditor
from rbac.access.entity_permissions.new_entity_writer import NewEntityPermissionWriter
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import (
    Organization,
    OrganizationUser,
    Role,
    RoleFileEntityPermission,
    RolePermission,
    RolePythonToolEntityPermission,
    RoleSecretEntityPermission,
)
from rbac.models.enums import Permission, ResourceType
from tables.graph_versioning.services import GraphVersioningService
from tables.import_export.archive import ExportArchiveWriter, ImportArchive
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.import_service import ImportService
from tables.import_export.strategies.source_collection import SourceCollectionStrategy
from tables.management.commands.upload_tools import upload_tools
from tables.models import Graph, McpTool, PythonCode, PythonCodeTool, Secret, StorageFile
from tables.models.knowledge_models import SourceCollection
from tables.services.copy_services.graph_copy_service import GraphCopyService
from tables.services.copy_services.mcp_tool_copy_service import McpToolCopyService
from tables.services.copy_services.python_code_tool_copy_service import PythonCodeToolCopyService
from tables.services.knowledge_services.collection_management_service import (
    CollectionManagementService,
)
from tables.services.quickstart_service import QuickstartService
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.restore_service import RestoreService
from tables.services.storage_service.db_sync import StorageFileSync
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

NO_ACTIONS = 0
NO_RULE = None
EVERY_ACTION = int(~Permission(0))
ROLE_TABLES = '"rbac_role'

# The kinds a role chooses the checkbox for. Read from the registry, so a kind added
# there is tested here without being listed.
KINDS_WITH_CHECKBOX = [kind for kind in ENTITY_PERMISSION_KINDS.values() if kind.supports_auto_grant]
FLOW = kind_for("flow")
AGENT = kind_for("agent")
PYTHON_TOOL = kind_for("python_tool")
MCP_TOOL = kind_for("mcp_tool")
KNOWLEDGE_SOURCE = kind_for("knowledge_source")
SECRET = kind_for("secret")
FILE = kind_for("file")

_unique_number = count(1)


def unique(name):
    return f"{name} {next(_unique_number)}"


# --- roles and people -----------------------------------------------------------------------


def make_role(org, name, *, new_items_checkbox, **fields):
    """A custom role holding every action by default, with the checkbox set for every type."""
    role = Role.objects.create(name=name, org=org, **fields)
    RolePermission.objects.bulk_create(
        RolePermission(
            role=role,
            resource_type=resource_type.value,
            permissions=EVERY_ACTION,
            allowed_permissions=EVERY_ACTION,
            auto_grant_new_entities=new_items_checkbox,
        )
        for resource_type in ResourceType
    )
    return role


def make_member(django_user_model, org, role, email):
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


@pytest.fixture
def support(acme):
    return make_role(acme, "Support", new_items_checkbox=False)


@pytest.fixture
def auditors(acme):
    return make_role(acme, "Auditors", new_items_checkbox=False)


@pytest.fixture
def sales(acme):
    return make_role(acme, "Sales", new_items_checkbox=True)


@pytest.fixture
def support_member(django_user_model, acme, support):
    return make_member(django_user_model, acme, support, "support-member@example.com")


@pytest.fixture
def writer():
    return NewEntityPermissionWriter()


def rule_mask(role, item):
    """The actions of the role's own rule on the item; NO_RULE when it has none."""
    kind = kind_for_model(type(item))
    return (
        kind.rule_model.objects.filter(role=role, **{kind.link_field: item})
        .values_list("permissions", flat=True)
        .first()
    )


def rules_of(kind):
    return kind.rule_model.objects.all()


def actions_on(role, item):
    """What a member of the role may do with the item."""
    kind = kind_for_model(type(item))
    resolver = EntityPermissionResolver(EffectivePermissions.from_role(role), role.org_id)
    return resolver.mask_of(kind, item)


# --- an unsaved row of each kind -----------------------------------------------------------


def new_python_tool(org, name, **fields):
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main", global_kwargs={})
    return PythonCodeTool(name=name, description="d", python_code=code, org=org, **fields)


# NOTE: a kind added to the registry with the checkbox needs its row here; the tests
# below then cover it on every path that needs no code of its own to create a row.
NEW_ROW = {
    "flow": lambda org, name, **fields: Graph(name=name, org=org, **fields),
    "agent": lambda org, name, **fields: AgentDefinition(name=name, org=org, **fields),
    "python_tool": new_python_tool,
    "mcp_tool": lambda org, name, **fields: McpTool(
        name=name, transport="http://mcp.example.com/sse", tool_name="search", org=org, **fields
    ),
    "knowledge_source": lambda org, name, **fields: SourceCollection(
        collection_name=name, org=org, **fields
    ),
    "secret": lambda org, name, **fields: Secret(name=name, value="encrypted", org=org, **fields),
}


def new_row(kind, org, **fields):
    assert kind.code in NEW_ROW, f"Add an unsaved row of the kind {kind.code!r} to NEW_ROW."
    return NEW_ROW[kind.code](org, unique(kind.code), **fields)


def saved_row(kind, org, **fields):
    row = new_row(kind, org, **fields)
    row.save()
    return row


def kind_id(kind):
    return kind.code


# --- every path of the product that creates an item ------------------------------------------


def client_of(user, org):
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


def created_over_api(model, url, body):
    def create(org, user):
        response = client_of(user, org).post(url, body(), format="json")
        assert response.status_code == 201, response.content
        return model.all_objects.get(pk=response.json()[model._meta.pk.name])

    return create


def imported(entity_type, kind):
    """Export an item of another organization and import it into `org` as `user`."""

    def create(org, user):
        other_org = Organization.objects.create(name=unique("Exporter"))
        source = saved_row(kind, other_org)
        export_data = (
            ExportService(entity_registry)
            .export_entities(entity_type, [source.pk], policy=UNRESTRICTED_EXPORT_POLICY)
            .data
        )
        id_mapper, _ = ImportService(entity_registry).import_data(
            export_data, main_entity=entity_type, org_id=org.id, user=user
        )
        return kind.model.objects.get(pk=id_mapper.get(entity_type, source.pk))

    return create


def copied(kind, copy):
    def create(org, user):
        return copy(saved_row(kind, org), org, user)

    return create


def flow_from_version(org, user):
    version = GraphVersioningService().save_version(saved_row(FLOW, org), "v1")
    result = GraphVersioningService().create_graph_from_version(version, user=user)
    return Graph.objects.get(pk=result["graph_id"])


def collection_from_archive(org, user):
    other_org = Organization.objects.create(name=unique("Exporter"))
    source = saved_row(KNOWLEDGE_SOURCE, other_org)
    export_data = (
        ExportService(entity_registry)
        .export_entities(
            EntityType.SOURCE_COLLECTION, [source.pk], policy=UNRESTRICTED_EXPORT_POLICY
        )
        .data
    )
    with ExportArchiveWriter() as archive_writer:
        archive_writer.write_envelope(export_data)
        for entry in export_data[EntityType.SOURCE_COLLECTION]:
            SourceCollectionStrategy().write_archive_members(entry, archive_writer)
    try:
        with ImportArchive.open(archive_writer.path) as archive:
            id_mapper, _ = ImportService(entity_registry).import_data(
                archive.envelope(),
                main_entity=EntityType.SOURCE_COLLECTION,
                org_id=org.id,
                user=user,
                archive=archive,
            )
    finally:
        os.remove(archive_writer.path)
    return SourceCollection.objects.get(pk=id_mapper.get(EntityType.SOURCE_COLLECTION, source.pk))


def secret_from_quickstart(org, user):
    Provider.objects.get_or_create(name="openai")
    before = set(Secret.objects.filter(org=org).values_list("pk", flat=True))
    result = QuickstartService().quickstart(
        provider="openai", api_key="sk-test", org_id=org.id, user=user
    )
    assert result["success"], result
    return Secret.objects.filter(org=org).exclude(pk__in=before).get()


# The kind, how the item comes to be, and the code that makes it as `user` in `org`.
CREATE_PATHS = [
    (FLOW, "POST /api/graphs/", created_over_api(Graph, "/api/graphs/", lambda: {"name": unique("flow")})),
    (
        FLOW,
        "copy",
        copied(FLOW, lambda flow, org, user: GraphCopyService().copy(flow, org_id=org.id, user=user)),
    ),
    (FLOW, "import", imported(EntityType.GRAPH, FLOW)),
    (FLOW, "new flow from a version", flow_from_version),
    (
        AGENT,
        "POST /api/agent-definitions/",
        created_over_api(
            AgentDefinition,
            "/api/agent-definitions/",
            lambda: {
                "name": unique("agent"),
                "instruction_list": [{"name": "Instruction_1.md", "content": "do things"}],
            },
        ),
    ),
    (
        AGENT,
        "copy",
        copied(
            AGENT,
            lambda agent, org, user: AgentDefinitionCopyService().copy(
                agent, org_id=org.id, user=user
            ),
        ),
    ),
    (AGENT, "import", imported(EntityType.AGENT_DEFINITION, AGENT)),
    (
        PYTHON_TOOL,
        "POST /api/python-code-tool/",
        created_over_api(
            PythonCodeTool,
            "/api/python-code-tool/",
            lambda: {
                "name": unique("python tool"),
                "description": "d",
                "python_code": {"code": "x", "entrypoint": "main", "libraries": []},
            },
        ),
    ),
    (
        PYTHON_TOOL,
        "copy",
        copied(
            PYTHON_TOOL,
            lambda tool, org, user: PythonCodeToolCopyService().copy(
                tool, org_id=org.id, user=user
            ),
        ),
    ),
    (PYTHON_TOOL, "import", imported(EntityType.PYTHON_CODE_TOOL, PYTHON_TOOL)),
    (
        MCP_TOOL,
        "POST /api/mcp-tools/",
        created_over_api(
            McpTool,
            "/api/mcp-tools/",
            lambda: {"name": unique("mcp tool"), "transport": "http://mcp", "tool_name": "search"},
        ),
    ),
    (
        MCP_TOOL,
        "copy",
        copied(
            MCP_TOOL,
            lambda tool, org, user: McpToolCopyService().copy(tool, org_id=org.id, user=user),
        ),
    ),
    (MCP_TOOL, "import", imported(EntityType.MCP_TOOL, MCP_TOOL)),
    (
        KNOWLEDGE_SOURCE,
        "POST /api/source-collections/",
        created_over_api(
            SourceCollection,
            "/api/source-collections/",
            lambda: {"collection_name": unique("collection")},
        ),
    ),
    (
        KNOWLEDGE_SOURCE,
        "copy",
        copied(
            KNOWLEDGE_SOURCE,
            lambda collection, org, user: CollectionManagementService.copy_collection(
                collection.pk, org_id=org.id, user=user
            ),
        ),
    ),
    (KNOWLEDGE_SOURCE, "import", collection_from_archive),
    (
        SECRET,
        "POST /api/secrets/",
        created_over_api(
            Secret, "/api/secrets/", lambda: {"name": unique("SECRET"), "value": "sk-live-abc123"}
        ),
    ),
    (SECRET, "quickstart", secret_from_quickstart),
]


@pytest.fixture(
    params=[create for _, _, create in CREATE_PATHS],
    ids=[f"{kind.code}: {label}" for kind, label, _ in CREATE_PATHS],
)
def create_item(request):
    return request.param


@pytest.mark.django_db
def test_role_with_checkbox_off_gets_a_no_actions_rule(create_item, acme, admin_acme, support):
    item = create_item(acme, admin_acme)

    assert rule_mask(support, item) == NO_ACTIONS
    assert actions_on(support, item) == NO_ACTIONS


@pytest.mark.django_db
def test_creators_own_role_gets_no_rule_even_with_checkbox_off(
    create_item, acme, support, support_member, auditors
):
    item = create_item(acme, support_member)

    assert rule_mask(support, item) is NO_RULE
    assert actions_on(support, item) != NO_ACTIONS
    # The exemption is the creator's role alone.
    assert rule_mask(auditors, item) == NO_ACTIONS


@pytest.mark.django_db(transaction=True)
def test_every_create_path_writes_the_item_and_its_rules_in_one_transaction(acme, admin_acme):
    # No transaction is open around this test, so the one seen is the path's own.
    in_a_transaction = {}

    def record(sender, instance, created, **kwargs):
        if created:
            in_a_transaction[sender, instance.pk] = connection.in_atomic_block

    for kind in KINDS_WITH_CHECKBOX:
        post_save.connect(record, sender=kind.model)
    try:
        without_a_transaction = [
            f"{kind.code}: {label}"
            for kind, label, create in CREATE_PATHS
            for item in [create(acme, admin_acme)]
            if not in_a_transaction[type(item), item.pk]
        ]
    finally:
        for kind in KINDS_WITH_CHECKBOX:
            post_save.disconnect(record, sender=kind.model)

    assert without_a_transaction == []


def test_every_kind_with_the_checkbox_has_its_create_paths_tested():
    kinds_with_a_path = {kind for kind, _, _ in CREATE_PATHS}

    assert kinds_with_a_path == set(KINDS_WITH_CHECKBOX)


# --- the first save of every kind, whatever code makes it ------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("kind", KINDS_WITH_CHECKBOX, ids=kind_id)
def test_first_save_hides_the_item_from_a_role_with_checkbox_off(kind, acme, admin_acme, support):
    item = saved_row(kind, acme, created_by=admin_acme)

    assert rule_mask(support, item) == NO_ACTIONS
    assert actions_on(support, item) == NO_ACTIONS


@pytest.mark.django_db
@pytest.mark.parametrize("kind", KINDS_WITH_CHECKBOX, ids=kind_id)
def test_role_with_checkbox_on_gets_no_rule(kind, acme, admin_acme, sales, support):
    item = saved_row(kind, acme, created_by=admin_acme)

    assert rule_mask(sales, item) is NO_RULE
    assert actions_on(sales, item) != NO_ACTIONS
    assert rule_mask(support, item) == NO_ACTIONS


@pytest.mark.django_db
def test_role_without_a_row_for_the_resource_type_gets_no_rule(acme, admin_acme):
    no_access_yet = Role.objects.create(name="No access yet", org=acme)

    flow = saved_row(FLOW, acme, created_by=admin_acme)

    assert rule_mask(no_access_yet, flow) is NO_RULE


@pytest.mark.django_db
def test_checkbox_off_for_another_resource_type_gets_no_rule(acme, admin_acme, sales):
    RolePermission.objects.filter(role=sales, resource_type=ResourceType.AGENTS.value).update(
        auto_grant_new_entities=False
    )

    flow = saved_row(FLOW, acme, created_by=admin_acme)
    agent = saved_row(AGENT, acme, created_by=admin_acme)

    assert rule_mask(sales, flow) is NO_RULE
    assert rule_mask(sales, agent) == NO_ACTIONS


@pytest.mark.django_db
def test_role_of_another_organization_gets_no_rule(acme, beta, admin_acme, support):
    beta_support = make_role(beta, "Support", new_items_checkbox=False)

    flow = saved_row(FLOW, acme, created_by=admin_acme)

    assert rule_mask(beta_support, flow) is NO_RULE
    assert rule_mask(support, flow) == NO_ACTIONS


@pytest.mark.django_db
@pytest.mark.parametrize("stored_in_the_organization", [False, True])
def test_built_in_roles_get_no_rule(stored_in_the_organization, acme, admin_acme, role_member):
    built_in = role_member
    if stored_in_the_organization:
        built_in = make_role(acme, "Built-in", new_items_checkbox=False, is_built_in=True)
    RolePermission.objects.filter(role=built_in).update(auto_grant_new_entities=False)

    flow = saved_row(FLOW, acme, created_by=admin_acme)

    assert rule_mask(built_in, flow) is NO_RULE


@pytest.mark.django_db
def test_item_without_a_creator_is_hidden_from_every_role_with_checkbox_off(
    acme, support, auditors
):
    flow = saved_row(FLOW, acme)

    assert rule_mask(support, flow) == NO_ACTIONS
    assert rule_mask(auditors, flow) == NO_ACTIONS


@pytest.mark.django_db
def test_creator_who_is_no_member_of_the_organization_exempts_no_role(
    django_user_model, acme, beta, support, superadmin
):
    beta_support = make_role(beta, "Support", new_items_checkbox=False)
    member_of_beta = make_member(django_user_model, beta, beta_support, "beta@example.com")

    by_superadmin = saved_row(FLOW, acme, created_by=superadmin)
    by_outsider = saved_row(FLOW, acme, created_by=member_of_beta)

    assert rule_mask(support, by_superadmin) == NO_ACTIONS
    assert rule_mask(support, by_outsider) == NO_ACTIONS


@pytest.mark.django_db
def test_role_of_the_creator_is_read_in_the_organization_of_the_item(
    acme, beta, support, support_member, auditors
):
    beta_support = make_role(beta, "Support", new_items_checkbox=False)
    beta_auditors = make_role(beta, "Auditors", new_items_checkbox=False)
    OrganizationUser.objects.create(user=support_member, org=beta, role=beta_auditors)

    in_acme = saved_row(FLOW, acme, created_by=support_member)
    in_beta = saved_row(FLOW, beta, created_by=support_member)

    assert rule_mask(support, in_acme) is NO_RULE
    assert rule_mask(auditors, in_acme) == NO_ACTIONS
    assert rule_mask(beta_auditors, in_beta) is NO_RULE
    assert rule_mask(beta_support, in_beta) == NO_ACTIONS


@pytest.mark.django_db
def test_member_of_a_role_with_checkbox_off_sees_only_flows_of_their_own_role(
    acme, admin_acme, support, support_member
):
    by_admin = saved_row(FLOW, acme, created_by=admin_acme)
    by_support = saved_row(FLOW, acme, created_by=support_member)

    response = client_of(support_member, acme).get("/api/graphs/")

    assert {flow["id"] for flow in response.json()["results"]} == {by_support.pk}
    assert client_of(support_member, acme).get(f"/api/graphs/{by_admin.pk}/").status_code == 404


# --- what is no creation, and what gets no rule ----------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("kind", KINDS_WITH_CHECKBOX, ids=kind_id)
def test_restore_from_bin_writes_nothing(kind, acme, admin_acme, support):
    item = saved_row(kind, acme, created_by=admin_acme)
    # An admin lets the role see the item again: its rule is removed.
    rules_of(kind).delete()

    move_to_recycle_bin(item, admin_acme)
    RestoreService.restore(item)

    assert kind.model.objects.filter(pk=item.pk).exists()
    assert not rules_of(kind).exists()


@pytest.mark.django_db
def test_saving_an_item_again_writes_nothing(acme, admin_acme, support):
    flow = saved_row(FLOW, acme, created_by=admin_acme)
    rules_of(FLOW).delete()

    flow.description = "Answers refund questions"
    flow.save()

    assert not rules_of(FLOW).exists()


@pytest.fixture
def catalog_tool_path(tmp_path_factory):
    tool_path = tmp_path_factory.mktemp("catalog_tool")
    (tool_path / "tool_data.yaml").write_text(
        "tool-data:\n"
        '  name: "Catalog Tool"\n'
        '  description: "Catalog description."\n'
        '  args-schema: "args_schema.json"\n'
        '  code-file: "main.py"\n'
        '  entrypoint: "main"\n',
        encoding="utf-8",
    )
    (tool_path / "args_schema.json").write_text(
        json.dumps({"type": "object", "properties": {}, "required": []}), encoding="utf-8"
    )
    (tool_path / "main.py").write_text("def main():\n    return 1\n", encoding="utf-8")
    return tool_path


@pytest.mark.django_db
def test_built_in_tool_upload_and_system_secret_write_nothing(acme, support, catalog_tool_path):
    with patch(
        "tables.management.commands.upload_tools.get_all_tool_paths",
        return_value=[catalog_tool_path],
    ):
        upload_tools()
    org_credential_store.save(org=acme, access_key="access", secret_key="hidden")

    assert PythonCodeTool.objects.filter(name="Catalog Tool", built_in=True, org=None).exists()
    assert not RolePythonToolEntityPermission.objects.exists()
    assert Secret.all_objects.filter(org=acme, system=True).exists()
    assert not RoleSecretEntityPermission.objects.exists()


@pytest.mark.django_db
def test_new_file_gets_no_rule_whatever_the_stored_checkbox(acme, support, writer):
    StorageFileSync.on_bulk_upload(acme.id, files=[("contracts/acme.pdf", 1)], folders=[])
    stored = list(StorageFile.objects.filter(org=acme))

    writer.write_for(FILE, stored)

    assert stored
    assert not RoleFileEntityPermission.objects.exists()


# --- creation that skips save() ---------------------------------------------------------------

BULK_CREATE_ENTRIES = [
    pytest.param(kind, entry, id=f"{kind.code}-{entry}")
    for kind in KINDS_WITH_CHECKBOX
    for entry in [*(manager.name for manager in kind.model._meta.managers), "_base_manager"]
]


@pytest.mark.django_db
@pytest.mark.parametrize(("kind", "manager_name"), BULK_CREATE_ENTRIES)
def test_bulk_create_writes_rules_for_every_row(
    kind, manager_name, acme, beta, admin_acme, support, support_member, auditors, sales
):
    beta_support = make_role(beta, "Support", new_items_checkbox=False)
    manager = getattr(kind.model, manager_name)

    by_admin, by_support, in_beta = manager.bulk_create(
        [
            new_row(kind, acme, created_by=admin_acme),
            new_row(kind, acme, created_by=support_member),
            new_row(kind, beta),
        ]
    )

    assert rule_mask(support, by_admin) == NO_ACTIONS
    assert rule_mask(auditors, by_admin) == NO_ACTIONS
    assert rule_mask(support, by_support) is NO_RULE
    assert rule_mask(auditors, by_support) == NO_ACTIONS
    assert rule_mask(beta_support, in_beta) == NO_ACTIONS
    assert rules_of(kind).count() == 4


@pytest.mark.django_db
@pytest.mark.parametrize("kind", KINDS_WITH_CHECKBOX, ids=kind_id)
def test_bulk_create_on_a_queryset_writes_rules(kind, acme, support):
    (item,) = kind.model.objects.filter(org=acme).bulk_create([new_row(kind, acme)])

    assert rule_mask(support, item) == NO_ACTIONS


UPSERT = {"update_conflicts": True, "unique_fields": ["uuid"], "update_fields": ["description"]}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("positional", "named"),
    [
        pytest.param((), {"ignore_conflicts": True}, id="ignore_conflicts"),
        pytest.param((None, True), {}, id="ignore_conflicts given by position"),
        pytest.param((), UPSERT, id="update_conflicts"),
    ],
)
def test_bulk_create_that_cannot_tell_its_new_rows_is_refused_and_leaves_nothing(
    positional, named, acme, admin_acme, support
):
    refund_bot = saved_row(FLOW, acme, created_by=admin_acme, description="Answers refunds")
    # An admin lets the role see the flow again: its rule is removed.
    rules_of(FLOW).delete()
    rows = [
        Graph(name=refund_bot.name, org=acme, uuid=refund_bot.uuid, description="Upserted"),
        new_row(FLOW, acme),
    ]

    with pytest.raises(ValueError, match="ignore_conflicts or update_conflicts"):
        Graph.objects.bulk_create(rows, *positional, **named)

    assert list(Graph.all_objects.filter(org=acme).values_list("pk", "description")) == [
        (refund_bot.pk, "Answers refunds")
    ]
    # The flow the role may see is not hidden from it by the back door.
    assert not rules_of(FLOW).exists()


@pytest.mark.django_db(transaction=True)
def test_bulk_create_and_its_rules_are_one_transaction_of_their_own(acme, monkeypatch):
    class RulesFailed(Exception):
        pass

    def fail(self, kind, entities):
        raise RulesFailed

    monkeypatch.setattr(NewEntityPermissionWriter, "write_for", fail)

    # No transaction around the call: the rows must not stay when their rules cannot be written.
    with pytest.raises(RulesFailed):
        Graph.objects.bulk_create([new_row(FLOW, acme)])

    assert not Graph.all_objects.filter(org=acme).exists()


# --- one transaction, few queries, no other write ---------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("kind", KINDS_WITH_CHECKBOX, ids=kind_id)
def test_rows_are_written_in_the_same_transaction(kind, acme, support):
    class CreateFailed(Exception):
        pass

    with pytest.raises(CreateFailed), transaction.atomic():
        item = saved_row(kind, acme)
        written_with_the_item = rule_mask(support, item)
        raise CreateFailed

    assert written_with_the_item == NO_ACTIONS
    assert not kind.model.all_objects.filter(pk=item.pk).exists()
    assert not rules_of(kind).exists()


def statements_on_role_tables(queries):
    return [
        query["sql"].split()[0] for query in queries.captured_queries if ROLE_TABLES in query["sql"]
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("kind", KINDS_WITH_CHECKBOX, ids=kind_id)
def test_create_costs_one_select_when_no_role_has_the_checkbox_off(kind, acme, admin_acme, sales):
    row = new_row(kind, acme, created_by=admin_acme)

    with CaptureQueriesContext(connection) as queries:
        row.save()

    assert statements_on_role_tables(queries) == ["SELECT"]


@pytest.mark.django_db
@pytest.mark.parametrize("kind", KINDS_WITH_CHECKBOX, ids=kind_id)
def test_create_adds_one_insert_when_roles_are_off(kind, acme, admin_acme, support, auditors):
    row = new_row(kind, acme, created_by=admin_acme)

    with CaptureQueriesContext(connection) as queries:
        row.save()

    assert statements_on_role_tables(queries) == ["SELECT", "INSERT"]
    assert rules_of(kind).count() == 2


@pytest.mark.django_db
def test_bulk_create_costs_one_select_and_one_insert_whatever_the_number_of_rows(
    acme, beta, admin_acme, support, support_member, auditors
):
    make_role(beta, "Support", new_items_checkbox=False)
    rows = [
        new_row(FLOW, acme, created_by=admin_acme),
        new_row(FLOW, acme, created_by=support_member),
        new_row(FLOW, acme),
        new_row(FLOW, beta),
    ]

    with CaptureQueriesContext(connection) as queries:
        Graph.objects.bulk_create(rows)

    assert statements_on_role_tables(queries) == ["SELECT", "INSERT"]
    assert rules_of(FLOW).count() == 6


@pytest.mark.django_db
def test_no_actions_rule_leaves_the_computed_mask_of_the_role_as_it_is(acme, admin_acme):
    # View only, so that any action a rule held would show in the computed mask.
    view_only = int(Permission.READ)
    readers = Role.objects.create(name="Readers", org=acme)
    RolePermission.objects.bulk_create(
        RolePermission(
            role=readers,
            resource_type=resource_type,
            permissions=view_only,
            allowed_permissions=view_only,
            auto_grant_new_entities=False,
        )
        for resource_type in {kind.resource_type.value for kind in KINDS_WITH_CHECKBOX}
    )

    def computed_masks():
        return set(
            RolePermission.objects.filter(role=readers).values_list(
                "allowed_permissions", flat=True
            )
        )

    for kind in KINDS_WITH_CHECKBOX:
        saved_row(kind, acme, created_by=admin_acme)
        assert rules_of(kind).filter(role=readers).exists()
    after_the_writer = computed_masks()
    RolePermissionEditor().recompute_allowed(readers)

    assert after_the_writer == {view_only}
    # A recompute finds nothing to change, so the writer needs none.
    assert computed_masks() == {view_only}


@pytest.mark.django_db
def test_rule_an_item_already_has_is_kept(acme, admin_acme, support, writer):
    flow = saved_row(FLOW, acme, created_by=admin_acme)
    rules_of(FLOW).update(permissions=int(Permission.READ))

    writer.write_for(FLOW, [flow])

    assert rule_mask(support, flow) == int(Permission.READ)
