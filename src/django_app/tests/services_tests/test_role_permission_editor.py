"""Writing a role's access: its Default Actions, the new-items checkbox and its own rules on items."""

import pytest
from agents.models import AgentDefinition
from django.db import connection
from django.test.utils import CaptureQueriesContext

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions import kind_for
from rbac.access.entity_permissions.editor import (
    EntityRuleChange,
    RoleAccessChanges,
    RolePermissionEditor,
)
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.exceptions import FormValidationError
from rbac.governance.roles import RoleManagementService
from rbac.models import (
    Role,
    RoleAgentEntityPermission,
    RoleFileEntityPermission,
    RoleFlowEntityPermission,
    RolePermission,
    RolePythonToolEntityPermission,
    RoleSecretEntityPermission,
)
from rbac.models.enums import Permission
from tables.models import Graph, McpTool, PythonCode, PythonCodeTool, Secret, StorageFile
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.restore_service import RestoreService
from tables.services.storage_service.db_sync import StorageFileSync
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

FLOW = kind_for("flow")
AGENT = kind_for("agent")
PYTHON_TOOL = kind_for("python_tool")
MCP_TOOL = kind_for("mcp_tool")
SECRET = kind_for("secret")
FILE = kind_for("file")

READ, CREATE, UPDATE, DELETE, EXPORT, USE = (
    int(Permission.READ),
    int(Permission.CREATE),
    int(Permission.UPDATE),
    int(Permission.DELETE),
    int(Permission.EXPORT),
    int(Permission.USE),
)
NOT_FOUND = "Not found."
FLOW_RULES_TABLE = "rbac_role_flow_entity_permission"


@pytest.fixture
def editor():
    return RolePermissionEditor()


@pytest.fixture
def any_actor():
    """An actor nothing is hidden from and no ceiling holds back."""
    return EffectivePermissions(is_superadmin=True, role=None)


@pytest.fixture
def support(acme):
    """The custom role "Support", with no access yet."""
    return Role.objects.create(name="Support", org=acme, is_built_in=False)


@pytest.fixture
def refund_bot(acme):
    return Graph.objects.create(name="Refund bot", org=acme)


def access(default_actions=None, auto_grant_new_entities=None, entity_rules=()):
    return RoleAccessChanges(
        default_actions=default_actions,
        auto_grant_new_entities=auto_grant_new_entities or {},
        entity_rules=list(entity_rules),
    )


def rule(kind, item_or_id, mask):
    entity_id = item_or_id if isinstance(item_or_id, int) else item_or_id.pk
    return EntityRuleChange(kind=kind, entity_id=entity_id, mask=mask)


def default_row(role, resource_type):
    return RolePermission.objects.get(role=role, resource_type=resource_type)


def rule_masks(kind, role):
    return dict(
        kind.rule_model.objects.filter(role=role).values_list(f"{kind.link_field}_id", "permissions")
    )


def mask_on(role, kind, item):
    resolver = EntityPermissionResolver(EffectivePermissions.from_role(role), role.org_id)
    return resolver.mask_of(kind, item)


def field_errors(raised):
    return [(error["field"], error["reason"]) for error in raised.value.errors]


def store(org, *paths):
    StorageFileSync.on_bulk_upload(
        org.id,
        files=[(path, 1) for path in paths if not path.endswith("/")],
        folders=[path for path in paths if path.endswith("/")],
    )
    return [StorageFile.objects.get(org=org, path=path) for path in paths]


def make_python_tool(name, **fields):
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main", global_kwargs={})
    return PythonCodeTool.objects.create(name=name, description="", python_code=code, **fields)


# ---- what is refused ----


@pytest.mark.django_db
def test_default_edit_without_view_is_rejected(editor, support, any_actor):
    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=support, changes=access({"flows": UPDATE | EXPORT, "agents": READ}), actor=any_actor
        )

    assert field_errors(raised) == [("permissions", "Edit, Export cannot be given without View.")]
    assert raised.value.errors[0]["value"] == {
        "resource_type": "flows",
        "actions": ["update", "export"],
    }
    assert not RolePermission.objects.filter(role=support).exists()


