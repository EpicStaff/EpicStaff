"""Writing a role's access: its Default Actions, the new-items checkbox and its own rules on items."""

import re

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
from tables.models import Graph, McpTool, Secret, StorageFile
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.restore_service import RestoreService
from tests.entity_permission_fixtures import *  # noqa: F401,F403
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


def access(default_actions=None, auto_grant_new_entities=None, entity_rules=(), **everywhere):
    """`everywhere` takes `remove_actions_everywhere` and `give_actions_everywhere`, by kind,
    and `keep_existing_item_actions`."""
    return RoleAccessChanges(
        default_actions=default_actions,
        auto_grant_new_entities=auto_grant_new_entities or {},
        entity_rules=list(entity_rules),
        **everywhere,
    )


def rule(kind, item_or_id, mask, include_inside=False):
    entity_id = item_or_id if isinstance(item_or_id, int) else item_or_id.pk
    return EntityRuleChange(kind=kind, entity_id=entity_id, mask=mask, include_inside=include_inside)


def restore(item):
    """Bring the item back from the recycle bin."""
    RestoreService.restore(type(item).all_objects.get(pk=item.pk))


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


@pytest.mark.django_db
@pytest.mark.parametrize("payroll_rule", [None, 0], ids=["every-flow-holds-view", "a-flow-holds-nothing"])
def test_giving_an_action_everywhere_without_view_is_rejected_whatever_the_flows_hold(
    editor, acme, any_actor, payroll_rule
):
    """The set given is refused on its own: no item is read to decide it."""
    refund, payroll = (Graph.objects.create(name=name, org=acme) for name in ("Refund bot", "Payroll bot"))
    night_shift = make_role(acme, "Night shift", flows=READ)
    if payroll_rule is not None:
        give_rule(night_shift, payroll, payroll_rule)

    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=night_shift, changes=access(give_actions_everywhere={FLOW: UPDATE}), actor=any_actor
        )

    assert [field for field, _reason in field_errors(raised)] == ["give_actions_everywhere"]
    assert mask_on(night_shift, FLOW, refund) == READ
    assert mask_on(night_shift, FLOW, payroll) == (READ if payroll_rule is None else 0)


