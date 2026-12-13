"""The escalation ceiling: nobody gives a role, or a person through a role, an action
on an item that they do not hold on that item themselves."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions import ENTITY_PERMISSION_KINDS, kind_for
from rbac.access.entity_permissions.ceiling import EntityPermissionCeiling, RoleAccessSnapshot
from rbac.access.entity_permissions.editor import (
    EntityRuleChange,
    RoleAccessChanges,
    RolePermissionEditor,
)
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.exceptions import FormValidationError, PermissionEscalationError
from rbac.models import Role, RolePermission
from rbac.models.enums import Permission
from tables.models import Graph, Secret, StorageFile
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.restore_service import RestoreService
from tables.services.storage_service.db_sync import StorageFileSync
from tests.entity_permission_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

FLOW = kind_for("flow")
PYTHON_TOOL = kind_for("python_tool")
SECRET = kind_for("secret")
FILE = kind_for("file")
MCP_TOOL = kind_for("mcp_tool")

READ, CREATE, UPDATE, DELETE, EXPORT, USE = (
    int(Permission.READ),
    int(Permission.CREATE),
    int(Permission.UPDATE),
    int(Permission.DELETE),
    int(Permission.EXPORT),
    int(Permission.USE),
)
SUPERADMIN = EffectivePermissions(is_superadmin=True, role=None)


@pytest.fixture
def editor():
    return RolePermissionEditor()


@pytest.fixture
def ceiling():
    return EntityPermissionCeiling()


@pytest.fixture
def refund_bot(acme):
    return Graph.objects.create(name="Refund bot", org=acme)


@pytest.fixture
def payroll(acme):
    return Graph.objects.create(name="Payroll", org=acme)


def custom_role(org, name, default_actions=None, rules=(), new_items_setting_off=()):
    """Store a custom role with these Default Actions and own rules `(kind, item, mask)`."""
    role = Role.objects.create(name=name, org=org, is_built_in=False)
    for resource_type, mask in (default_actions or {}).items():
        RolePermission.objects.create(
            role=role,
            resource_type=resource_type,
            permissions=mask,
            auto_grant_new_entities=resource_type not in new_items_setting_off,
        )
    for kind, item, mask in rules:
        kind.rule_model.objects.create(role=role, permissions=mask, **{kind.link_field: item})
    return role


def acting_with(role):
    """The permissions of somebody who holds `role`."""
    return EffectivePermissions.from_role(Role.objects.get(pk=role.pk))


def access(default_actions=None, auto_grant_new_entities=None, entity_rules=(), **everywhere):
    """`everywhere` takes `give_actions_everywhere` and `remove_actions_everywhere`, by kind,
    and `keep_existing_item_actions`."""
    return RoleAccessChanges(
        default_actions=default_actions,
        auto_grant_new_entities=auto_grant_new_entities or {},
        entity_rules=[
            EntityRuleChange(kind=kind, entity_id=item.pk, mask=mask)
            for kind, item, mask in entity_rules
        ],
        **everywhere,
    )


def actions_on(role, kind, item):
    """The actions the role holds on the item, whatever holds them."""
    resolver = EntityPermissionResolver(EffectivePermissions.from_role(role), role.org_id)
    return resolver.mask_of(kind, item)


def default_actions_of(role):
    return dict(RolePermission.objects.filter(role=role).values_list("resource_type", "permissions"))


def rule_masks(kind, role):
    return dict(
        kind.rule_model.objects.filter(role=role).values_list(f"{kind.link_field}_id", "permissions")
    )


def refused_items(raised):
    """The items a refusal names and how many more it only counts."""
    body = raised.value.extra_response_data
    named = [(entity["name"], entity["action"]) for entity in body["denied_entities"]]
    return named, body["hidden_denied_count"]


# ---- an own rule: the saver must hold what the rule adds, on that item ----


@pytest.mark.django_db
def test_cannot_add_edit_on_a_flow_the_saver_cannot_edit(editor, acme, refund_bot):
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, refund_bot, READ)]
    )
    support = custom_role(acme, "Support", {"flows": READ})

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support,
            changes=access(entity_rules=[(FLOW, refund_bot, READ | UPDATE)]),
            actor=acting_with(saver),
        )

    assert refused_items(raised) == ([("Refund bot", "update")], 0)
    assert 'the flow "Refund bot"' in str(raised.value.detail)
    assert rule_masks(FLOW, support) == {}


@pytest.mark.django_db
def test_can_add_edit_on_a_flow_the_saver_can_edit(editor, acme, refund_bot):
    saver = custom_role(
        acme, "Role manager", {"flows": READ}, rules=[(FLOW, refund_bot, READ | UPDATE)]
    )
    support = custom_role(acme, "Support", {"flows": READ})

    editor.apply(
        role=support,
        changes=access(entity_rules=[(FLOW, refund_bot, READ | UPDATE)]),
        actor=acting_with(saver),
    )

    assert rule_masks(FLOW, support) == {refund_bot.pk: READ | UPDATE}


@pytest.mark.django_db
def test_own_rule_that_adds_nothing_to_what_the_role_already_holds_is_allowed(
    editor, acme, refund_bot
):
    """The role holds Edit on the flow through its Default Actions already."""
    saver = custom_role(acme, "Role manager", {"flows": READ})
    support = custom_role(acme, "Support", {"flows": READ | UPDATE})

    editor.apply(
        role=support,
        changes=access(entity_rules=[(FLOW, refund_bot, READ | UPDATE)]),
        actor=acting_with(saver),
    )

    assert actions_on(support, FLOW, refund_bot) == READ | UPDATE


@pytest.mark.django_db
def test_removing_an_own_rule_is_refused_when_the_default_gives_more_than_the_saver_holds(
    editor, acme, refund_bot
):
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, refund_bot, READ)]
    )
    support = custom_role(
        acme, "Support", {"flows": READ | UPDATE}, rules=[(FLOW, refund_bot, READ)]
    )

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support,
            changes=access(entity_rules=[(FLOW, refund_bot, None)]),
            actor=acting_with(saver),
        )

    assert refused_items(raised) == ([("Refund bot", "update")], 0)
    assert rule_masks(FLOW, support) == {refund_bot.pk: READ}


@pytest.mark.django_db
def test_removing_an_own_rule_is_allowed_when_the_default_is_not_wider(editor, acme, refund_bot):
    saver = custom_role(acme, "Role manager", {"flows": READ}, rules=[(FLOW, refund_bot, READ)])
    support = custom_role(
        acme, "Support", {"flows": READ}, rules=[(FLOW, refund_bot, READ | UPDATE)]
    )

    editor.apply(
        role=support,
        changes=access(entity_rules=[(FLOW, refund_bot, None)]),
        actor=acting_with(saver),
    )

    assert rule_masks(FLOW, support) == {}


# ---- Default Actions reach new items only; giving an action everywhere reaches every item ----


@pytest.mark.django_db
def test_cannot_widen_default_beyond_the_savers_own_default_actions(editor, acme):
    saver = custom_role(acme, "Role manager", {"flows": READ, "roles": READ})
    support = custom_role(acme, "Support", {"flows": READ})

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support, changes=access({"flows": READ | UPDATE}), actor=acting_with(saver)
        )
    with pytest.raises(PermissionEscalationError):
        editor.apply(
            role=support,
            changes=access({"flows": READ, "roles": READ | UPDATE}),
            actor=acting_with(saver),
        )

    # A refusal about no single item has the shape of one about items.
    assert refused_items(raised) == ([], 0)
    assert default_actions_of(support) == {"flows": READ}


@pytest.mark.django_db
def test_default_actions_the_role_already_holds_are_not_held_against_the_saver(editor, acme):
    """Only what a save adds is checked: Edit stays, Export is added and the saver holds it."""
    saver = custom_role(acme, "Role manager", {"flows": READ | EXPORT})
    support = custom_role(acme, "Support", {"flows": READ | UPDATE})

    editor.apply(
        role=support, changes=access({"flows": READ | UPDATE | EXPORT}), actor=acting_with(saver)
    )

    assert default_actions_of(support) == {"flows": READ | UPDATE | EXPORT}


@pytest.mark.django_db
def test_cannot_give_an_action_everywhere_when_one_flow_is_beyond_the_saver(
    editor, acme, refund_bot, payroll
):
    """The saver edits flows by default, but only views the flow "Payroll"."""
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, payroll, READ)]
    )
    support = custom_role(acme, "Support", {"flows": READ})

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support,
            changes=access(give_actions_everywhere={FLOW: READ | UPDATE}),
            actor=acting_with(saver),
        )

    assert refused_items(raised) == ([("Payroll", "update")], 0)
    assert [actions_on(support, FLOW, flow) for flow in (refund_bot, payroll)] == [READ, READ]


@pytest.mark.django_db
@pytest.mark.parametrize("saver_setting_on", [True, False], ids=["saver-on", "saver-off"])
def test_widening_default_actions_alone_reaches_no_flow_and_needs_the_savers_new_items_setting(
    editor, acme, refund_bot, payroll, saver_setting_on
):
    """The same saver as above: Edit by default, only View on the flow "Payroll". Edit in
    the Default Actions reaches new flows only, so "Payroll" does not hold the saver back;
    what new flows get needs the saver's own Default Actions to reach new flows too."""
    saver = custom_role(
        acme,
        "Role manager",
        {"flows": READ | UPDATE},
        rules=[(FLOW, payroll, READ)],
        new_items_setting_off=() if saver_setting_on else ("flows",),
    )
    support = custom_role(acme, "Support", {"flows": READ})
    wider = access({"flows": READ | UPDATE})

    if saver_setting_on:
        dry_run = editor.apply(role=support, changes=wider, actor=acting_with(saver), dry_run=True)
        editor.apply(role=support, changes=wider, actor=acting_with(saver))
        assert dry_run.lines == [
            "Default Actions for flows: + Edit",
            "Existing flows keep their actions.",
        ]
    else:
        with pytest.raises(PermissionEscalationError) as raised:
            editor.apply(role=support, changes=wider, actor=acting_with(saver))
        assert refused_items(raised) == ([], 0)

    expected = READ | UPDATE if saver_setting_on else READ
    assert default_actions_of(support) == {"flows": expected}
    assert [actions_on(support, FLOW, flow) for flow in (refund_bot, payroll)] == [READ, READ]