@pytest.mark.django_db
def test_own_rule_edit_without_view_is_rejected(editor, support, refund_bot, any_actor):
    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=support, changes=access(entity_rules=[rule(FLOW, refund_bot, UPDATE)]), actor=any_actor
        )

    assert field_errors(raised) == [
        ("entity_permission_changes", "Edit cannot be given without View.")
    ]
    assert raised.value.errors[0]["value"] == {"entity_kind": "flow", "entity_id": refund_bot.pk}
    assert rule_masks(FLOW, support) == {}


@pytest.mark.django_db
def test_own_rule_with_an_action_the_kind_lacks_is_rejected(editor, support, acme, any_actor):
    agent = AgentDefinition.objects.create(name="Refund agent", org=acme)

    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=support, changes=access(entity_rules=[rule(AGENT, agent, READ | USE)]), actor=any_actor
        )

    assert field_errors(raised) == [
        ("entity_permission_changes", "Use cannot be held on this item.")
    ]
    assert not RoleAgentEntityPermission.objects.exists()


@pytest.mark.django_db
def test_file_row_cannot_hold_create_but_a_folder_row_can(editor, support, acme, any_actor):
    folder, drop_box, report = store(acme, "finance/", "inbox/", "finance/report.csv")

    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=support,
            changes=access(entity_rules=[rule(FILE, report, READ | CREATE)]),
            actor=any_actor,
        )
    assert field_errors(raised) == [
        ("entity_permission_changes", "Create cannot be held on this item.")
    ]

    editor.apply(
        role=support,
        changes=access(
            entity_rules=[rule(FILE, folder, READ | CREATE), rule(FILE, drop_box, CREATE)]
        ),
        actor=any_actor,
    )
    assert rule_masks(FILE, support) == {folder.pk: READ | CREATE, drop_box.pk: CREATE}


@pytest.mark.django_db
def test_folder_rule_with_create_still_needs_view_for_other_actions(
    editor, support, acme, any_actor
):
    (folder,) = store(acme, "finance/")

    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=support,
            changes=access(entity_rules=[rule(FILE, folder, CREATE | DELETE)]),
            actor=any_actor,
        )

    assert field_errors(raised) == [
        ("entity_permission_changes", "Delete cannot be given without View.")
    ]
    assert not RoleFileEntityPermission.objects.exists()


def _binned_flow(acme, beta):
    flow = Graph.objects.create(name="binned", org=acme)
    move_to_recycle_bin(flow, None)
    return FLOW, flow.pk


def _flow_of_another_organization(acme, beta):
    return FLOW, Graph.objects.create(name="foreign", org=beta).pk


def _flow_that_does_not_exist(acme, beta):
    return FLOW, 999_999_999


def _id_beyond_the_primary_key_column(acme, beta):
    return FLOW, 2**70


def _secret_the_platform_keeps_internal(acme, beta):
    system_row = Secret.all_objects.create(
        name="STORAGE_ADMIN", value="ciphertext", org=acme, system=True
    )
    return SECRET, system_row.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_target",
    [
        _binned_flow,
        _flow_of_another_organization,
        _flow_that_does_not_exist,
        _id_beyond_the_primary_key_column,
        _secret_the_platform_keeps_internal,
    ],
    ids=["binned", "foreign-org", "missing", "id-out-of-range", "internal-row"],
)
@pytest.mark.parametrize("mask", [READ, None], ids=["set", "reset"])
def test_rule_on_a_binned_or_foreign_or_missing_item_is_not_found(
    editor, support, acme, beta, any_actor, make_target, mask
):
    kind, entity_id = make_target(acme, beta)

    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=support, changes=access(entity_rules=[rule(kind, entity_id, mask)]), actor=any_actor
        )

    assert field_errors(raised) == [("entity_permission_changes", NOT_FOUND)]
    assert not kind.rule_model.objects.exists()


