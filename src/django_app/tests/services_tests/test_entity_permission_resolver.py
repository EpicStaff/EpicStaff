"""What a principal may do on single items: an item's own rule, else the role's Default Actions."""

import pytest
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory, force_authenticate

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions import (
    ENTITY_PERMISSION_KINDS,
    FlatEntityPermissionKind,
    kind_for,
)
from rbac.access.entity_permissions.errors import DeniedEntity, EntityPermissionDeniedError
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import (
    OrganizationUser,
    Role,
    RoleFlowEntityPermission,
    RolePermission,
    RolePythonToolEntityPermission,
    RoleSecretEntityPermission,
)
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, Secret
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tests.entity_permission_fixtures import *  # noqa: F401,F403
from tests.error_envelope import error_context, error_text
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from utils.exception_handler import custom_exception_handler

FLOW = kind_for("flow")
PYTHON_TOOL = kind_for("python_tool")
SECRET = kind_for("secret")

FLOW_RULES_TABLE = "rbac_role_flow_entity_permission"

READ, CREATE, UPDATE, DELETE, EXPORT, USE, LIST = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.EXPORT,
    Permission.USE,
    Permission.LIST,
)
# Bit 32 was an action once and is none now.
RETIRED_BIT = 32
EVERY_BIT = 255


def make_custom_role(org, name, default_actions):
    role = Role.objects.create(name=name, org=org, is_built_in=False)
    for resource_type, mask in default_actions.items():
        RolePermission.objects.create(
            role=role, resource_type=resource_type.value, permissions=int(mask)
        )
    return role


def resolver_of(role, org):
    return EntityPermissionResolver(EffectivePermissions.from_role(role), org.id)


def flow_rule(role, flow, mask):
    return RoleFlowEntityPermission.objects.create(role=role, graph=flow, permissions=int(mask))


FLAT_KINDS = [
    kind for kind in ENTITY_PERMISSION_KINDS.values() if isinstance(kind, FlatEntityPermissionKind)
]


@pytest.fixture
def support(acme):
    """The custom role "Support": on flows it may View by default."""
    return make_custom_role(acme, "Support", {ResourceType.FLOWS: READ})


@pytest.fixture
def support_resolver(support, acme):
    return resolver_of(support, acme)


# ---- an own rule, else the Default Actions ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("default_actions", "own_rule", "expected"),
    [
        (READ, None, READ),
        (READ, READ | UPDATE, 6),
        (READ | UPDATE, READ, 2),
        (READ | UPDATE, 0, 0),
        # A bit that is not an action of a flow grants nothing, wherever it is stored.
        (READ | RETIRED_BIT | LIST, None, 2),
        (READ, READ | UPDATE | RETIRED_BIT | LIST, 6),
        # Create comes from the Default Actions only.
        (READ | CREATE, None, 3),
        (READ, READ | CREATE, 2),
    ],
    ids=[
        "no-rule-gives-default-actions",
        "own-rule-replaces-default",
        "own-rule-may-be-narrower-than-default",
        "own-rule-with-no-actions",
        "stale-default-bit-never-grants",
        "stale-rule-bit-never-grants",
        "create-is-kept-from-default-actions",
        "create-is-never-granted-by-a-rule",
    ],
)
def test_mask_is_the_own_rule_else_the_default_actions(acme, default_actions, own_rule, expected):
    role = make_custom_role(acme, "Support", {ResourceType.FLOWS: default_actions})
    flow = Graph.objects.create(name="Refund bot", org=acme)
    if own_rule is not None:
        flow_rule(role, flow, own_rule)

    assert resolver_of(role, acme).mask_of(FLOW, flow) == expected


@pytest.mark.django_db
@pytest.mark.parametrize("kind", FLAT_KINDS, ids=lambda kind: kind.code)
def test_every_flat_kind_resolves_its_own_rule_and_names_the_item(acme, kind):
    role = make_custom_role(acme, "Support", {kind.resource_type: READ | DELETE})
    item = ITEM_FACTORIES[kind.code](acme, "refund_item")
    kind.rule_model.objects.create(role=role, permissions=int(READ), **{kind.link_field: item})
    resolver = resolver_of(role, acme)

    assert resolver.mask_of(kind, item) == READ
    with pytest.raises(EntityPermissionDeniedError) as error:
        resolver.assert_can(kind, [item.pk], DELETE, not_found=NotFound())
    assert error.value.context["denied_entities"] == [
        {"entity_type": kind.code, "id": item.pk, "name": "refund_item", "action": "delete"}
    ]