@pytest.mark.django_db
def test_giving_an_action_everywhere_over_twenty_five_flows_beyond_the_saver_names_twenty(
    editor, acme
):
    flows = [Graph.objects.create(name=f"Flow {number:02}", org=acme) for number in range(25)]
    saver = custom_role(
        acme,
        "Role manager",
        {"flows": READ | UPDATE},
        rules=[(FLOW, flow, READ) for flow in flows],
    )
    support = custom_role(acme, "Support", {"flows": READ})

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support,
            changes=access(give_actions_everywhere={FLOW: READ | UPDATE}),
            actor=acting_with(saver),
        )

    body = raised.value.extra_response_data
    assert len(body["denied_entities"]) == 20
    assert {entity["action"] for entity in body["denied_entities"]} == {"update"}
    assert (body["more_denied_count"], body["hidden_denied_count"]) == (5, 0)
    assert str(raised.value.detail).endswith("… and 5 more.")
    assert rule_masks(FLOW, support) == {}


@pytest.mark.django_db
def test_giving_an_action_everywhere_is_refused_for_a_flow_the_saver_cannot_see(
    editor, acme, refund_bot, payroll
):
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, payroll, 0)]
    )
    support = custom_role(acme, "Support", {"flows": READ})

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support,
            changes=access(give_actions_everywhere={FLOW: READ | UPDATE}),
            actor=acting_with(saver),
        )

    assert refused_items(raised) == ([], 1)
    assert "1 item you can't see" in str(raised.value.detail)
    assert "Payroll" not in str(raised.value.detail)


@pytest.mark.django_db
def test_widening_default_ignores_flows_that_have_an_own_rule_in_the_edited_role(
    editor, acme, refund_bot
):
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, refund_bot, READ)]
    )
    support = custom_role(acme, "Support", {"flows": READ}, rules=[(FLOW, refund_bot, READ)])

    editor.apply(role=support, changes=access({"flows": READ | UPDATE}), actor=acting_with(saver))

    assert default_actions_of(support) == {"flows": READ | UPDATE}


@pytest.mark.django_db
def test_widening_default_counts_a_flow_whose_own_rule_the_same_save_removes(
    editor, acme, refund_bot
):
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, refund_bot, READ)]
    )
    support = custom_role(acme, "Support", {"flows": READ}, rules=[(FLOW, refund_bot, READ)])

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support,
            changes=access({"flows": READ | UPDATE}, entity_rules=[(FLOW, refund_bot, None)]),
            actor=acting_with(saver),
        )

    assert refused_items(raised) == ([("Refund bot", "update")], 0)


@pytest.mark.django_db
def test_widening_default_is_allowed_over_a_flow_in_the_recycle_bin_the_saver_only_views(
    editor, acme, refund_bot
):
    """The saver only views the binned flow "Refund bot". Edit in the Default Actions does not
    reach it: restored, the flow keeps the View the role had, so the role gains nothing there."""
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, refund_bot, READ)]
    )
    support = custom_role(acme, "Support", {"flows": READ})
    move_to_recycle_bin(refund_bot, None)

    editor.apply(role=support, changes=access({"flows": READ | UPDATE}), actor=acting_with(saver))
    RestoreService.restore(Graph.all_objects.get(pk=refund_bot.pk))

    assert default_actions_of(support) == {"flows": READ | UPDATE}
    assert actions_on(support, FLOW, refund_bot) == READ


@pytest.mark.django_db
def test_widening_default_ignores_a_flow_in_the_recycle_bin_the_edited_role_has_a_rule_on(
    editor, acme, refund_bot
):
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, refund_bot, READ)]
    )
    support = custom_role(acme, "Support", {"flows": READ}, rules=[(FLOW, refund_bot, READ)])
    move_to_recycle_bin(refund_bot, None)

    editor.apply(role=support, changes=access({"flows": READ | UPDATE}), actor=acting_with(saver))
    RestoreService.restore(Graph.all_objects.get(pk=refund_bot.pk))

    assert default_actions_of(support) == {"flows": READ | UPDATE}
    assert actions_on(support, FLOW, refund_bot) == READ


@pytest.mark.django_db
def test_giving_an_action_everywhere_is_refused_over_a_flow_in_the_recycle_bin_beyond_the_saver(
    editor, acme, refund_bot
):
    """Restored, the binned flow "Refund bot" would be edited by the role and only viewed by the saver."""
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, refund_bot, READ)]
    )
    support = custom_role(acme, "Support", {"flows": READ})
    move_to_recycle_bin(refund_bot, None)

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support,
            changes=access(give_actions_everywhere={FLOW: READ | UPDATE}),
            actor=acting_with(saver),
        )

    assert refused_items(raised) == ([], 1)
    assert "Refund bot" not in str(raised.value.detail)
    assert rule_masks(FLOW, support) == {}