@pytest.mark.django_db
def test_rule_on_an_item_hidden_from_the_actor_is_not_found(editor, support, acme, refund_bot):
    """An actor learns nothing about an item their own role cannot view."""
    actor_role = Role.objects.create(name="Role manager", org=acme, is_built_in=False)
    RolePermission.objects.create(role=actor_role, resource_type="flows", permissions=READ)
    RoleFlowEntityPermission.objects.create(role=actor_role, graph=refund_bot, permissions=0)

    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=support,
            changes=access(entity_rules=[rule(FLOW, refund_bot, READ)]),
            actor=EffectivePermissions.from_role(actor_role),
        )

    assert field_errors(raised) == [("entity_permission_changes", NOT_FOUND)]
    assert rule_masks(FLOW, support) == {}


@pytest.mark.django_db
def test_rule_on_a_built_in_python_tool_is_rejected(editor, support, any_actor):
    built_in = make_python_tool("editor test built-in", built_in=True, org=None)

    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=support, changes=access(entity_rules=[rule(PYTHON_TOOL, built_in, READ)]), actor=any_actor
        )

    assert field_errors(raised) == [
        (
            "entity_permission_changes",
            "A built-in item is shared by every organization and cannot have its own rule.",
        )
    ]
    assert not RolePythonToolEntityPermission.objects.exists()


@pytest.mark.django_db
def test_two_changes_for_one_item_are_rejected(editor, support, refund_bot, any_actor):
    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=support,
            changes=access(
                entity_rules=[rule(FLOW, refund_bot, READ), rule(FLOW, refund_bot, None)]
            ),
            actor=any_actor,
        )

    assert field_errors(raised) == [
        ("entity_permission_changes", "Listed more than once; list each item at most once.")
    ]
    assert rule_masks(FLOW, support) == {}


@pytest.mark.django_db
@pytest.mark.parametrize("resource_type", ["files", "roles"], ids=["files", "type-without-items"])
def test_new_items_checkbox_is_refused_where_the_type_has_none(
    editor, support, any_actor, resource_type
):
    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=support,
            changes=access(auto_grant_new_entities={resource_type: False}),
            actor=any_actor,
        )

    assert field_errors(raised) == [
        ("auto_grant_new_entities", "This resource type has no such setting.")
    ]
    assert not RolePermission.objects.filter(role=support).exists()


@pytest.mark.django_db
def test_built_in_role_takes_no_checkbox_and_no_own_rules(
    editor, role_member, refund_bot, any_actor
):
    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=role_member,
            changes=access(
                auto_grant_new_entities={"flows": False},
                entity_rules=[rule(FLOW, refund_bot, READ)],
            ),
            actor=any_actor,
        )

    reason = "A built-in role cannot have this."
    assert field_errors(raised) == [
        ("auto_grant_new_entities", reason),
        ("entity_permission_changes", reason),
    ]
    assert default_row(role_member, "flows").auto_grant_new_entities is True
    assert rule_masks(FLOW, role_member) == {}


# ---- own rules ----


@pytest.mark.django_db
def test_set_rule_then_reset_restores_default(editor, support, refund_bot, any_actor):
    editor.apply(role=support, changes=access({"flows": READ}), actor=any_actor)

    editor.apply(
        role=support,
        changes=access(entity_rules=[rule(FLOW, refund_bot, READ | UPDATE)]),
        actor=any_actor,
    )
    assert mask_on(support, FLOW, refund_bot) == READ | UPDATE

    editor.apply(
        role=support, changes=access(entity_rules=[rule(FLOW, refund_bot, None)]), actor=any_actor
    )
    assert rule_masks(FLOW, support) == {}
    assert mask_on(support, FLOW, refund_bot) == READ


@pytest.mark.django_db
def test_rule_equal_to_default_is_still_stored(editor, support, refund_bot, any_actor):
    editor.apply(
        role=support,
        changes=access({"flows": READ}, entity_rules=[rule(FLOW, refund_bot, READ)]),
        actor=any_actor,
    )

    assert rule_masks(FLOW, support) == {refund_bot.pk: READ}


@pytest.mark.django_db
def test_rule_with_no_actions_hides_the_item(editor, support, refund_bot, any_actor):
    editor.apply(
        role=support,
        changes=access({"flows": READ}, entity_rules=[rule(FLOW, refund_bot, 0)]),
        actor=any_actor,
    )

    assert rule_masks(FLOW, support) == {refund_bot.pk: 0}
    assert mask_on(support, FLOW, refund_bot) == 0