@pytest.mark.django_db
def test_stale_bit_never_grants_an_action_the_kind_does_not_have(acme):
    """Export is no action of a secret: neither a rule nor the Default Actions give it."""
    role = make_custom_role(acme, "Support", {ResourceType.SECRETS: READ | EXPORT})
    by_default = Secret.objects.create(name="BY_DEFAULT", value="ciphertext", org=acme)
    by_rule = Secret.objects.create(name="BY_RULE", value="ciphertext", org=acme)
    RoleSecretEntityPermission.objects.create(
        role=role, secret=by_rule, permissions=READ | EXPORT | USE
    )
    resolver = resolver_of(role, acme)

    assert resolver.mask_of(SECRET, by_default) == READ
    assert resolver.mask_of(SECRET, by_rule) == READ | USE
    assert resolver.can(SECRET, by_rule, EXPORT) is False
    assert list(resolver.accessible(SECRET, EXPORT)) == []


@pytest.mark.django_db
def test_rule_with_no_actions_hides_the_item(acme, support, support_resolver):
    hidden = Graph.objects.create(name="hidden", org=acme)
    Graph.objects.create(name="visible", org=acme)
    flow_rule(support, hidden, 0)

    names = set(support_resolver.accessible(FLOW).values_list("name", flat=True))

    assert names == {"visible"}
    assert support_resolver.can(FLOW, hidden, READ) is False


@pytest.mark.django_db
def test_other_roles_rules_do_not_apply(acme, support, support_resolver):
    finance = make_custom_role(acme, "Finance", {ResourceType.FLOWS: READ})
    widened_for_finance = Graph.objects.create(name="widened for finance", org=acme)
    hidden_from_finance = Graph.objects.create(name="hidden from finance", org=acme)
    flow_rule(finance, widened_for_finance, READ | DELETE)
    flow_rule(finance, hidden_from_finance, 0)

    assert support_resolver.mask_of(FLOW, widened_for_finance) == READ
    assert support_resolver.mask_of(FLOW, hidden_from_finance) == READ


# ---- lists ----


@pytest.mark.django_db
def test_accessible_filters_inside_the_database(
    acme, beta, support, support_resolver, django_assert_num_queries
):
    flows = [Graph.objects.create(name=f"flow {number:02d}", org=acme) for number in range(50)]
    Graph.objects.create(name="beta flow", org=beta)
    RoleFlowEntityPermission.objects.bulk_create(
        [RoleFlowEntityPermission(role=support, graph=flow, permissions=0) for flow in flows[:10]]
        + [
            RoleFlowEntityPermission(role=support, graph=flow, permissions=int(READ | UPDATE))
            for flow in flows[10:15]
        ]
    )

    with django_assert_num_queries(1) as captured:
        viewable = list(support_resolver.accessible(FLOW).order_by("name"))
    with django_assert_num_queries(1):
        editable = list(support_resolver.accessible(FLOW, UPDATE).order_by("name"))

    assert [flow.name for flow in viewable] == [f"flow {number:02d}" for number in range(10, 50)]
    assert [flow.name for flow in editable] == [f"flow {number:02d}" for number in range(10, 15)]
    assert {flow.entity_permissions_mask for flow in viewable[:5]} == {6}
    assert {flow.entity_permissions_mask for flow in viewable[5:]} == {2}
    assert FLOW_RULES_TABLE in captured.captured_queries[0]["sql"]


@pytest.mark.django_db
def test_accessible_narrows_the_callers_queryset_to_the_organization(acme, beta, support_resolver):
    Graph.objects.create(name="Refund bot", org=acme)
    Graph.objects.create(name="Billing bot", org=acme)
    Graph.objects.create(name="Refund bot of beta", org=beta)

    refund_flows = support_resolver.accessible(
        FLOW, queryset=Graph.objects.filter(name__startswith="Refund")
    )

    assert [flow.name for flow in refund_flows] == ["Refund bot"]