@pytest.mark.django_db
def test_widening_default_ignores_another_organizations_flow(editor, acme, beta):
    """The saver's role views a flow of the organization Beta only; the role is of Acme."""
    foreign_flow = Graph.objects.create(name="Foreign bot", org=beta)
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, foreign_flow, READ)]
    )
    support = custom_role(acme, "Support", {"flows": READ})

    editor.apply(role=support, changes=access({"flows": READ | UPDATE}), actor=acting_with(saver))

    assert default_actions_of(support) == {"flows": READ | UPDATE}


@pytest.mark.django_db
def test_widening_default_of_a_type_with_two_kinds_keeps_the_items_of_both(editor, acme):
    """The saver only views the python tool and the MCP tool; Edit in the Default Actions
    of tools reaches neither of them."""
    python_tool = make_python_tool("Invoice parser", org=acme)
    mcp_tool = ITEM_FACTORIES["mcp_tool"](acme, "Mail sender")
    saver = custom_role(
        acme,
        "Role manager",
        {"tools": READ | UPDATE},
        rules=[(PYTHON_TOOL, python_tool, READ), (MCP_TOOL, mcp_tool, READ)],
    )
    support = custom_role(acme, "Support", {"tools": READ})

    editor.apply(role=support, changes=access({"tools": READ | UPDATE}), actor=acting_with(saver))

    assert default_actions_of(support) == {"tools": READ | UPDATE}
    assert [
        actions_on(support, PYTHON_TOOL, python_tool),
        actions_on(support, MCP_TOOL, mcp_tool),
    ] == [READ, READ]


# ---- the other kinds: the same rules, each with its own actions ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("kind_code", "action", "action_code"),
    [
        ("agent", UPDATE, "update"),
        ("mcp_tool", DELETE, "delete"),
        ("knowledge_source", EXPORT, "export"),
        # A secret has no Edit and no Export: its own actions are View, Use and Delete.
        ("secret", USE, "use"),
    ],
)
def test_an_action_the_saver_lacks_on_one_item_is_beyond_them_for_every_kind(
    editor, ceiling, acme, kind_code, action, action_code
):
    """The saver holds the action by default, but only views the one item "Shared item"."""
    kind = kind_for(kind_code)
    resource_type = kind.resource_type.value
    item = ITEM_FACTORIES[kind_code](acme, "Shared item")
    saver = custom_role(
        acme, "Role manager", {resource_type: READ | action}, rules=[(kind, item, READ)]
    )
    support = custom_role(acme, "Support", {resource_type: READ})
    holds_it_on_the_item = custom_role(
        acme, "Night shift", {resource_type: READ}, rules=[(kind, item, READ | action)]
    )
    refusal = ([("Shared item", action_code)], 0)

    with pytest.raises(PermissionEscalationError) as by_an_own_rule:
        editor.apply(
            role=support,
            changes=access(entity_rules=[(kind, item, READ | action)]),
            actor=acting_with(saver),
        )
    with pytest.raises(PermissionEscalationError) as by_giving_everywhere:
        editor.apply(
            role=support,
            changes=access(give_actions_everywhere={kind: READ | action}),
            actor=acting_with(saver),
        )
    with pytest.raises(PermissionEscalationError) as by_assigning:
        ceiling.assert_role_within(
            actor=acting_with(saver), org_id=acme.id, role=holds_it_on_the_item
        )

    assert refused_items(by_an_own_rule) == refusal
    assert refused_items(by_giving_everywhere) == refusal
    assert refused_items(by_assigning) == refusal
    assert actions_on(support, kind, item) == READ

    # Once the saver holds the action on the item, all three are within them.
    kind.rule_model.objects.filter(role=saver).update(permissions=READ | action)
    ceiling.assert_role_within(actor=acting_with(saver), org_id=acme.id, role=holds_it_on_the_item)
    given_everywhere = custom_role(acme, "Day shift", {resource_type: READ})
    editor.apply(
        role=support,
        changes=access(entity_rules=[(kind, item, READ | action)]),
        actor=acting_with(saver),
    )
    editor.apply(
        role=given_everywhere,
        changes=access(give_actions_everywhere={kind: READ | action}),
        actor=acting_with(saver),
    )

    assert actions_on(support, kind, item) == READ | action
    assert actions_on(given_everywhere, kind, item) == READ | action
    assert default_actions_of(given_everywhere) == {resource_type: READ}


@pytest.mark.django_db
def test_widening_secrets_default_ignores_a_secret_the_platform_keeps_internal(editor, acme):
    """No role reaches a system secret, so a rule stored on one holds nobody back."""
    internal = Secret.all_objects.create(
        name="system_storage", value="ciphertext", org=acme, system=True
    )
    saver = custom_role(
        acme, "Role manager", {"secrets": READ | USE}, rules=[(SECRET, internal, 0)]
    )
    support = custom_role(acme, "Support", {"secrets": READ})

    editor.apply(role=support, changes=access({"secrets": READ | USE}), actor=acting_with(saver))

    assert default_actions_of(support) == {"secrets": READ | USE}


# ---- removing is always allowed, and never tells of an item the saver cannot see ----


@pytest.mark.django_db
def test_removing_an_action_on_a_hidden_flow_is_allowed_and_names_nothing(
    editor, acme, refund_bot, payroll
):
    """The saver views the flow "Refund bot" and nothing else: no flow by default, and
    the flow "Payroll" not at all. The role keeps more than that after the save."""
    saver = custom_role(
        acme, "Role manager", {"roles": READ}, rules=[(FLOW, refund_bot, READ), (FLOW, payroll, 0)]
    )
    support = custom_role(
        acme,
        "Support",
        {"flows": READ | UPDATE | DELETE},
        rules=[(FLOW, refund_bot, READ | UPDATE | DELETE)],
    )
    narrower = access(
        {"flows": READ},
        entity_rules=[(FLOW, refund_bot, READ)],
        remove_actions_everywhere={FLOW: UPDATE | DELETE},
    )

    summary = editor.apply(role=support, changes=narrower, actor=acting_with(saver), dry_run=True)
    editor.apply(role=support, changes=narrower, actor=acting_with(saver))

    assert default_actions_of(support) == {"flows": READ}
    assert [actions_on(support, FLOW, flow) for flow in (refund_bot, payroll)] == [READ, READ]
    # The hidden flow is told without a number.
    assert "Edit will be removed from 1 flow and from some items you can't see." in summary.lines
    assert "Payroll" not in " ".join(summary.lines)


@pytest.mark.django_db
def test_turning_the_checkbox_off_is_always_allowed(editor, acme, payroll):
    saver = custom_role(acme, "Role manager", {"roles": READ}, rules=[(FLOW, payroll, 0)])
    support = custom_role(acme, "Support", {"flows": READ | UPDATE})

    editor.apply(
        role=support,
        changes=access(auto_grant_new_entities={"flows": False}),
        actor=acting_with(saver),
    )

    row = RolePermission.objects.get(role=support, resource_type="flows")
    assert row.auto_grant_new_entities is False