@pytest.mark.django_db
def test_changing_a_rule_keeps_the_rules_of_other_items_and_roles(
    editor, support, acme, refund_bot, any_actor
):
    other_flow = Graph.objects.create(name="Billing bot", org=acme)
    finance = Role.objects.create(name="Finance", org=acme, is_built_in=False)
    RoleFlowEntityPermission.objects.create(role=finance, graph=refund_bot, permissions=READ)
    editor.apply(
        role=support,
        changes=access(
            entity_rules=[rule(FLOW, refund_bot, READ), rule(FLOW, other_flow, READ | DELETE)]
        ),
        actor=any_actor,
    )

    editor.apply(
        role=support,
        changes=access(entity_rules=[rule(FLOW, refund_bot, READ | EXPORT)]),
        actor=any_actor,
    )

    assert rule_masks(FLOW, support) == {refund_bot.pk: READ | EXPORT, other_flow.pk: READ | DELETE}
    assert rule_masks(FLOW, finance) == {refund_bot.pk: READ}


# ---- the computed mask ----


@pytest.mark.django_db
def test_allowed_permissions_is_default_union_rules(editor, support, acme, refund_bot, any_actor):
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)

    editor.apply(
        role=support,
        changes=access(
            {"flows": READ, "agents": READ | UPDATE},
            entity_rules=[
                rule(FLOW, refund_bot, READ | UPDATE),
                rule(FLOW, billing_bot, READ | EXPORT),
            ],
        ),
        actor=any_actor,
    )

    assert default_row(support, "flows").permissions == 2
    assert default_row(support, "flows").allowed_permissions == 22
    assert default_row(support, "agents").allowed_permissions == 6


@pytest.mark.django_db
def test_allowed_shrinks_after_a_reset(editor, support, refund_bot, any_actor):
    editor.apply(
        role=support,
        changes=access({"flows": READ}, entity_rules=[rule(FLOW, refund_bot, READ | DELETE)]),
        actor=any_actor,
    )
    assert default_row(support, "flows").allowed_permissions == 10

    editor.apply(
        role=support, changes=access(entity_rules=[rule(FLOW, refund_bot, None)]), actor=any_actor
    )

    assert default_row(support, "flows").allowed_permissions == 2


@pytest.mark.django_db
def test_allowed_counts_the_rules_of_both_kinds_of_one_type(editor, support, acme, any_actor):
    python_tool = make_python_tool("refund lookup", org=acme)
    mcp_tool = McpTool.objects.create(
        name="refund search", org=acme, transport="https://example.com/mcp", tool_name="search"
    )

    editor.apply(
        role=support,
        changes=access(
            {"tools": READ},
            entity_rules=[
                rule(PYTHON_TOOL, python_tool, READ | EXPORT),
                rule(MCP_TOOL, mcp_tool, READ | DELETE),
            ],
        ),
        actor=any_actor,
    )

    assert default_row(support, "tools").allowed_permissions == 26


@pytest.mark.django_db
def test_rule_on_a_type_without_default_actions_opens_the_type_gate(
    editor, support, refund_bot, any_actor
):
    editor.apply(
        role=support, changes=access(entity_rules=[rule(FLOW, refund_bot, READ)]), actor=any_actor
    )

    row = default_row(support, "flows")
    assert (row.permissions, row.allowed_permissions) == (0, 2)
    effective = EffectivePermissions.from_role(support)
    assert effective.can("flows", Permission.READ) is True
    assert effective.can_by_default("flows", Permission.READ) is False


@pytest.mark.django_db
def test_allowed_counts_the_rule_of_a_binned_item_so_a_restore_needs_no_save(
    editor, support, refund_bot, any_actor
):
    """The gate may stay a little wide while the item is binned; a restore must not find it shut."""
    editor.apply(
        role=support,
        changes=access(entity_rules=[rule(FLOW, refund_bot, READ | DELETE)]),
        actor=any_actor,
    )
    move_to_recycle_bin(refund_bot, None)

    editor.recompute_allowed(support)

    assert default_row(support, "flows").allowed_permissions == 10
    assert mask_on(support, FLOW, refund_bot) == 0

    RestoreService.restore(Graph.all_objects.get(pk=refund_bot.pk))

    assert EffectivePermissions.from_role(support).can("flows", Permission.DELETE) is True
    assert mask_on(support, FLOW, refund_bot) == 10