@pytest.mark.django_db
def test_accessible_works_as_a_subquery(acme, support, support_resolver, django_assert_num_queries):
    visible = Graph.objects.create(name="visible", org=acme)
    hidden = Graph.objects.create(name="hidden", org=acme)
    flow_rule(support, visible, READ | UPDATE)
    flow_rule(support, hidden, 0)

    with django_assert_num_queries(1):
        rules_of_visible_flows = list(
            RoleFlowEntityPermission.objects.filter(
                graph__in=support_resolver.accessible(FLOW)
            ).values_list("graph_id", flat=True)
        )

    assert rules_of_visible_flows == [visible.id]


# ---- principals without per-item rules ----


PRINCIPALS_WITHOUT_RULES = {
    "superadmin": lambda built_in_role: EffectivePermissions(is_superadmin=True, role=None),
    "built-in-role": lambda built_in_role: EffectivePermissions(
        is_superadmin=False, role=built_in_role, by_resource={"flows": int(READ | UPDATE)}
    ),
    # The system API key.
    "no-role": lambda built_in_role: EffectivePermissions(
        is_superadmin=False, role=None, by_resource={"flows": int(READ | USE | LIST)}
    ),
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("principal", "expected_mask"),
    [("superadmin", 95), ("built-in-role", 6), ("no-role", 66)],
)
def test_superadmin_and_built_in_role_touch_no_rule_table(
    acme, role_member, principal, expected_mask, django_assert_num_queries
):
    flow = Graph.objects.create(name="Refund bot", org=acme)
    # Never written for a built-in role; here to show such a row would not be read.
    flow_rule(role_member, flow, 0)
    resolver = EntityPermissionResolver(PRINCIPALS_WITHOUT_RULES[principal](role_member), acme.id)

    with django_assert_num_queries(1) as captured:
        masks = list(resolver.accessible(FLOW).values_list("entity_permissions_mask", flat=True))

    assert masks == [expected_mask]
    assert FLOW_RULES_TABLE not in captured.captured_queries[0]["sql"]


@pytest.mark.django_db
def test_principal_without_default_actions_sees_nothing(acme):
    Graph.objects.create(name="Refund bot", org=acme)
    resolver = EntityPermissionResolver(EffectivePermissions(is_superadmin=False, role=None), acme.id)

    assert list(resolver.accessible(FLOW)) == []


# ---- what is never reachable ----


@pytest.mark.django_db
def test_other_org_item_is_never_accessible(acme, beta, support, support_resolver):
    beta_flow = Graph.objects.create(name="beta flow", org=beta)
    # A rule can only be written inside one organization; even a stray one opens nothing.
    flow_rule(support, beta_flow, EVERY_BIT)

    assert list(support_resolver.accessible(FLOW)) == []
    assert support_resolver.mask_of(FLOW, beta_flow) == 0
    assert support_resolver.can(FLOW, beta_flow, READ) is False


@pytest.mark.django_db
def test_superadmin_acts_inside_the_given_organization_only(acme, beta):
    Graph.objects.create(name="acme flow", org=acme)
    Graph.objects.create(name="beta flow", org=beta)
    resolver = EntityPermissionResolver(EffectivePermissions(is_superadmin=True, role=None), acme.id)

    assert [flow.name for flow in resolver.accessible(FLOW)] == ["acme flow"]


@pytest.mark.django_db
def test_system_secret_is_never_accessible(acme):
    role = make_custom_role(acme, "Support", {ResourceType.SECRETS: READ | USE | DELETE})
    Secret.objects.create(name="ACME_KEY", value="ciphertext", org=acme)
    system_row = Secret.all_objects.create(
        name="system_storage", value="ciphertext", org=acme, system=True
    )
    RoleSecretEntityPermission.objects.create(
        role=role, secret=system_row, permissions=EVERY_BIT
    )
    resolver = resolver_of(role, acme)
    not_found = NotFound()

    assert [secret.name for secret in resolver.accessible(SECRET)] == ["ACME_KEY"]
    assert resolver.mask_of(SECRET, system_row) == 0
    with pytest.raises(NotFound) as error:
        resolver.assert_can(SECRET, [system_row.id], READ, not_found=not_found)
    assert error.value is not_found
    # Not even through a queryset that reaches every row.
    assert system_row not in resolver.accessible(SECRET, queryset=Secret.all_objects.all())