@pytest.mark.django_db
def test_narrowing_an_own_rule_is_allowed_whatever_the_saver_holds(editor, acme, refund_bot):
    saver = custom_role(acme, "Role manager", {"flows": READ})
    support = custom_role(
        acme, "Support", {"flows": READ}, rules=[(FLOW, refund_bot, READ | UPDATE | DELETE)]
    )

    editor.apply(
        role=support,
        changes=access(entity_rules=[(FLOW, refund_bot, READ | UPDATE)]),
        actor=acting_with(saver),
    )

    assert rule_masks(FLOW, support) == {refund_bot.pk: READ | UPDATE}


# ---- the new-items checkbox ----


@pytest.mark.django_db
@pytest.mark.parametrize("saver_has_it_on", [False, True], ids=["saver-off", "saver-on"])
def test_turning_the_checkbox_on_needs_it_on_the_savers_role(editor, acme, saver_has_it_on):
    saver = custom_role(
        acme,
        "Role manager",
        {"flows": READ | UPDATE},
        new_items_setting_off=() if saver_has_it_on else ("flows",),
    )
    support = custom_role(acme, "Support", {"flows": READ}, new_items_setting_off=("flows",))
    turn_on = access(auto_grant_new_entities={"flows": True})

    if saver_has_it_on:
        editor.apply(role=support, changes=turn_on, actor=acting_with(saver))
    else:
        with pytest.raises(PermissionEscalationError):
            editor.apply(role=support, changes=turn_on, actor=acting_with(saver))

    row = RolePermission.objects.get(role=support, resource_type="flows")
    assert row.auto_grant_new_entities is saver_has_it_on


@pytest.mark.django_db
def test_turning_the_checkbox_on_needs_the_roles_default_actions_from_the_saver(editor, acme):
    """The Default Actions stay as they are, yet turning the checkbox on hands them out anew."""
    saver = custom_role(acme, "Role manager", {"flows": READ})
    support = custom_role(
        acme, "Support", {"flows": READ | UPDATE}, new_items_setting_off=("flows",)
    )

    with pytest.raises(PermissionEscalationError):
        editor.apply(
            role=support,
            changes=access(auto_grant_new_entities={"flows": True}),
            actor=acting_with(saver),
        )


@pytest.mark.django_db
def test_turning_the_checkbox_on_is_no_gain_on_the_flows_that_exist(editor, acme, refund_bot):
    """The saver only views the flow "Refund bot"; the role edited it before and still does."""
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, refund_bot, READ)]
    )
    support = custom_role(
        acme, "Support", {"flows": READ | UPDATE}, new_items_setting_off=("flows",)
    )

    editor.apply(
        role=support,
        changes=access(auto_grant_new_entities={"flows": True}),
        actor=acting_with(saver),
    )

    row = RolePermission.objects.get(role=support, resource_type="flows")
    assert row.auto_grant_new_entities is True


@pytest.mark.django_db
@pytest.mark.parametrize("sent_setting", [None, True, False], ids=["not-sent", "on", "off"])
def test_new_role_with_the_checkbox_on_needs_it_on_the_savers_role(editor, acme, sent_setting):
    """A new role has the checkbox on unless the save turns it off."""
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, new_items_setting_off=("flows",)
    )
    support = custom_role(acme, "Support")
    changes = access(
        {"flows": READ},
        auto_grant_new_entities={} if sent_setting is None else {"flows": sent_setting},
    )

    if sent_setting is False:
        editor.apply(role=support, changes=changes, actor=acting_with(saver))
        assert default_actions_of(support) == {"flows": READ}
    else:
        with pytest.raises(PermissionEscalationError):
            editor.apply(role=support, changes=changes, actor=acting_with(saver))
        assert default_actions_of(support) == {}


@pytest.mark.django_db
@pytest.mark.parametrize("role_has_it_on", [True, False], ids=["role-on", "role-off"])
def test_widening_default_under_the_checkbox_needs_it_on_the_savers_role(
    editor, acme, role_has_it_on
):
    """The saver's own Default Actions do not apply to new flows, so the saver cannot
    give Edit on new flows; where the role's checkbox is off, nothing is given on them."""
    saver = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, new_items_setting_off=("flows",)
    )
    support = custom_role(
        acme,
        "Support",
        {"flows": READ},
        new_items_setting_off=() if role_has_it_on else ("flows",),
    )
    wider = access({"flows": READ | UPDATE})

    if role_has_it_on:
        with pytest.raises(PermissionEscalationError) as raised:
            editor.apply(role=support, changes=wider, actor=acting_with(saver))
        assert refused_items(raised) == ([], 0)
    else:
        editor.apply(role=support, changes=wider, actor=acting_with(saver))

    expected = READ if role_has_it_on else READ | UPDATE
    assert default_actions_of(support) == {"flows": expected}


@pytest.mark.django_db
def test_the_checkbox_does_not_hold_back_a_type_that_has_none(editor, acme):
    """Files have no such checkbox: a row that says "off" for them means nothing."""
    saver = custom_role(
        acme, "Role manager", {"files": READ | UPDATE}, new_items_setting_off=("files",)
    )
    support = custom_role(acme, "Support", {"files": READ})

    editor.apply(role=support, changes=access({"files": READ | UPDATE}), actor=acting_with(saver))

    assert default_actions_of(support) == {"files": READ | UPDATE}


# ---- who is not held back ----


@pytest.mark.django_db
def test_superadmin_and_built_in_org_admin_pass(
    editor, ceiling, acme, refund_bot, role_org_admin, django_assert_num_queries
):
    support = custom_role(acme, "Support", {"flows": READ}, new_items_setting_off=("flows",))
    changes = access(
        {"flows": READ | UPDATE | DELETE},
        auto_grant_new_entities={"flows": True},
        entity_rules=[(FLOW, refund_bot, READ | EXPORT)],
    )

    editor.apply(role=support, changes=changes, actor=acting_with(role_org_admin), dry_run=True)
    editor.apply(role=support, changes=changes, actor=SUPERADMIN)

    assert default_actions_of(support) == {"flows": READ | UPDATE | DELETE}
    assert rule_masks(FLOW, support) == {refund_bot.pk: READ | EXPORT}
    ceiling.assert_role_within(actor=acting_with(role_org_admin), org_id=acme.id, role=support)
    with django_assert_num_queries(0):
        ceiling.assert_role_within(actor=SUPERADMIN, org_id=acme.id, role=support)


@pytest.mark.django_db
def test_built_in_member_is_still_bound_by_its_own_default_actions(
    editor, ceiling, acme, refund_bot, role_member, role_org_admin
):
    support = custom_role(acme, "Support", {"flows": READ})
    member = acting_with(role_member)
    assert not member.can_by_default("roles", Permission.UPDATE)

    with pytest.raises(PermissionEscalationError):
        editor.apply(
            role=support,
            changes=access({"roles": READ | UPDATE}, keep_existing_item_actions=True),
            actor=member,
        )
    with pytest.raises(PermissionEscalationError):
        ceiling.assert_role_within(actor=member, org_id=acme.id, role=role_org_admin)


# ---- the saver edits the role they hold themselves ----


@pytest.mark.django_db
def test_saver_may_save_their_own_role_when_it_gains_nothing(editor, acme, refund_bot, payroll):
    """An own rule that repeats what the Default Actions give already, and a narrower one."""
    own_role = custom_role(
        acme,
        "Role manager",
        {"flows": READ | UPDATE},
        rules=[(FLOW, refund_bot, READ | UPDATE | DELETE)],
    )

    editor.apply(
        role=own_role,
        changes=access(
            entity_rules=[(FLOW, payroll, READ | UPDATE), (FLOW, refund_bot, READ | UPDATE)]
        ),
        actor=acting_with(own_role),
    )

    assert [actions_on(own_role, FLOW, flow) for flow in (payroll, refund_bot)] == [
        READ | UPDATE,
        READ | UPDATE,
    ]