@pytest.mark.django_db
def test_recompute_allowed_of_a_built_in_role_is_its_default_actions(editor, role_member):
    rows = RolePermission.objects.filter(role=role_member)
    rows.update(allowed_permissions=0)

    editor.recompute_allowed(role_member)

    assert all(row.allowed_permissions == row.permissions for row in rows.all())
    assert rows.exclude(permissions=0).exists()


# ---- Default Actions and the checkbox ----


@pytest.mark.django_db
def test_type_left_out_of_the_default_actions_keeps_its_row_with_no_actions(
    editor, support, any_actor
):
    editor.apply(
        role=support,
        changes=access({"flows": READ, "agents": READ}, auto_grant_new_entities={"flows": False}),
        actor=any_actor,
    )
    flows_row_id = default_row(support, "flows").pk

    editor.apply(role=support, changes=access({"agents": READ | UPDATE}), actor=any_actor)

    flows_row = default_row(support, "flows")
    assert flows_row.pk == flows_row_id
    assert (flows_row.permissions, flows_row.allowed_permissions) == (0, 0)
    assert flows_row.auto_grant_new_entities is False
    assert default_row(support, "agents").permissions == READ | UPDATE


@pytest.mark.django_db
def test_checkbox_is_stored_for_a_type_without_default_actions(editor, support, any_actor):
    editor.apply(
        role=support, changes=access(auto_grant_new_entities={"flows": False}), actor=any_actor
    )

    row = default_row(support, "flows")
    assert (row.permissions, row.auto_grant_new_entities) == (0, False)


@pytest.mark.django_db
def test_changes_that_say_nothing_about_default_actions_leave_them(
    editor, support, refund_bot, any_actor
):
    editor.apply(role=support, changes=access({"flows": READ | UPDATE}), actor=any_actor)

    editor.apply(
        role=support, changes=access(entity_rules=[rule(FLOW, refund_bot, READ)]), actor=any_actor
    )

    assert default_row(support, "flows").permissions == READ | UPDATE


# ---- through the role service ----


@pytest.fixture
def roles():
    return RoleManagementService()


def granted(resource_type, mask):
    return {"resource_type": resource_type, "bitmask": mask}


@pytest.mark.django_db
def test_created_role_gets_its_computed_mask(roles, admin_acme, acme):
    role = roles.create_role(
        actor=admin_acme,
        org_id=acme.id,
        name="Support",
        description=None,
        permissions=[granted("flows", READ | UPDATE)],
    )

    row = default_row(role, "flows")
    assert (row.permissions, row.allowed_permissions) == (6, 6)
    assert row.auto_grant_new_entities is True


@pytest.mark.django_db
def test_default_change_updates_rows_in_place(roles, admin_acme, acme):
    role = roles.create_role(
        actor=admin_acme,
        org_id=acme.id,
        name="Support",
        description=None,
        permissions=[granted("flows", READ)],
    )
    row_id = default_row(role, "flows").pk

    roles.update_role(
        actor=admin_acme,
        role_id=role.id,
        changes={"permissions": [granted("flows", READ | UPDATE)]},
    )

    row = default_row(role, "flows")
    assert row.pk == row_id
    assert (row.permissions, row.allowed_permissions) == (6, 6)


@pytest.mark.django_db
def test_checkbox_survives_a_default_actions_save(roles, admin_acme, acme):
    role = roles.create_role(
        actor=admin_acme,
        org_id=acme.id,
        name="Support",
        description=None,
        permissions=[granted("flows", READ)],
        auto_grant_new_entities={"flows": False},
    )

    roles.update_role(
        actor=admin_acme,
        role_id=role.id,
        changes={"permissions": [granted("flows", READ | UPDATE)]},
    )

    assert default_row(role, "flows").auto_grant_new_entities is False