@pytest.mark.django_db
def test_giving_create_alone_everywhere_on_files_is_accepted_and_reaches_folders_only(
    editor, acme, any_actor
):
    """Create without View on a folder is a drop box; a file never holds Create."""
    archive = make_role(acme, "Archive", files=READ)
    inbox, report = store(acme, "inbox/", "report.csv")

    editor.apply(role=archive, changes=access(give_actions_everywhere={FILE: CREATE}), actor=any_actor)

    assert [mask_on(archive, FILE, item) for item in (inbox, report)] == [READ | CREATE, READ]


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
def test_built_in_role_takes_no_checkbox_no_own_rules_and_nothing_everywhere(
    editor, role_member, refund_bot, any_actor
):
    """A built-in role has no item rules, so it cannot give or take an action on every item."""
    with pytest.raises(FormValidationError) as raised:
        editor.apply(
            role=role_member,
            changes=access(
                auto_grant_new_entities={"flows": False},
                entity_rules=[rule(FLOW, refund_bot, READ)],
                give_actions_everywhere={FLOW: READ | DELETE},
                remove_actions_everywhere={FLOW: UPDATE},
            ),
            actor=any_actor,
        )

    reason = "A built-in role cannot have this."
    assert field_errors(raised) == [
        ("auto_grant_new_entities", reason),
        ("entity_permission_changes", reason),
        ("give_actions_everywhere", reason),
        ("remove_actions_everywhere", reason),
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
def test_rule_equal_to_the_default_actions_is_not_stored(editor, support, refund_bot, any_actor):
    editor.apply(
        role=support,
        changes=access({"flows": READ}, entity_rules=[rule(FLOW, refund_bot, READ)]),
        actor=any_actor,
    )

    assert rule_masks(FLOW, support) == {}
    assert mask_on(support, FLOW, refund_bot) == READ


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


# ---- existing items keep their actions; a rule is stored only where an item differs ----


@pytest.fixture
def night_shift_flows(acme):
    """The role "Night shift" views flows by default; of its three flows only "Payroll bot"
    has an own rule, View and Export."""
    night_shift = make_role(acme, "Night shift", flows=READ)
    refund, billing, payroll = (
        Graph.objects.create(name=name, org=acme) for name in ("Refund bot", "Billing bot", "Payroll bot")
    )
    give_rule(night_shift, payroll, READ | EXPORT)
    return night_shift, refund, billing, payroll


def actions_on_flows(role, *flows):
    return [mask_on(role, FLOW, flow) for flow in flows]


@pytest.mark.django_db
def test_removing_view_from_the_default_actions_keeps_it_on_existing_flows(
    editor, night_shift_flows, any_actor
):
    night_shift, refund, billing, payroll = night_shift_flows

    editor.apply(
        role=night_shift,
        changes=access({"flows": 0}, keep_existing_item_actions=True),
        actor=any_actor,
    )

    assert default_row(night_shift, "flows").permissions == 0
    assert actions_on_flows(night_shift, refund, billing, payroll) == [READ, READ, READ | EXPORT]

    editor.apply(role=night_shift, changes=access({"flows": READ}), actor=any_actor)

    # The rules that kept View equal the Default Actions again: they are gone.
    assert rule_masks(FLOW, night_shift) == {payroll.pk: READ | EXPORT}
    assert actions_on_flows(night_shift, refund, billing, payroll) == [READ, READ, READ | EXPORT]


@pytest.mark.django_db
def test_removing_a_default_action_without_saying_what_existing_items_keep_is_refused(
    editor, night_shift_flows, any_actor
):
    """Neither `keep_existing_item_actions` nor View removed everywhere: the save cannot
    tell whether the flows keep View, so nothing is written."""
    night_shift, *_flows, payroll = night_shift_flows

    with pytest.raises(FormValidationError) as raised:
        editor.apply(role=night_shift, changes=access({"flows": 0}), actor=any_actor)

    assert [(error["field"], error["value"]) for error in raised.value.errors] == [
        ("permissions", {"resource_type": "flows", "actions": ["read"]})
    ]
    assert default_row(night_shift, "flows").permissions == READ
    assert rule_masks(FLOW, night_shift) == {payroll.pk: READ | EXPORT}


@pytest.mark.django_db
def test_removing_view_everywhere_takes_it_from_every_flow(editor, night_shift_flows, any_actor):
    night_shift, refund, billing, payroll = night_shift_flows

    summary = editor.apply(
        role=night_shift, changes=access(remove_actions_everywhere={FLOW: READ}), actor=any_actor
    )

    assert actions_on_flows(night_shift, refund, billing, payroll) == [0, 0, 0]
    # The saver views every flow: they are counted, and nothing is told of hidden ones.
    assert summary.lines == ["Removed View, Export from 3 flows."]


@pytest.mark.django_db
def test_giving_edit_everywhere_leaves_no_rule_equal_to_the_default_actions(
    editor, night_shift_flows, any_actor
):
    night_shift, refund, billing, payroll = night_shift_flows

    editor.apply(
        role=night_shift,
        changes=access({"flows": READ | UPDATE}, give_actions_everywhere={FLOW: READ | UPDATE}),
        actor=any_actor,
    )

    assert actions_on_flows(night_shift, refund, billing, payroll) == [
        READ | UPDATE,
        READ | UPDATE,
        READ | UPDATE | EXPORT,
    ]
    assert rule_masks(FLOW, night_shift) == {payroll.pk: READ | UPDATE | EXPORT}


@pytest.mark.django_db
def test_flow_hidden_at_creation_stays_hidden_when_view_is_added_to_the_default_actions(
    editor, acme, member_only, any_actor
):
    """"Night shift" holds no Default Actions and keeps new flows to those its own members
    create; a member of another role creates "Payroll bot"."""
    night_shift = make_role(acme, "Night shift", auto_grant_off=("flows",), flows=0)
    payroll = Graph.objects.create(name="Payroll bot", org=acme, created_by=member_only)
    assert rule_masks(FLOW, night_shift) == {payroll.pk: 0}

    editor.apply(role=night_shift, changes=access({"flows": READ}), actor=any_actor)

    assert mask_on(night_shift, FLOW, payroll) == 0


@pytest.mark.django_db
def test_folder_rule_left_equal_to_the_default_actions_is_deleted_and_items_inside_keep_theirs(
    editor, acme, any_actor
):
    archive = make_role(acme, "Archive", files=READ)
    hr, plan, pay, contracts = store(acme, "hr/", "hr/plan.csv", "hr/pay.csv", "hr/contracts.csv")
    give_rule(archive, hr, READ | UPDATE)
    # The same actions as its folder: it stops differing together with the folder.
    give_rule(archive, plan, READ | UPDATE)
    give_rule(archive, contracts, 0)

    editor.apply(role=archive, changes=access({"files": READ | UPDATE}), actor=any_actor)

    assert rule_masks(FILE, archive) == {contracts.pk: 0}
    assert [mask_on(archive, FILE, item) for item in (hr, plan, pay, contracts)] == [
        READ | UPDATE,
        READ | UPDATE,
        READ | UPDATE,
        0,
    ]


@pytest.mark.django_db
def test_top_level_file_without_a_rule_keeps_the_old_default_actions(editor, acme, any_actor):
    archive = make_role(acme, "Archive", files=READ | UPDATE)
    top, docs, inside = store(acme, "top.csv", "docs/", "docs/inside.csv")

    editor.apply(
        role=archive,
        changes=access({"files": READ}, keep_existing_item_actions=True),
        actor=any_actor,
    )

    assert [mask_on(archive, FILE, item) for item in (top, docs, inside)] == [READ | UPDATE] * 3
    # Only the top-level items need a rule; the file inside follows its folder.
    assert set(rule_masks(FILE, archive)) == {top.pk, docs.pk}


@pytest.mark.django_db
def test_file_under_a_folder_row_without_a_final_slash_keeps_its_actions(editor, acme, any_actor):
    """A folder row stored as "legacy", not "legacy/". The access check lets only a folder
    whose path ends with "/" pass its rule inside, so "legacy/a.csv" has the Default
    Actions, not the folder's Edit. The save must use that same definition; today it takes
    "legacy" as the file's folder, writes no rule, and the file follows the new Default
    Actions."""
    legacy = StorageFile.objects.create(org=acme, path="legacy", name="legacy", item_type="folder")
    inside = StorageFile.objects.create(org=acme, path="legacy/a.csv", name="a.csv")
    archive = make_role(acme, "Archive", files=READ)
    give_rule(archive, legacy, READ | UPDATE)
    assert mask_on(archive, FILE, inside) == READ

    editor.apply(role=archive, changes=access({"files": READ | EXPORT}), actor=any_actor)

    assert mask_on(archive, FILE, inside) == READ


@pytest.mark.django_db
def test_everything_inside_a_folder_reset_with_inside_follows_it_over_giving_everywhere(
    editor, acme, any_actor
):
    """"hr/" is reset with what is inside it while Edit is given to every file and the
    Default Actions stay View: inside the folder, an item with a rule and one without
    both end with the folder's View; a file outside gets Edit."""
    archive = make_role(acme, "Archive", files=READ)
    hr, plan, pay, top = store(acme, "hr/", "hr/plan.csv", "hr/pay.csv", "top.csv")
    give_rule(archive, hr, READ | EXPORT)
    give_rule(archive, plan, READ | DELETE)

    editor.apply(
        role=archive,
        changes=access(
            entity_rules=[rule(FILE, hr, None, include_inside=True)],
            give_actions_everywhere={FILE: READ | UPDATE},
        ),
        actor=any_actor,
    )

    assert [mask_on(archive, FILE, item) for item in (hr, plan, pay)] == [READ, READ, READ]
    assert mask_on(archive, FILE, top) == READ | UPDATE


@pytest.mark.django_db
def test_shared_built_in_python_tool_follows_a_default_actions_change_and_gets_no_rule(
    editor, acme, any_actor
):
    """A built-in tool belongs to no organization and cannot hold a rule, so it cannot keep its actions."""
    built_in = make_python_tool("editor test built-in", built_in=True, org=None)
    night_shift = make_role(acme, "Night shift", tools=READ)

    editor.apply(role=night_shift, changes=access({"tools": READ | UPDATE}), actor=any_actor)

    assert mask_on(night_shift, PYTHON_TOOL, built_in) == READ | UPDATE
    assert not RolePythonToolEntityPermission.objects.exists()


# ---- items in the recycle bin keep their actions too (flat kinds) ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("entity_kind", "resource_type", "default_actions_after"),
    [("flow", "flows", READ), ("secret", "secrets", READ | USE)],
)
def test_default_actions_change_leaves_a_binned_item_as_it_was_once_restored(
    editor, acme, any_actor, entity_kind, resource_type, default_actions_after
):
    """"Night shift" holds nothing on the item, which has no rule and is in the recycle bin
    while the Default Actions gain View (and Use): restored, the role still cannot see it."""
    kind = kind_for(entity_kind)
    item = ITEM_FACTORIES[entity_kind](acme, "Payroll")
    night_shift = make_role(acme, "Night shift", **{resource_type: 0})
    move_to_recycle_bin(item, None)

    editor.apply(
        role=night_shift, changes=access({resource_type: default_actions_after}), actor=any_actor
    )
    restore(item)

    assert mask_on(night_shift, kind, item) == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("rule_before", "everywhere", "actions_after"),
    [
        (READ | UPDATE, {"remove_actions_everywhere": {FLOW: UPDATE}}, READ),
        (None, {"give_actions_everywhere": {FLOW: READ | UPDATE}}, READ | UPDATE),
    ],
    ids=["removing", "giving"],
)
def test_actions_everywhere_reach_a_flow_in_the_recycle_bin(
    editor, acme, refund_bot, any_actor, rule_before, everywhere, actions_after
):
    night_shift = make_role(acme, "Night shift", flows=READ)
    if rule_before is not None:
        give_rule(night_shift, refund_bot, rule_before)
    move_to_recycle_bin(refund_bot, None)

    editor.apply(role=night_shift, changes=access(**everywhere), actor=any_actor)
    restore(refund_bot)

    assert mask_on(night_shift, FLOW, refund_bot) == actions_after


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

    editor.apply(
        role=support,
        changes=access({"agents": READ | UPDATE}, keep_existing_item_actions=True),
        actor=any_actor,
    )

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
def test_summary_says_what_changed(editor, support, acme, any_actor):
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)
    old_bot = Graph.objects.create(name="Old bot", org=acme)
    editor.apply(
        role=support,
        changes=access(
            {"flows": READ | EXPORT, "agents": READ},
            entity_rules=[rule(FLOW, billing_bot, READ | UPDATE), rule(FLOW, old_bot, READ)],
        ),
        actor=any_actor,
    )
    # Stored after the first save, so that save has no say in its actions.
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)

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
            keep_existing_item_actions=True,
        ),
        actor=any_actor,
    )

    assert summary.changed is True
    assert summary.lines == [
        "Default Actions for flows: + Edit, − Export",
        "Apply Default Actions to new flows: off",
        'Flow "Refund bot": set to no actions',
        'Flow "Billing bot": + Delete, − Edit',
        'Flow "Old bot": reset to default',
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


def impact_lines(summary):
    """The lines counting the items that gain or lose an action."""
    return [line for line in summary.lines if " will be " in line]


@pytest.mark.django_db
def test_dry_run_changes_nothing_and_returns_lines(editor, acme, any_actor):
    night_shift = make_role(acme, "Night shift", flows=READ | EXPORT)
    Graph.objects.create(name="Refund bot", org=acme)
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)
    Graph.objects.create(name="Old bot", org=acme)
    give_rule(night_shift, billing_bot, READ | UPDATE | EXPORT)

    summary = editor.apply(
        role=night_shift,
        changes=access(
            {"flows": READ},
            entity_rules=[rule(FLOW, billing_bot, READ | DELETE)],
            keep_existing_item_actions=True,
        ),
        actor=any_actor,
        dry_run=True,
    )

    assert summary.changed is True
    assert summary.lines[:2] == [
        "Default Actions for flows: − Export",
        'Flow "Billing bot": + Delete, − Edit, − Export',
    ]
    # Only the flow the save names changes: the other two keep Export.
    assert impact_lines(summary) == [
        "Edit will be removed from 1 flow.",
        "Delete will be added to 1 flow.",
        "Export will be removed from 1 flow.",
    ]
    row = default_row(night_shift, "flows")
    assert (row.permissions, row.allowed_permissions) == (READ | EXPORT, READ | UPDATE | EXPORT)
    assert rule_masks(FLOW, night_shift) == {billing_bot.pk: READ | UPDATE | EXPORT}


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
def test_default_only_change_keeps_the_actions_of_flows_the_saver_cannot_see_and_names_none(
    editor, acme, saver_who_cannot_see
):
    night_shift = make_role(acme, "Night shift", flows=READ | EXPORT)
    hidden_bot = Graph.objects.create(name="Hidden bot", org=acme)
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)
    saver = saver_who_cannot_see(hidden_bot)
    removing_export = access({"flows": READ}, keep_existing_item_actions=True)

    dry_run = editor.apply(role=night_shift, changes=removing_export, actor=saver, dry_run=True)
    saved = editor.apply(role=night_shift, changes=removing_export, actor=saver)

    # One line for every kept flow, naming none of them.
    for summary in (dry_run, saved):
        assert summary.lines == [
            "Default Actions for flows: − Export",
            "Existing flows keep their actions.",
        ]
    assert actions_on_flows(night_shift, hidden_bot, billing_bot) == [READ | EXPORT, READ | EXPORT]