@pytest.mark.django_db
def test_saver_cannot_give_their_own_role_an_action_they_lack_on_a_flow(
    editor, acme, refund_bot
):
    own_role = custom_role(
        acme, "Role manager", {"flows": READ | UPDATE}, rules=[(FLOW, refund_bot, READ)]
    )

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=own_role,
            changes=access(entity_rules=[(FLOW, refund_bot, READ | UPDATE)]),
            actor=acting_with(own_role),
        )
    with pytest.raises(PermissionEscalationError):
        editor.apply(
            role=own_role,
            changes=access(entity_rules=[(FLOW, refund_bot, None)]),
            actor=acting_with(own_role),
        )
    with pytest.raises(PermissionEscalationError):
        editor.apply(
            role=own_role,
            changes=access({"flows": READ | UPDATE | DELETE}),
            actor=acting_with(own_role),
        )

    assert refused_items(raised) == ([("Refund bot", "update")], 0)
    assert rule_masks(FLOW, own_role) == {refund_bot.pk: READ}
    assert default_actions_of(own_role) == {"flows": READ | UPDATE}


# ---- somebody with no role in the organization ----


@pytest.mark.django_db
def test_actor_without_a_role_is_refused_any_gain(
    ceiling, acme, refund_bot, django_assert_num_queries
):
    without_a_role = EffectivePermissions(is_superadmin=False, role=None)
    viewers = custom_role(acme, "Viewers", {"flows": READ})
    viewers = Role.objects.prefetch_related("permissions_set").get(pk=viewers.pk)
    one_flow_only = custom_role(acme, "One flow only", rules=[(FLOW, refund_bot, READ)])
    one_flow_only = Role.objects.prefetch_related("permissions_set").get(pk=one_flow_only.pk)
    nothing = RoleAccessSnapshot(default_actions={}, auto_grant_new_entities={}, entity_rules={})
    a_rule = RoleAccessSnapshot(
        default_actions={},
        auto_grant_new_entities={},
        entity_rules={(FLOW, refund_bot.pk): READ},
    )

    # Default Actions are refused on what the actor holds by default: nothing is read.
    with django_assert_num_queries(0), pytest.raises(PermissionEscalationError):
        ceiling.assert_role_within(actor=without_a_role, org_id=acme.id, role=viewers)
    # A rule on one flow is refused on that flow: the flows are read, once.
    with django_assert_num_queries(1), pytest.raises(PermissionEscalationError) as raised:
        ceiling.assert_save_within(
            actor=without_a_role, org_id=acme.id, role=viewers, before=nothing, after=a_rule
        )
    with pytest.raises(PermissionEscalationError):
        ceiling.assert_role_within(actor=without_a_role, org_id=acme.id, role=one_flow_only)

    assert refused_items(raised) == ([], 1)
    assert "Refund bot" not in str(raised.value.detail)


@pytest.mark.django_db
def test_actor_without_a_role_may_do_what_gives_nothing(ceiling, acme, refund_bot):
    without_a_role = EffectivePermissions(is_superadmin=False, role=None)
    empty_role = custom_role(acme, "Nothing yet")
    viewers = custom_role(acme, "Viewers", {"flows": READ}, rules=[(FLOW, refund_bot, READ)])
    stored = RoleAccessSnapshot(
        default_actions={"flows": READ},
        auto_grant_new_entities={"flows": True},
        entity_rules={(FLOW, refund_bot.pk): READ},
    )
    emptied = RoleAccessSnapshot(
        default_actions={"flows": 0},
        auto_grant_new_entities={"flows": True},
        entity_rules={(FLOW, refund_bot.pk): 0},
    )

    ceiling.assert_role_within(actor=without_a_role, org_id=acme.id, role=empty_role)
    ceiling.assert_save_within(
        actor=without_a_role, org_id=acme.id, role=viewers, before=stored, after=emptied
    )


# ---- validation answers before the ceiling ----


@pytest.mark.django_db
def test_an_invalid_change_is_answered_before_the_ceiling(editor, acme):
    saver = custom_role(acme, "Role manager", {"roles": READ})
    support = custom_role(acme, "Support")

    with pytest.raises(FormValidationError):
        editor.apply(role=support, changes=access({"flows": UPDATE}), actor=acting_with(saver))


# ---- assigning a role: the whole role, on every item ----


@pytest.mark.django_db
def test_role_is_within_the_assigner_when_it_holds_no_more_on_any_flow(
    ceiling, acme, refund_bot, payroll
):
    assigner = custom_role(
        acme,
        "Team lead",
        {"flows": READ},
        rules=[(FLOW, refund_bot, READ | UPDATE), (FLOW, payroll, 0)],
    )
    support = custom_role(
        acme,
        "Support",
        {"flows": READ},
        rules=[(FLOW, refund_bot, READ | UPDATE), (FLOW, payroll, 0)],
    )

    ceiling.assert_role_within(actor=acting_with(assigner), org_id=acme.id, role=support)


@pytest.mark.django_db
def test_role_with_an_own_rule_beyond_the_assigner_on_one_flow_is_refused(
    ceiling, acme, refund_bot
):
    assigner = custom_role(acme, "Team lead", {"flows": READ})
    support = custom_role(
        acme, "Support", {"flows": READ}, rules=[(FLOW, refund_bot, READ | UPDATE)]
    )

    with pytest.raises(PermissionEscalationError) as raised:
        ceiling.assert_role_within(actor=acting_with(assigner), org_id=acme.id, role=support)

    assert refused_items(raised) == ([("Refund bot", "update")], 0)


@pytest.mark.django_db
def test_role_whose_default_reaches_a_flow_hidden_from_the_assigner_is_refused(
    ceiling, acme, refund_bot, payroll, role_viewer
):
    """The assigner holds what Viewer holds by default, but nothing on the flow "Payroll"."""
    assigner = custom_role(
        acme, "Team lead", EffectivePermissions.bits_of(role_viewer), rules=[(FLOW, payroll, 0)]
    )
    support = custom_role(acme, "Support", {"flows": READ})

    for role in (support, role_viewer):
        with pytest.raises(PermissionEscalationError) as raised:
            ceiling.assert_role_within(actor=acting_with(assigner), org_id=acme.id, role=role)

        assert refused_items(raised) == ([], 1)
        assert "Payroll" not in str(raised.value.detail)


@pytest.mark.django_db
def test_role_with_default_actions_beyond_the_assigners_is_refused(ceiling, acme):
    assigner = custom_role(acme, "Team lead", {"flows": READ})
    support = custom_role(acme, "Support", {"flows": READ | UPDATE})

    with pytest.raises(PermissionEscalationError):
        ceiling.assert_role_within(actor=acting_with(assigner), org_id=acme.id, role=support)