@pytest.mark.django_db
def test_update_role_writes_own_rules_and_keeps_them_on_a_default_actions_save(
    roles, admin_acme, acme, refund_bot
):
    role = roles.create_role(
        actor=admin_acme,
        org_id=acme.id,
        name="Support",
        description=None,
        permissions=[granted("flows", READ)],
    )
    roles.update_role(
        actor=admin_acme,
        role_id=role.id,
        changes={
            "entity_permission_changes": [
                {"entity_kind": "flow", "entity_id": refund_bot.pk, "bitmask": READ | DELETE}
            ]
        },
    )

    roles.update_role(
        actor=admin_acme, role_id=role.id, changes={"permissions": [granted("flows", READ | UPDATE)]}
    )

    assert rule_masks(FLOW, role) == {refund_bot.pk: READ | DELETE}
    assert default_row(role, "flows").allowed_permissions == READ | UPDATE | DELETE


@pytest.mark.django_db
def test_refused_access_changes_leave_the_role_as_it_was(roles, admin_acme, acme):
    role = roles.create_role(
        actor=admin_acme,
        org_id=acme.id,
        name="Support",
        description=None,
        permissions=[granted("flows", READ)],
    )

    with pytest.raises(FormValidationError):
        roles.update_role(
            actor=admin_acme,
            role_id=role.id,
            changes={"name": "Renamed", "permissions": [granted("flows", UPDATE)]},
        )

    role.refresh_from_db()
    assert role.name == "Support"
    assert default_row(role, "flows").permissions == READ


@pytest.mark.django_db
def test_update_role_query_count_is_bounded(roles, admin_acme, acme):
    """Saving 200 rule changes, half of them resets, costs no more queries than saving 4."""
    role = roles.create_role(
        actor=admin_acme,
        org_id=acme.id,
        name="Support",
        description=None,
        permissions=[granted("flows", READ)],
    )
    flows = Graph.objects.bulk_create([Graph(name=f"flow {number}", org=acme) for number in range(204)])
    set_few, reset_few, set_many, reset_many = flows[:2], flows[2:4], flows[4:104], flows[104:]
    RoleFlowEntityPermission.objects.bulk_create(
        [
            RoleFlowEntityPermission(role=role, graph=flow, permissions=READ)
            for flow in [*reset_few, *reset_many]
        ]
    )

    def queries_to_save(to_set, to_reset):
        rule_on = lambda flow, mask: {"entity_kind": "flow", "entity_id": flow.pk, "bitmask": mask}
        changes = {
            "entity_permission_changes": [
                *(rule_on(flow, READ | UPDATE) for flow in to_set),
                *(rule_on(flow, None) for flow in to_reset),
            ]
        }
        with CaptureQueriesContext(connection) as captured:
            roles.update_role(actor=admin_acme, role_id=role.id, changes=changes)
        return [query["sql"] for query in captured]

    for_four = queries_to_save(set_few, reset_few)
    for_two_hundred = queries_to_save(set_many, reset_many)

    assert rule_masks(FLOW, role) == {flow.pk: READ | UPDATE for flow in [*set_few, *set_many]}
    # The first save also stores the computed mask, which the second leaves as it is.
    assert len(for_two_hundred) <= len(for_four)
    # The resets go in one statement that names the items itself: the rules are not read first.
    deletes = [sql for sql in for_two_hundred if sql.startswith(f'DELETE FROM "{FLOW_RULES_TABLE}"')]
    assert len(deletes) == 1
    assert '"graph_id" IN' in deletes[0]


# ---- what the editor reports ----


@pytest.mark.django_db
def test_summary_says_what_changed(editor, support, acme, refund_bot, any_actor):
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)
    old_bot = Graph.objects.create(name="Old bot", org=acme)
    editor.apply(
        role=support,
        changes=access(
            {"flows": READ | EXPORT, "agents": READ},
            entity_rules=[rule(FLOW, billing_bot, READ | EXPORT), rule(FLOW, old_bot, READ)],
        ),
        actor=any_actor,
    )

    summary = editor.apply(
        role=support,
        changes=access(
            {"flows": READ | UPDATE, "agents": READ},
            auto_grant_new_entities={"flows": False},
            entity_rules=[
                rule(FLOW, refund_bot, 0),
                rule(FLOW, billing_bot, READ | DELETE),
                rule(FLOW, old_bot, None),
            ],
        ),
        actor=any_actor,
    )

    assert summary.changed is True
    assert summary.lines == [
        "Flows: Default Actions changed: added Edit; removed Export.",
        'Flows: "Apply Default Actions to new items" turned off.',
        'Flow "Refund bot": own rule added: no actions.',
        'Flow "Billing bot": own rule changed: added Delete; removed Export.',
        'Flow "Old bot": own rule removed.',
    ]