@pytest.mark.django_db
def test_naming_a_folder_does_not_say_existing_items_keep_their_actions(editor, acme, any_actor):
    """"hr/" gets View and Edit, which its file already holds by a rule: the rule now equals
    the folder and goes. The Default Actions did not change, so no item keeps actions from them."""
    archive = make_role(acme, "Archive", files=READ)
    hr, plan = store(acme, "hr/", "hr/plan.csv")
    give_rule(archive, plan, READ | UPDATE)

    summary = editor.apply(
        role=archive, changes=access(entity_rules=[rule(FILE, hr, READ | UPDATE)]), actor=any_actor
    )

    assert rule_masks(FILE, archive) == {hr.pk: READ | UPDATE}
    assert mask_on(archive, FILE, plan) == READ | UPDATE
    assert summary.lines == ['File "hr": set to View, Edit']


@pytest.mark.django_db
def test_giving_an_action_everywhere_counts_every_flow_that_gains_it_in_one_line(
    editor, acme, any_actor
):
    """The top row of the role editor ticks Edit: the Default Actions and every flow get it.
    Six of the seven flows follow the Default Actions; "Flow 7" has an own rule."""
    night_shift = make_role(acme, "Night shift", flows=READ)
    flows = [Graph.objects.create(name=f"Flow {number}", org=acme) for number in range(1, 8)]
    give_rule(night_shift, flows[-1], READ | EXPORT)
    top_row_tick = access({"flows": READ | UPDATE}, give_actions_everywhere={FLOW: READ | UPDATE})

    dry_run = editor.apply(role=night_shift, changes=top_row_tick, actor=any_actor, dry_run=True)
    saved = editor.apply(role=night_shift, changes=top_row_tick, actor=any_actor)

    assert dry_run.lines == [
        "Default Actions for flows: + Edit",
        "Added Edit to 7 flows.",
        "Edit will be added to 7 flows.",
    ]
    assert saved.lines == ["Default Actions for flows: + Edit", "Added Edit to 7 flows."]