@pytest.mark.django_db
def test_role_that_applies_its_default_actions_to_new_flows_needs_that_of_the_assigner(
    ceiling, acme, role_viewer
):
    """The assigner views flows, but not the flows other roles create later: a role that
    views those too holds more. A built-in role always does."""
    assigner = acting_with(
        custom_role(
            acme,
            "Team lead",
            EffectivePermissions.bits_of(role_viewer),
            new_items_setting_off=("flows",),
        )
    )
    views_new_flows = custom_role(acme, "Support", {"flows": READ})
    views_no_new_flows = custom_role(
        acme, "Night shift", {"flows": READ}, new_items_setting_off=("flows",)
    )

    # No row of a built-in role can turn that off for it.
    RolePermission.objects.filter(role=role_viewer, resource_type="flows").update(
        auto_grant_new_entities=False
    )

    for role in (views_new_flows, role_viewer):
        with pytest.raises(PermissionEscalationError) as raised:
            ceiling.assert_role_within(actor=assigner, org_id=acme.id, role=role)

        assert refused_items(raised) == ([], 0)
    ceiling.assert_role_within(actor=assigner, org_id=acme.id, role=views_no_new_flows)


@pytest.mark.django_db
def test_role_that_applies_its_default_actions_to_new_flows_is_within_an_assigner_who_does(
    ceiling, acme, role_viewer, role_org_admin
):
    with_the_setting_on = custom_role(acme, "Team lead", EffectivePermissions.bits_of(role_viewer))
    support = custom_role(acme, "Support", {"flows": READ})

    for assigner in (acting_with(with_the_setting_on), acting_with(role_org_admin), SUPERADMIN):
        for role in (support, role_viewer):
            ceiling.assert_role_within(actor=assigner, org_id=acme.id, role=role)


@pytest.mark.django_db
def test_role_with_a_rule_beyond_the_assigner_on_a_flow_in_the_recycle_bin_is_refused(
    ceiling, acme, refund_bot
):
    assigner = custom_role(acme, "Team lead", {"flows": READ})
    support = custom_role(
        acme, "Support", {"flows": READ}, rules=[(FLOW, refund_bot, READ | UPDATE)]
    )
    move_to_recycle_bin(refund_bot, None)

    with pytest.raises(PermissionEscalationError) as raised:
        ceiling.assert_role_within(actor=acting_with(assigner), org_id=acme.id, role=support)

    assert refused_items(raised) == ([], 1)
    assert "Refund bot" not in str(raised.value.detail)


@pytest.mark.django_db
def test_rules_on_another_organizations_items_play_no_part_in_an_assignment(
    ceiling, acme, beta, role_viewer
):
    """The assigner's role hides a flow of the organization Beta; the assignment is in Acme."""
    foreign_flow = Graph.objects.create(name="Foreign bot", org=beta)
    assigner = custom_role(
        beta, "Team lead", EffectivePermissions.bits_of(role_viewer), rules=[(FLOW, foreign_flow, 0)]
    )

    ceiling.assert_role_within(actor=acting_with(assigner), org_id=acme.id, role=role_viewer)
    with pytest.raises(PermissionEscalationError):
        ceiling.assert_role_within(actor=acting_with(assigner), org_id=beta.id, role=role_viewer)


@pytest.mark.django_db
def test_role_of_another_organization_is_never_compared(ceiling, acme, beta):
    assigner = custom_role(acme, "Team lead", {"flows": READ})
    foreign_role = custom_role(beta, "Support", {"flows": READ})

    with pytest.raises(ValueError):
        ceiling.assert_role_within(actor=acting_with(assigner), org_id=acme.id, role=foreign_role)


@pytest.mark.django_db
def test_an_item_a_save_names_that_cannot_be_read_is_refused_and_not_named(ceiling, acme, beta):
    foreign_flow = Graph.objects.create(name="Foreign bot", org=beta)
    saver = custom_role(acme, "Role manager", {"flows": READ | UPDATE})
    support = custom_role(acme, "Support", {"flows": READ})
    stored = RoleAccessSnapshot(
        default_actions={"flows": READ}, auto_grant_new_entities={}, entity_rules={}
    )
    with_a_rule = RoleAccessSnapshot(
        default_actions={"flows": READ},
        auto_grant_new_entities={},
        entity_rules={(FLOW, foreign_flow.pk): READ | UPDATE},
    )

    with pytest.raises(PermissionEscalationError) as raised:
        ceiling.assert_save_within(
            actor=acting_with(saver), org_id=acme.id, role=support, before=stored, after=with_a_rule
        )

    assert refused_items(raised) == ([], 1)
    assert "Foreign bot" not in str(raised.value.detail)


# ---- files and folders: compared along the folder tree ----


@pytest.mark.django_db
def test_files_where_the_saver_holds_less_refuse_giving_everywhere_and_widening_default(
    editor, acme
):
    """Inside the folder "finance" the saver only views. Giving Edit to every file reaches
    it. Edit in the Default Actions reaches no existing file, but a file moved or restored
    out of "finance" would follow them: for files the gain is judged at the saver's rules too."""
    finance, report = store(acme, "finance/", "finance/report.csv")
    saver = custom_role(
        acme, "Role manager", {"files": READ | UPDATE}, rules=[(FILE, finance, READ)]
    )
    support = custom_role(acme, "Support", {"files": READ})

    with pytest.raises(PermissionEscalationError) as by_giving_everywhere:
        editor.apply(
            role=support,
            changes=access(give_actions_everywhere={FILE: READ | UPDATE}),
            actor=acting_with(saver),
        )
    with pytest.raises(PermissionEscalationError) as by_widening_default:
        editor.apply(
            role=support, changes=access({"files": READ | UPDATE}), actor=acting_with(saver)
        )

    assert refused_items(by_giving_everywhere) == ([("finance", "update")], 0)
    assert refused_items(by_widening_default) == ([("finance", "update")], 0)
    assert default_actions_of(support) == {"files": READ}
    assert [actions_on(support, FILE, item) for item in (finance, report)] == [READ, READ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("saver_rule_on_the_file", "refused"),
    [
        (READ | UPDATE, True),
        # Create cannot be held on a file: the gained actions the file can hold are enough.
        (READ | UPDATE | DELETE, False),
        (None, False),
    ],
    ids=["saver-lacks-delete-there", "saver-holds-the-gain-there", "saver-has-no-file-rule"],
)
def test_widening_files_default_is_judged_at_the_savers_file_rules(
    editor, acme, saver_rule_on_the_file, refused
):
    """The saver holds every files action by default; an owner took Delete away from them on
    "reports/q4.csv". "Night shift" holds nothing on files. Widened, its Default Actions reach
    no existing file ("reports/" keeps nothing), yet once q4.csv is moved to the root, or
    restored after "reports/" was binned apart, it follows them: Night shift would delete a
    file the saver cannot. So the widening itself is refused, naming the file."""
    every_files_action = READ | CREATE | UPDATE | DELETE
    _reports, q4 = store(acme, "reports/", "reports/q4.csv")
    rules = [] if saver_rule_on_the_file is None else [(FILE, q4, saver_rule_on_the_file)]
    saver = custom_role(acme, "Role manager", {"files": every_files_action}, rules=rules)
    night_shift = custom_role(acme, "Night shift", {"files": 0})
    widening = access({"files": every_files_action})

    if not refused:
        editor.apply(role=night_shift, changes=widening, actor=acting_with(saver))
        assert default_actions_of(night_shift) == {"files": every_files_action}
        return
    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(role=night_shift, changes=widening, actor=acting_with(saver))

    assert refused_items(raised) == ([("q4.csv", "delete")], 0)
    assert default_actions_of(night_shift) == {"files": 0}