@pytest.mark.django_db
def test_saving_what_is_already_stored_changes_nothing(editor, support, refund_bot, any_actor):
    changes = access(
        {"flows": READ},
        auto_grant_new_entities={"flows": True},
        entity_rules=[rule(FLOW, refund_bot, READ | UPDATE)],
    )
    editor.apply(role=support, changes=changes, actor=any_actor)

    summary = editor.apply(role=support, changes=changes, actor=any_actor)

    assert (summary.changed, summary.lines) == (False, [])


@pytest.mark.django_db
def test_dry_run_changes_nothing_and_returns_lines(editor, support, acme, refund_bot, any_actor):
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)
    Graph.objects.create(name="Old bot", org=acme)
    editor.apply(
        role=support,
        changes=access(
            {"flows": READ | EXPORT}, entity_rules=[rule(FLOW, billing_bot, READ | EXPORT)]
        ),
        actor=any_actor,
    )

    summary = editor.apply(
        role=support,
        changes=access({"flows": READ}, entity_rules=[rule(FLOW, billing_bot, READ | DELETE)]),
        actor=any_actor,
        dry_run=True,
    )

    assert summary.changed is True
    assert summary.lines == [
        "Flows: Default Actions changed: removed Export.",
        'Flow "Billing bot": own rule changed: added Delete; removed Export.',
        "Delete will be added to 1 flow.",
        "Export will be removed from 3 flows.",
    ]
    row = default_row(support, "flows")
    assert (row.permissions, row.allowed_permissions) == (READ | EXPORT, READ | EXPORT)
    assert rule_masks(FLOW, support) == {billing_bot.pk: READ | EXPORT}


@pytest.fixture
def saver_who_cannot_see(acme):
    """The permissions of a saver whose role views every flow except the ones they are handed."""
    saver_role = Role.objects.create(name="Saver", org=acme, is_built_in=False)
    RolePermission.objects.create(role=saver_role, resource_type="flows", permissions=READ | EXPORT)

    def _make(*hidden_flows):
        RoleFlowEntityPermission.objects.bulk_create(
            [RoleFlowEntityPermission(role=saver_role, graph=flow, permissions=0) for flow in hidden_flows]
        )
        return EffectivePermissions.from_role(Role.objects.prefetch_related("permissions_set").get(pk=saver_role.pk))

    return _make


@pytest.mark.django_db
def test_dry_run_counts_items_the_saver_cannot_see_apart(
    editor, support, acme, refund_bot, any_actor, saver_who_cannot_see
):
    hidden_bot = Graph.objects.create(name="Hidden bot", org=acme)
    Graph.objects.create(name="Billing bot", org=acme)
    editor.apply(role=support, changes=access({"flows": READ | EXPORT}), actor=any_actor)

    summary = editor.apply(
        role=support,
        changes=access({"flows": READ}),
        actor=saver_who_cannot_see(hidden_bot),
        dry_run=True,
    )

    assert summary.lines == [
        "Flows: Default Actions changed: removed Export.",
        "Export will be removed from 2 flows and 1 item you can't see.",
    ]
    assert "Hidden bot" not in " ".join(summary.lines)


@pytest.mark.django_db
def test_dry_run_reaching_only_hidden_items_counts_them_alone(
    editor, support, acme, refund_bot, any_actor, saver_who_cannot_see
):
    other_hidden_bot = Graph.objects.create(name="Other hidden bot", org=acme)
    editor.apply(role=support, changes=access({"flows": READ | EXPORT}), actor=any_actor)

    summary = editor.apply(
        role=support,
        changes=access({"flows": READ}),
        actor=saver_who_cannot_see(refund_bot, other_hidden_bot),
        dry_run=True,
    )

    assert summary.lines[-1] == "Export will be removed from 2 items you can't see."