@pytest.mark.django_db
def test_binned_item_is_not_accessible_though_its_rule_stays(acme, support, support_resolver):
    flow = Graph.objects.create(name="Refund bot", org=acme)
    flow_rule(support, flow, READ | UPDATE)
    move_to_recycle_bin(flow, None)

    assert list(support_resolver.accessible(FLOW)) == []
    assert support_resolver.mask_of(FLOW, flow) == 0


@pytest.mark.django_db
def test_built_in_python_tool_is_visible_and_has_default_actions(acme, beta):
    role = make_custom_role(acme, "Support", {ResourceType.TOOLS: READ | EXPORT})
    built_in = make_python_tool("resolver test built-in", built_in=True, org=None)
    own = make_python_tool("resolver test acme tool", org=acme)
    make_python_tool("resolver test beta tool", org=beta)
    RolePythonToolEntityPermission.objects.create(
        role=role, python_code_tool=own, permissions=READ | UPDATE
    )
    resolver = resolver_of(role, acme)

    masks = dict(
        resolver.accessible(PYTHON_TOOL)
        .filter(name__startswith="resolver test")
        .values_list("name", "entity_permissions_mask")
    )

    assert masks == {"resolver test built-in": 18, "resolver test acme tool": 6}


# ---- one item ----


@pytest.mark.django_db
def test_mask_of_reads_the_annotation_else_asks_once(
    acme, support, support_resolver, django_assert_num_queries
):
    flow = Graph.objects.create(name="Refund bot", org=acme)
    flow_rule(support, flow, READ | UPDATE)
    listed_flow = support_resolver.with_actions(FLOW).get(pk=flow.pk)

    with django_assert_num_queries(0):
        assert support_resolver.mask_of(FLOW, listed_flow) == 6
    with django_assert_num_queries(1):
        assert support_resolver.mask_of(FLOW, flow) == 6


@pytest.mark.django_db
def test_can_answers_for_one_action(acme, support, support_resolver):
    flow = Graph.objects.create(name="Refund bot", org=acme)
    flow_rule(support, flow, READ | UPDATE)

    assert support_resolver.can(FLOW, flow, UPDATE) is True
    assert support_resolver.can(FLOW, flow, DELETE) is False
    assert support_resolver.can(FLOW, flow, UPDATE | DELETE) is False


# ---- assert_can ----


@pytest.mark.django_db
def test_assert_can_passes_in_one_query_when_every_item_has_the_action(
    acme, support, support_resolver, django_assert_num_queries
):
    flows = [Graph.objects.create(name=name, org=acme) for name in ("A", "B", "C")]
    for flow in flows:
        flow_rule(support, flow, READ | DELETE)

    with django_assert_num_queries(1):
        support_resolver.assert_can(
            FLOW, [flow.id for flow in flows], DELETE, not_found=NotFound()
        )


def _flow_hidden_by_a_rule(acme, beta, support):
    flow = Graph.objects.create(name="hidden", org=acme)
    flow_rule(support, flow, 0)
    return flow.id


def _flow_of_another_organization(acme, beta, support):
    return Graph.objects.create(name="beta flow", org=beta).id


def _flow_in_the_recycle_bin(acme, beta, support):
    flow = Graph.objects.create(name="binned", org=acme)
    move_to_recycle_bin(flow, None)
    return flow.id


def _flow_that_does_not_exist(acme, beta, support):
    return 999_999_999


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_hidden_id",
    [
        _flow_hidden_by_a_rule,
        _flow_of_another_organization,
        _flow_in_the_recycle_bin,
        _flow_that_does_not_exist,
    ],
)
def test_assert_can_raises_not_found_for_a_hidden_id(
    acme, beta, support, support_resolver, make_hidden_id, django_assert_num_queries
):
    """Hidden is missing: the caller's own not-found, and nothing about the other items."""
    viewable_without_delete = Graph.objects.create(name="Refund bot", org=acme)
    hidden_id = make_hidden_id(acme, beta, support)
    not_found = NotFound("No such flow.")

    with django_assert_num_queries(1), pytest.raises(NotFound) as error:
        support_resolver.assert_can(
            FLOW, [viewable_without_delete.id, hidden_id], DELETE, not_found=not_found
        )

    assert error.value is not_found
    assert not isinstance(error.value, EntityPermissionDeniedError)