@pytest.mark.django_db
def test_folder_rule_cannot_give_more_than_the_saver_holds_deeper_inside(editor, acme):
    finance, payroll_folder, _slip = store(
        acme, "finance/", "finance/payroll/", "finance/payroll/slip.pdf"
    )
    saver = custom_role(
        acme, "Role manager", {"files": READ | UPDATE}, rules=[(FILE, payroll_folder, READ)]
    )
    support = custom_role(acme, "Support", {"files": READ})

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support,
            changes=access(entity_rules=[(FILE, finance, READ | UPDATE)]),
            actor=acting_with(saver),
        )

    assert refused_items(raised) == ([("payroll", "update")], 0)
    assert rule_masks(FILE, support) == {}


@pytest.mark.django_db
def test_folder_rule_within_the_saver_everywhere_inside_is_allowed(editor, acme):
    finance, payroll_folder = store(acme, "finance/", "finance/payroll/")
    saver = custom_role(
        acme,
        "Role manager",
        {"files": READ},
        rules=[(FILE, finance, READ | UPDATE | CREATE), (FILE, payroll_folder, READ | UPDATE)],
    )
    support = custom_role(acme, "Support", {"files": READ})

    editor.apply(
        role=support,
        changes=access(entity_rules=[(FILE, finance, READ | UPDATE)]),
        actor=acting_with(saver),
    )

    assert rule_masks(FILE, support) == {finance.pk: READ | UPDATE}


@pytest.mark.django_db
def test_folder_rule_cannot_give_create_the_saver_lacks_in_that_folder(editor, acme):
    (inbox,) = store(acme, "inbox/")
    saver = custom_role(acme, "Role manager", {"files": READ | UPDATE})
    support = custom_role(acme, "Support", {"files": READ})

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support,
            changes=access(entity_rules=[(FILE, inbox, READ | CREATE)]),
            actor=acting_with(saver),
        )

    assert refused_items(raised) == ([("inbox", "create")], 0)


@pytest.mark.django_db
def test_assigning_a_role_compares_files_along_the_folder_tree(ceiling, acme):
    finance, payroll_folder = store(acme, "finance/", "finance/payroll/")
    support = custom_role(acme, "Support", {"files": READ}, rules=[(FILE, finance, READ | UPDATE)])
    holds_it_everywhere = custom_role(
        acme, "Team lead", {"files": READ}, rules=[(FILE, finance, READ | UPDATE | DELETE)]
    )
    holds_less_deeper = custom_role(
        acme,
        "Shift lead",
        {"files": READ | UPDATE},
        rules=[(FILE, payroll_folder, 0)],
    )

    ceiling.assert_role_within(actor=acting_with(holds_it_everywhere), org_id=acme.id, role=support)
    with pytest.raises(PermissionEscalationError) as raised:
        ceiling.assert_role_within(
            actor=acting_with(holds_less_deeper), org_id=acme.id, role=support
        )

    assert refused_items(raised) == ([], 1)
    assert "payroll" not in str(raised.value.detail)


def restore_storage_batch(row):
    """Bring the row's batch back out of the recycle bin, as the storage restore does to the rows."""
    batch = StorageFile.all_objects.get(pk=row.pk).soft_delete_batch
    StorageFile.all_objects.filter(soft_delete_batch=batch).update(
        active=True, soft_deleted_at=None, soft_delete_batch=None
    )


@pytest.mark.django_db
def test_widening_files_default_over_a_binned_folder(editor, acme):
    """The folder "finance" is in the recycle bin with its file, and the saver only views it.
    The saver's rule there still counts, so the saver cannot widen the Default Actions with
    Edit, and the binned folder is counted, never named. A superadmin can: Edit does not reach
    the binned items, and restored, both keep the View the role had."""
    finance, report = store(acme, "finance/", "finance/report.csv")
    saver = custom_role(
        acme, "Role manager", {"files": READ | UPDATE}, rules=[(FILE, finance, READ)]
    )
    support = custom_role(acme, "Support", {"files": READ})
    StorageFileSync.on_soft_delete(acme.id, "finance/", user=None)
    wider = access({"files": READ | UPDATE})

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(role=support, changes=wider, actor=acting_with(saver))
    assert refused_items(raised) == ([], 1)
    assert "finance" not in str(raised.value.detail)

    editor.apply(role=support, changes=wider, actor=SUPERADMIN)
    restore_storage_batch(finance)

    assert default_actions_of(support) == {"files": READ | UPDATE}
    assert [actions_on(support, FILE, item) for item in (finance, report)] == [READ, READ]


@pytest.mark.django_db
def test_rule_on_a_folder_in_the_recycle_bin_is_counted_and_never_named(editor, ceiling, acme):
    """Restored, the folder "finance" brings the saver's rule back: inside it the saver only
    views, so giving every file Edit, or handing out a role that edits there, is refused.
    A new stored "finance" folder takes the path but not the binned folder's rule."""
    (finance,) = store(acme, "finance/", "finance/report.csv")[:1]
    saver = custom_role(
        acme, "Role manager", {"files": READ | UPDATE}, rules=[(FILE, finance, READ)]
    )
    support = custom_role(acme, "Support", {"files": READ})
    StorageFileSync.on_soft_delete(acme.id, "finance/", user=None)
    store(acme, "finance/")
    edits_files = custom_role(acme, "Editor", {"files": READ | UPDATE})

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support,
            changes=access(give_actions_everywhere={FILE: READ | UPDATE}),
            actor=acting_with(saver),
        )
    with pytest.raises(PermissionEscalationError):
        ceiling.assert_role_within(actor=acting_with(saver), org_id=acme.id, role=edits_files)

    assert refused_items(raised) == ([], 1)
    assert "finance" not in str(raised.value.detail)
    assert rule_masks(FILE, support) == {}