@pytest.mark.django_db
def test_removing_an_action_everywhere_counts_only_the_flows_the_saver_can_view(
    editor, acme, saver_who_cannot_see
):
    """The top row of the role editor unticks Edit; the saver cannot see two of the seven flows.
    No line tells how many: the hidden flows are "some"."""
    night_shift = make_role(acme, "Night shift", flows=READ | UPDATE)
    flows = [Graph.objects.create(name=f"Flow {number}", org=acme) for number in range(1, 8)]
    saver = saver_who_cannot_see(*flows[5:])
    top_row_untick = access({"flows": READ}, remove_actions_everywhere={FLOW: UPDATE})

    dry_run = editor.apply(role=night_shift, changes=top_row_untick, actor=saver, dry_run=True)
    saved = editor.apply(role=night_shift, changes=top_row_untick, actor=saver)

    assert dry_run.lines == [
        "Default Actions for flows: − Edit",
        "Removed Edit from 5 flows and from some you can't see.",
        "Edit will be removed from 5 flows and from some items you can't see.",
    ]
    # The audit record, which other admins read, carries the same texts.
    assert saved.lines == [
        "Default Actions for flows: − Edit",
        "Removed Edit from 5 flows and from some you can't see.",
    ]
    assert actions_on_flows(night_shift, *flows) == [READ] * 7


@pytest.mark.django_db
def test_dry_run_reaching_only_hidden_items_tells_no_number(
    editor, acme, refund_bot, saver_who_cannot_see
):
    night_shift = make_role(acme, "Night shift", flows=READ | EXPORT)
    other_hidden_bot = Graph.objects.create(name="Other hidden bot", org=acme)

    summary = editor.apply(
        role=night_shift,
        changes=access(remove_actions_everywhere={FLOW: EXPORT}),
        actor=saver_who_cannot_see(refund_bot, other_hidden_bot),
        dry_run=True,
    )

    removed_line, impact_line = summary.lines
    assert removed_line == "Removed Export from some flows you can't see."
    # The rulings give no exact text for an impact line about hidden items alone.
    assert impact_line.startswith("Export will be removed from some ")
    assert impact_line.endswith(".")
    assert not re.search(r"\d", impact_line)