@pytest.mark.django_db
def test_assert_can_lists_every_denied_item(
    acme, support, support_resolver, django_assert_num_queries
):
    flow_a = Graph.objects.create(name="A", org=acme)
    flow_b = Graph.objects.create(name="B", org=acme)
    deletable = Graph.objects.create(name="C", org=acme)
    flow_rule(support, deletable, READ | DELETE)

    with django_assert_num_queries(1), pytest.raises(EntityPermissionDeniedError) as error:
        support_resolver.assert_can(
            FLOW, [flow_b.id, deletable.id, flow_a.id], DELETE, not_found=NotFound()
        )

    assert error.value.status_code == 403
    assert error.value.context == {
        "denied_entities": [
            {"entity_type": "flow", "id": flow_b.id, "name": "B", "action": "delete"},
            {"entity_type": "flow", "id": flow_a.id, "name": "A", "action": "delete"},
        ],
        "has_hidden_denied_entities": False,
        "more_denied_count": 0,
    }
    assert str(error.value.detail) == 'You can\'t delete 2 flows: "B", "A".'


@pytest.mark.django_db
def test_assert_can_names_twenty_requested_items_and_counts_the_rest(acme, support_resolver):
    flows = [Graph.objects.create(name=f"Flow {number:02}", org=acme) for number in range(25)]
    # Asked in reverse: the refusal names the first twenty asked for.
    asked = [flow.id for flow in reversed(flows)]

    with pytest.raises(EntityPermissionDeniedError) as error:
        support_resolver.assert_can(FLOW, asked, DELETE, not_found=NotFound())

    body = error.value.context
    assert [entity["name"] for entity in body["denied_entities"]] == [
        f"Flow {number:02}" for number in range(24, 4, -1)
    ]
    assert (body["more_denied_count"], body["has_hidden_denied_entities"]) == (5, False)
    assert str(error.value.detail).endswith('"Flow 05". … and 5 more.')


# ---- assert_can_on_every: the refusal over items reached through something else ----


@pytest.mark.django_db
def test_assert_can_on_every_names_twenty_viewable_items_and_counts_the_rest(
    acme, support, support_resolver, django_assert_num_queries
):
    lacking = [Graph.objects.create(name=f"Flow {number:02}", org=acme) for number in range(23)]
    hidden = Graph.objects.create(name="Payroll", org=acme)
    flow_rule(support, hidden, 0)
    runnable = Graph.objects.create(name="Orders", org=acme)
    flow_rule(support, runnable, READ | USE)
    missing_id = 999_999
    asked = [flow.id for flow in lacking] + [hidden.id, runnable.id, missing_id]

    # The counts, then the named items.
    with django_assert_num_queries(2), pytest.raises(EntityPermissionDeniedError) as error:
        support_resolver.assert_can_on_every(FLOW, asked, USE)

    body = error.value.context
    assert [entity["name"] for entity in body["denied_entities"]] == [
        f"Flow {number:02}" for number in range(20)
    ]
    assert {entity["action"] for entity in body["denied_entities"]} == {"use"}
    # A hidden flow and an id that does not exist are both refused, and never counted.
    assert (body["more_denied_count"], body["has_hidden_denied_entities"]) == (3, True)
    assert "hidden_denied_count" not in body
    assert str(error.value.detail).endswith(
        "… and 3 more. It also affects some items you don't have access to."
    )


@pytest.mark.django_db
def test_assert_can_on_every_passes_in_one_query_when_every_item_holds_the_action(
    acme, support, support_resolver, django_assert_num_queries
):
    for name in ("A", "B"):
        flow_rule(support, Graph.objects.create(name=name, org=acme), READ | USE)

    with django_assert_num_queries(1):
        support_resolver.assert_can_on_every(FLOW, Graph.objects.filter(org=acme), USE)


@pytest.mark.django_db
def test_assert_can_on_every_leaves_rows_of_another_organization_out(acme, beta, support_resolver):
    Graph.objects.create(name="Beta flow", org=beta)

    support_resolver.assert_can_on_every(FLOW, Graph.objects.filter(org=beta), USE)