@pytest.mark.django_db
@pytest.mark.parametrize("actor_hides_it", [True, False], ids=["actor-hides-it", "actor-views-it"])
def test_widening_a_binned_folder_rule_is_held_to_the_actor_on_rows_binned_before_it(
    ceiling, acme, actor_hides_it
):
    """"secret/a.txt" was binned on its own, then "secret" with the role's rule 0 on it,
    then another "secret". Both roles view files by default. Widening the role's rule on
    the binned "secret" to View gives it View on "a.txt", which no rule point stands for:
    refused, and only counted, when the actor's rule on the other binned "secret" hides it."""
    hidden_folder, _ = store(acme, "secret/", "secret/a.txt")
    StorageFileSync.on_soft_delete(acme.id, "secret/a.txt", user=None)
    StorageFileSync.on_soft_delete(acme.id, "secret/", user=None)
    (other_folder,) = store(acme, "secret/")
    StorageFileSync.on_soft_delete(acme.id, "secret/", user=None)
    support = custom_role(acme, "Support", {"files": READ}, rules=[(FILE, hidden_folder, 0)])
    actor_rules = [(FILE, other_folder, 0)] if actor_hides_it else []
    saver = custom_role(acme, "Role manager", {"files": READ}, rules=actor_rules)

    def access_with(rule_mask):
        return RoleAccessSnapshot(
            default_actions={"files": READ},
            auto_grant_new_entities={},
            entity_rules={(FILE, hidden_folder.pk): rule_mask},
        )

    def widen():
        ceiling.assert_save_within(
            actor=acting_with(saver),
            org_id=acme.id,
            role=support,
            before=access_with(0),
            after=access_with(READ),
        )

    if not actor_hides_it:
        widen()
        return
    with pytest.raises(PermissionEscalationError) as raised:
        widen()
    assert refused_items(raised) == ([], 1)
    assert "secret" not in str(raised.value.detail)


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["assign-the-role", "widen-a-stored-folder-rule"])
@pytest.mark.parametrize("actor_hides_it", [True, False], ids=["actor-hides-it", "actor-views-it"])
def test_a_binned_file_below_stored_folders_is_held_to_the_actor(
    editor, ceiling, acme, operation, actor_hides_it
):
    """"secret/sub/r.txt" was binned on its own, below a stored "secret/sub" both roles view
    by an own rule. Two older "secret" folders are in the bin: one with the role's View
    rule, one with the actor's rule hiding it. Restored, "r.txt" sits under the stored
    folders, and the binned folders only narrow it: the actor, viewing files by default,
    is left without View on it, while the role keeps View through the stored "secret/sub"."""
    (first_secret,) = store(acme, "secret/")
    StorageFileSync.on_soft_delete(acme.id, "secret/", user=None)
    (second_secret,) = store(acme, "secret/")
    StorageFileSync.on_soft_delete(acme.id, "secret/", user=None)
    _, sub_folder, _ = store(acme, "secret/", "secret/sub/", "secret/sub/r.txt")
    StorageFileSync.on_soft_delete(acme.id, "secret/sub/r.txt", user=None)
    role_views_sub = operation == "assign-the-role"
    support = custom_role(
        acme,
        "Support",
        {"files": 0},
        rules=[(FILE, first_secret, READ), (FILE, sub_folder, READ if role_views_sub else 0)],
    )
    actor_rules = [(FILE, sub_folder, READ)]
    if actor_hides_it:
        actor_rules.append((FILE, second_secret, 0))
    saver = custom_role(acme, "Role manager", {"files": READ}, rules=actor_rules)

    def run():
        if operation == "assign-the-role":
            ceiling.assert_role_within(actor=acting_with(saver), org_id=acme.id, role=support)
        else:
            editor.apply(
                role=support,
                changes=access(entity_rules=[(FILE, sub_folder, READ)]),
                actor=acting_with(saver),
            )

    if not actor_hides_it:
        run()
        return
    with pytest.raises(PermissionEscalationError) as raised:
        run()
    assert refused_items(raised) == ([], 1)
    assert "r.txt" not in str(raised.value.detail)


@pytest.mark.django_db
def test_rows_of_a_batch_binned_at_a_binned_folders_path_are_counted_once(editor, acme):
    """"finance" was binned whole twice, each time holding a file and the saver's rule
    letting it only view. Giving every file Edit is refused on each binned folder; each
    file is decided by its own folder, so it is not counted again under the other."""
    first_finance, _ = store(acme, "finance/", "finance/a.csv")
    StorageFileSync.on_soft_delete(acme.id, "finance/", user=None)
    second_finance, _ = store(acme, "finance/", "finance/b.csv")
    StorageFileSync.on_soft_delete(acme.id, "finance/", user=None)
    saver = custom_role(
        acme,
        "Role manager",
        {"files": READ | UPDATE},
        rules=[(FILE, first_finance, READ), (FILE, second_finance, READ)],
    )
    support = custom_role(acme, "Support", {"files": READ})

    with pytest.raises(PermissionEscalationError) as raised:
        editor.apply(
            role=support,
            changes=access(give_actions_everywhere={FILE: READ | UPDATE}),
            actor=acting_with(saver),
        )

    assert refused_items(raised) == ([], 2)
    assert "finance" not in str(raised.value.detail)


@pytest.mark.django_db
def test_every_row_binned_below_a_binned_folder_is_counted_at_a_cost_that_ignores_them(
    ceiling, acme, beta
):
    """"secret/sub" was binned with its files, then "secret" with the role's rule 0 on it,
    then another "secret" with the actor's rule hiding it. Widening the role's rule to View
    gives it View on the binned "sub" and on each file in it: each is counted, and four
    times the files cost no more queries than one."""

    def widen_with_files_below(org, file_count):
        file_paths = [f"secret/sub/{number}.txt" for number in range(file_count)]
        hidden_folder, *_ = store(org, "secret/", "secret/sub/", *file_paths)
        StorageFileSync.on_soft_delete(org.id, "secret/sub/", user=None)
        StorageFileSync.on_soft_delete(org.id, "secret/", user=None)
        (other_folder,) = store(org, "secret/")
        StorageFileSync.on_soft_delete(org.id, "secret/", user=None)
        support = custom_role(org, "Support", {"files": READ}, rules=[(FILE, hidden_folder, 0)])
        saver = custom_role(org, "Role manager", {"files": READ}, rules=[(FILE, other_folder, 0)])

        def access_with(rule_mask):
            return RoleAccessSnapshot(
                default_actions={"files": READ},
                auto_grant_new_entities={},
                entity_rules={(FILE, hidden_folder.pk): rule_mask},
            )

        actor = acting_with(saver)
        with (
            CaptureQueriesContext(connection) as queries,
            pytest.raises(PermissionEscalationError) as raised,
        ):
            ceiling.assert_save_within(
                actor=actor,
                org_id=org.id,
                role=support,
                before=access_with(0),
                after=access_with(READ),
            )
        return refused_items(raised), len(queries)

    one_file, one_file_queries = widen_with_files_below(acme, 1)
    four_files, four_files_queries = widen_with_files_below(beta, 4)

    assert one_file == ([], 2)
    assert four_files == ([], 5)
    assert four_files_queries == one_file_queries


# ---- cost ----


@pytest.mark.django_db
def test_ceiling_uses_one_query_per_kind(
    ceiling, acme, refund_bot, payroll, role_org_admin, role_viewer, django_assert_num_queries
):
    tool = make_python_tool("Invoice parser", org=acme)
    (finance,) = store(acme, "finance/")
    items = [(FLOW, refund_bot), (FLOW, payroll), (PYTHON_TOOL, tool), (FILE, finance)]
    assigner = acting_with(
        custom_role(
            acme,
            "Team lead",
            {"flows": READ | EXPORT, "tools": READ, "files": READ},
            rules=[(kind, item, READ | EXPORT) for kind, item in items],
        )
    )
    support = custom_role(
        acme,
        "Support",
        {"flows": READ, "tools": READ, "files": READ},
        rules=[(kind, item, READ) for kind, item in items],
    )
    support = Role.objects.prefetch_related("permissions_set").get(pk=support.pk)
    stored = RoleAccessSnapshot(
        default_actions={"flows": READ, "tools": READ, "files": READ},
        auto_grant_new_entities={},
        entity_rules={(FILE, finance.pk): READ},
    )
    wider = RoleAccessSnapshot(
        default_actions={"flows": READ | EXPORT, "tools": READ, "files": READ},
        auto_grant_new_entities={},
        entity_rules={(FILE, finance.pk): READ | EXPORT},
    )
    org_admin = acting_with(role_org_admin)
    viewer = Role.objects.prefetch_related("permissions_set").get(pk=role_viewer.pk)

    # One per kind, and one that asks whether the assigner's own Default Actions apply
    # to new items: the role's do.
    with django_assert_num_queries(len(ENTITY_PERMISSION_KINDS) + 1):
        ceiling.assert_role_within(actor=assigner, org_id=acme.id, role=support)
    # The flows by the Default Actions, the files by the rule; no other kind is touched.
    # One more asks whether the assigner's own Default Actions apply to new flows.
    with django_assert_num_queries(3):
        ceiling.assert_save_within(
            actor=assigner, org_id=acme.id, role=support, before=stored, after=wider
        )
    # Neither side can have an own rule, so there is no item to read.
    with django_assert_num_queries(0):
        ceiling.assert_role_within(actor=org_admin, org_id=acme.id, role=viewer)