@pytest.mark.django_db
def test_assert_can_names_only_the_missing_action(acme, support, support_resolver):
    flow = Graph.objects.create(name="Refund bot", org=acme)

    with pytest.raises(EntityPermissionDeniedError) as error:
        support_resolver.assert_can(FLOW, [flow.id], READ | USE, not_found=NotFound())

    assert [denied["action"] for denied in error.value.context["denied_entities"]] == [
        "use"
    ]


@pytest.mark.django_db
def test_assert_can_names_only_actions_a_rule_on_the_item_may_hold(
    acme, support, support_resolver
):
    """Create is held for all flows, never on one: refused all the same, named for none."""
    flow = Graph.objects.create(name="Refund bot", org=acme)

    with pytest.raises(EntityPermissionDeniedError) as both_lacking:
        support_resolver.assert_can(FLOW, [flow.id], CREATE | DELETE, not_found=NotFound())
    with pytest.raises(EntityPermissionDeniedError) as create_lacking:
        support_resolver.assert_can(FLOW, [flow.id], CREATE, not_found=NotFound())

    assert both_lacking.value.context["denied_entities"] == [
        {"entity_type": "flow", "id": flow.id, "name": "Refund bot", "action": "delete"}
    ]
    assert create_lacking.value.context["denied_entities"] == []


@pytest.mark.django_db
def test_assert_can_refuses_an_action_the_kind_does_not_have(acme):
    """Export is no action of a secret and has no code to report: still a refusal."""
    role = make_custom_role(acme, "Support", {ResourceType.SECRETS: READ | EXPORT})
    secret = Secret.objects.create(name="ACME_KEY", value="ciphertext", org=acme)

    with pytest.raises(EntityPermissionDeniedError) as error:
        resolver_of(role, acme).assert_can(SECRET, [secret.id], EXPORT, not_found=NotFound())

    assert str(error.value.detail) == "You do not have permission to perform this action."
    response = custom_exception_handler(error.value, {})
    assert error_text(response.data) == "You do not have permission to perform this action."
    assert error_context(response.data)["denied_entities"] == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "as_requested",
    [lambda flow_id: [flow_id, flow_id], lambda flow_id: [str(flow_id)], lambda flow_id: []],
    ids=["duplicate-ids", "string-id", "no-ids"],
)
def test_assert_can_accepts_ids_as_requests_send_them(acme, support_resolver, as_requested):
    flow = Graph.objects.create(name="Refund bot", org=acme)

    support_resolver.assert_can(FLOW, as_requested(flow.id), READ, not_found=NotFound())


@pytest.mark.django_db
@pytest.mark.parametrize(
    "as_requested",
    [lambda flow_id: [flow_id, flow_id], lambda flow_id: [str(flow_id), flow_id]],
    ids=["duplicate-ids", "string-and-number"],
)
def test_assert_can_names_an_item_once_however_its_id_is_written(
    acme, support_resolver, as_requested
):
    flow = Graph.objects.create(name="Refund bot", org=acme)

    with pytest.raises(EntityPermissionDeniedError) as error:
        support_resolver.assert_can(FLOW, as_requested(flow.id), DELETE, not_found=NotFound())

    assert error.value.context["denied_entities"] == [
        {"entity_type": "flow", "id": flow.id, "name": "Refund bot", "action": "delete"}
    ]


ARABIC_INDIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")

# Each is built from the id of a flow the caller may view, so reading it leniently
# would answer for that flow instead of refusing.
MALFORMED_IDS = {
    "words": lambda flow_id: "abc",
    "empty-text": lambda flow_id: "",
    "sql": lambda flow_id: f"{flow_id}; DROP TABLE",
    "none": lambda flow_id: None,
    "fraction": lambda flow_id: flow_id + 0.5,
    "whole-float": lambda flow_id: float(flow_id),
    "true": lambda flow_id: True,
    "negative": lambda flow_id: -1,
    "negative-text": lambda flow_id: f"-{flow_id}",
    "signed-text": lambda flow_id: f"+{flow_id}",
    "padded-text": lambda flow_id: f" {flow_id}",
    "decimal-text": lambda flow_id: f"{flow_id}.0",
    "other-script-digits": lambda flow_id: str(flow_id).translate(ARABIC_INDIC_DIGITS),
    "beyond-the-key-column": lambda flow_id: 10**30,
    "beyond-the-key-column-text": lambda flow_id: "9" * 30,
    "longer-than-python-reads": lambda flow_id: "9" * 5000,
}


@pytest.mark.django_db
@pytest.mark.parametrize("malformed", MALFORMED_IDS)
def test_assert_can_answers_a_malformed_id_as_not_found(
    acme, support_resolver, malformed, django_assert_num_queries
):
    """An id that is not written as one names no item: never another item, never a server error."""
    flow = Graph.objects.create(name="Refund bot", org=acme)
    not_found = NotFound("No such flow.")

    with django_assert_num_queries(0), pytest.raises(NotFound) as error:
        support_resolver.assert_can(
            FLOW, [flow.id, MALFORMED_IDS[malformed](flow.id)], READ, not_found=not_found
        )

    assert error.value is not_found


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("entity_id", "queries"),
    [(2**31 - 1, 1), (2**31, 0), (str(2**31 - 1), 1), (str(2**31), 0)],
    ids=["largest-key", "one-past-it", "largest-key-as-text", "one-past-it-as-text"],
)
def test_assert_can_asks_the_database_only_for_ids_its_key_column_can_hold(
    acme, entity_id, queries, django_assert_num_queries
):
    """A knowledge source has a 32-bit key; a flow's is wider, so the limit is the kind's own."""
    role = make_custom_role(acme, "Support", {ResourceType.KNOWLEDGE_SOURCES: READ})
    resolver = resolver_of(role, acme)
    not_found = NotFound()

    with django_assert_num_queries(queries), pytest.raises(NotFound) as error:
        resolver.assert_can(kind_for("knowledge_source"), [entity_id], READ, not_found=not_found)

    assert error.value is not_found


# ---- the 403 ----


def test_denial_is_rendered_with_the_denied_entities():
    denied = DeniedEntity(entity_type="flow", id=7, name="Refund bot", action="update")

    response = custom_exception_handler(EntityPermissionDeniedError(denied=[denied]), {})

    assert response.status_code == 403
    assert response.data == {
        "type": "client_error",
        "errors": [
            {
                "code": "entity_permission_denied",
                "detail": 'You can\'t edit the flow "Refund bot": your role does not have Edit on it.',
                "attr": None,
                "context": {
                    "denied_entities": [
                        {"entity_type": "flow", "id": 7, "name": "Refund bot", "action": "update"}
                    ],
                    "has_hidden_denied_entities": False,
                    "more_denied_count": 0,
                },
            }
        ],
    }


def _denied(entity_type, name, action):
    return DeniedEntity(entity_type=entity_type, id=1, name=name, action=action)


@pytest.mark.parametrize(
    ("denied", "expected"),
    [
        (
            [_denied("flow", name, "delete") for name in ("A", "B", "C")],
            'You can\'t delete 3 flows: "A", "B", "C".',
        ),
        (
            [_denied("python_tool", "Fetch page", "export")],
            'You can\'t export the python tool "Fetch page": '
            "your role does not have Export on it.",
        ),
        (
            [
                _denied("flow", "A", "read"),
                _denied("secret", "KEY", "use"),
                _denied("flow", "B", "read"),
            ],
            'You can\'t view 2 flows: "A", "B". '
            'You can\'t use the secret "KEY": your role does not have Use on it.',
        ),
    ],
    ids=["several-items", "two-word-kind", "several-kinds"],
)
def test_denial_says_which_items_and_which_action(denied, expected):
    error = EntityPermissionDeniedError(denied=denied)

    assert str(error.detail) == expected
    assert error.context["has_hidden_denied_entities"] is False


@pytest.mark.parametrize(
    ("denied", "named", "expected"),
    [
        (
            [_denied("flow", "A", "use")],
            ["A"],
            'You can\'t use the flow "A": your role does not have Use on it. '
            "It also affects some items you don't have access to.",
        ),
        ([], [], "You can't do this: it affects some items you don't have access to."),
    ],
    ids=["with-a-named-item", "nothing-named"],
)
def test_denial_over_hidden_items_says_some_and_never_how_many(denied, named, expected):
    """The refusal also affects items the caller can't view: it tells that some are
    affected, never how many, and names none of them."""
    error = EntityPermissionDeniedError(denied=denied, has_hidden_denied_entities=True)

    assert str(error.detail) == expected
    assert error.context["has_hidden_denied_entities"] is True
    assert "hidden_denied_count" not in error.context
    assert [entity["name"] for entity in error.context["denied_entities"]] == named


@pytest.mark.parametrize(
    ("named_items", "hidden_items", "expected_counts"),
    [(20, 0, (0, False)), (21, 0, (1, False)), (20, 2, (0, True)), (19, 2, (0, True))],
    ids=["at-the-limit", "one-past", "hidden-past-the-limit", "hidden-across-the-limit"],
)
def test_denial_names_at_most_twenty_items_and_tells_of_hidden_ones_as_hidden(
    named_items, hidden_items, expected_counts
):
    # Each viewable item is refused two actions: an item counts once, however many.
    denied = [
        DeniedEntity(entity_type="flow", id=number, name=f"Flow {number}", action=action)
        for number in range(named_items)
        for action in ("update", "delete")
    ] + [
        DeniedEntity(entity_type="agent", id=None, name=f"Agent {number}", action="read")
        for number in range(hidden_items)
    ]

    body = EntityPermissionDeniedError(denied=denied).context

    assert len({(entity["entity_type"], entity["name"]) for entity in body["denied_entities"]}) == min(
        named_items + hidden_items, 20
    )
    assert (body["more_denied_count"], body["has_hidden_denied_entities"]) == expected_counts


def test_denial_counts_two_hidden_items_of_one_name_as_two():
    # 19 viewable flows, then two hidden secrets both named "API key", each refused View
    # and Use: 21 items, so the second secret is left out, and told of as hidden.
    denied = [
        DeniedEntity(entity_type="flow", id=number, name=f"Flow {number}", action="update")
        for number in range(19)
    ] + [
        DeniedEntity(entity_type="secret", id=None, name="API key", action=action)
        for _ in range(2)
        for action in ("read", "use")
    ]

    body = EntityPermissionDeniedError(denied=denied).context

    assert [entity["action"] for entity in body["denied_entities"][19:]] == ["read", "use"]
    assert (body["more_denied_count"], body["has_hidden_denied_entities"]) == (0, True)


# ---- action codes ----


@pytest.mark.parametrize(
    ("kind", "mask", "expected"),
    [
        (FLOW, EVERY_BIT, ["read", "update", "delete", "export", "use"]),
        (FLOW, CREATE | USE | READ, ["read", "use"]),
        (SECRET, EVERY_BIT, ["read", "update", "delete", "use"]),
        (PYTHON_TOOL, READ | USE, ["read"]),
        (FLOW, 0, []),
    ],
    ids=["flow-every-bit", "flow-create-is-no-item-action", "secret", "tool-has-no-use", "nothing"],
)
def test_actions_allowed_are_the_kinds_actions_in_catalog_order(kind, mask, expected):
    resolver = EntityPermissionResolver(EffectivePermissions(is_superadmin=True, role=None), 1)

    assert resolver.actions_allowed(kind, int(mask)) == expected


# ---- building a resolver ----


@pytest.mark.django_db
def test_for_user_resolves_the_users_role_in_the_organization(acme, custom_role_user):
    user = custom_role_user(acme, "support@example.com", {ResourceType.FLOWS: READ})
    flow = Graph.objects.create(name="Refund bot", org=acme)
    flow_rule(OrganizationUser.objects.get(user=user).role, flow, READ | UPDATE)

    assert EntityPermissionResolver.for_user(user, acme.id).mask_of(FLOW, flow) == 6


@pytest.mark.django_db
def test_for_request_resolves_the_caller_once_per_request(
    acme, custom_role_user, django_assert_num_queries
):
    user = custom_role_user(acme, "support@example.com", {ResourceType.FLOWS: READ})
    flow = Graph.objects.create(name="Refund bot", org=acme)
    http_request = APIRequestFactory().get("/", HTTP_X_ORGANIZATION_ID=str(acme.id))
    force_authenticate(http_request, user=user)
    request = Request(http_request)

    resolver = EntityPermissionResolver.for_request(request)

    assert resolver.mask_of(FLOW, flow) == READ
    with django_assert_num_queries(0):
        assert EntityPermissionResolver.for_request(request) is resolver
