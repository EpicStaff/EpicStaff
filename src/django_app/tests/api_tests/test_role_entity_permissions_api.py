"""The role editor's API for per-item rules: a dry run of a save, the items of one kind, the file tree."""

from datetime import datetime
from datetime import timezone as dt_timezone

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework import status
from rest_framework.test import APIClient

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import (
    Organization,
    OrganizationUser,
    RoleFileEntityPermission,
    RoleFlowEntityPermission,
    RolePermission,
)
from rbac.models.enums import Permission
from tables.models import Graph, PythonCode, Secret, StorageFile
from tools.models import PythonCodeTool
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.restore_service import RestoreService
from tables.services.storage_service.db_sync import StorageFileSync
from tests.entity_permission_fixtures import *  # noqa: F401,F403
from tests.error_envelope import attr_details, error_codes, error_context
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE, EXPORT, USE = (
    int(Permission.READ),
    int(Permission.CREATE),
    int(Permission.UPDATE),
    int(Permission.DELETE),
    int(Permission.EXPORT),
    int(Permission.USE),
)


def role_url(role):
    return f"/api/admin/roles/{role.id}/"


def items_url(role):
    return f"/api/admin/roles/{role.id}/entity-permissions/"


def files_url(role):
    return f"/api/admin/roles/{role.id}/entity-permissions/files/"


def rows_by_name(response):
    return {row["name"]: row for row in response.json()["results"]}


def summary_of(response):
    """The response's `own_rule_summary`, with action counts of 0 left out of the two maps."""
    summary = response.json()["own_rule_summary"]
    return {
        **summary,
        "rules_with_action": {code: count for code, count in summary["rules_with_action"].items() if count},
        "rules_without_action": {
            code: count for code, count in summary["rules_without_action"].items() if count
        },
    }


def actions_on(role, entity_kind, item):
    """What the role can do on the item, as every access check answers it."""
    resolver = EntityPermissionResolver(EffectivePermissions.from_role(role), role.org_id)
    return resolver.mask_of(kind_for(entity_kind), item)


@pytest.fixture
def support(acme):
    """The custom role being edited: View and Export on every flow by default."""
    return make_role(acme, "Support", flows=READ | EXPORT, files=READ)


@pytest.fixture
def limited_role(acme):
    """The custom role of an admin who reads roles and holds View and Edit on flows."""
    return make_role(
        acme, "Limited admin", roles=READ | UPDATE, flows=READ | UPDATE, files=READ | CREATE
    )


@pytest.fixture
def limited_admin_client(client_as, django_user_model, acme, limited_role):
    user = django_user_model.objects.create_user(
        email="limited-admin@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=limited_role)
    return client_as(user)


# ---- dry run of a save ----


@pytest.mark.django_db
def test_dry_run_returns_summary_and_changes_nothing(admin_client, support, acme):
    Graph.objects.create(name="Refund bot", org=acme)
    Graph.objects.create(name="Billing bot", org=acme)

    response = admin_client.patch(
        f"{role_url(support)}?dry_run=true",
        {
            "name": "Renamed",
            "permissions": [
                {"resource_type": "flows", "actions": ["read"]},
                {"resource_type": "files", "actions": ["read"]},
            ],
            "keep_existing_item_actions": True,
        },
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    body = response.json()
    assert body["changed"] is True
    assert body["summary"][0] == "Default Actions for flows: − Export"
    # The existing flows keep Export: no item is counted as losing it.
    assert [line for line in body["summary"] if " will be " in line] == []
    support.refresh_from_db()
    assert support.name == "Support"
    stored = dict(
        RolePermission.objects.filter(role=support).values_list("resource_type", "permissions")
    )
    assert stored == {"flows": READ | EXPORT, "files": READ}


@pytest.mark.django_db
def test_saving_only_the_default_actions_leaves_every_existing_flow_as_it_was(admin_client, support, acme):
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)
    give_rule(support, billing_bot, READ | UPDATE | EXPORT)

    response = admin_client.patch(
        role_url(support),
        {
            "permissions": [
                {"resource_type": "flows", "actions": ["read"]},
                {"resource_type": "files", "actions": ["read"]},
            ],
            "keep_existing_item_actions": True,
        },
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert RolePermission.objects.get(role=support, resource_type="flows").permissions == READ
    assert actions_on(support, "flow", refund_bot) == READ | EXPORT
    assert actions_on(support, "flow", billing_bot) == READ | UPDATE | EXPORT


FLAG_NEEDED = (
    "Removing a Default Action needs keep_existing_item_actions: true keeps the action on "
    "existing items, false removes it from them too."
)


@pytest.mark.django_db
def test_removing_a_default_action_without_the_flag_is_400_and_saves_nothing(admin_client, support, acme):
    """A script written for an earlier release takes Export away through `permissions` alone:
    refused, rather than leaving every existing flow with Export."""
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)

    response = admin_client.patch(
        role_url(support),
        {
            "permissions": [
                {"resource_type": "flows", "actions": ["read"]},
                {"resource_type": "files", "actions": ["read"]},
            ]
        },
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert attr_details(response.json()) == [{"attr": "permissions.flows", "detail": FLAG_NEEDED}]
    assert RolePermission.objects.get(role=support, resource_type="flows").permissions == READ | EXPORT
    assert not RoleFlowEntityPermission.objects.filter(role=support).exists()
    assert actions_on(support, "flow", refund_bot) == READ | EXPORT


@pytest.mark.django_db
def test_removing_a_default_action_with_the_flag_false_removes_it_from_every_flow(
    limited_admin_client, limited_role, support, acme
):
    """Export leaves a flow without a rule, a flow with one, a flow hidden from the limited
    admin and a flow in the recycle bin, which lacks it once restored."""
    plain, with_rule, hidden, binned = (
        Graph.objects.create(name=name, org=acme)
        for name in ("Refund bot", "Billing bot", "Secret bot", "Binned bot")
    )
    give_rule(support, with_rule, READ | UPDATE | EXPORT)
    give_rule(limited_role, hidden, 0)
    move_to_recycle_bin(binned, None)

    response = limited_admin_client.patch(
        role_url(support),
        {
            "permissions": [
                {"resource_type": "flows", "actions": ["read"]},
                {"resource_type": "files", "actions": ["read"]},
            ],
            "keep_existing_item_actions": False,
        },
        format="json",
    )
    RestoreService.restore(Graph.all_objects.get(pk=binned.pk))

    assert response.status_code == status.HTTP_200_OK, response.content
    assert RolePermission.objects.get(role=support, resource_type="flows").permissions == READ
    assert [actions_on(support, "flow", flow) for flow in (plain, with_rule, hidden, binned)] == [
        READ,
        READ | UPDATE,
        READ,
        READ,
    ]


@pytest.fixture
def night_shift_with_items(acme):
    """A role with Default Actions on flows, tools and roles, and one flow, one python tool and
    one MCP tool stored."""
    Graph.objects.create(name="Refund bot", org=acme)
    ITEM_FACTORIES["python_tool"](acme, "Invoice parser")
    ITEM_FACTORIES["mcp_tool"](acme, "Mail sender")
    return make_role(acme, "Night shift", flows=READ | UPDATE | EXPORT, tools=READ | UPDATE, roles=READ | UPDATE)


ACTION_BITS = {"read": READ, "update": UPDATE, "delete": DELETE, "export": EXPORT}


def removing_edit_everywhere(*entity_kinds):
    return [{"entity_kind": entity_kind, "actions": ["update"]} for entity_kind in entity_kinds]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("changed_type", "actions_after", "extra", "accepted"),
    [
        ("flows", ["read", "update"], {}, False),
        ("flows", ["read", "update", "delete", "export"], {}, True),
        # Roles have no per-item rules: there is no existing item to decide for.
        ("roles", ["read"], {}, True),
        ("flows", ["read", "export"], {"remove_actions_everywhere": removing_edit_everywhere("flow")}, True),
        (
            "tools",
            ["read"],
            {"remove_actions_everywhere": removing_edit_everywhere("python_tool", "mcp_tool")},
            True,
        ),
        # Tools are two kinds: Edit stays on every MCP tool, so the flag is still needed.
        ("tools", ["read"], {"remove_actions_everywhere": removing_edit_everywhere("python_tool")}, False),
    ],
    ids=[
        "flows-lose-an-action",
        "flows-gain-an-action",
        "type-without-item-rules-loses-an-action",
        "removed-everywhere-too",
        "removed-everywhere-for-both-tool-kinds",
        "removed-everywhere-for-one-tool-kind-only",
    ],
)
def test_the_flag_is_needed_only_when_an_action_leaves_a_type_with_items_and_stays_on_some(
    admin_client, night_shift_with_items, changed_type, actions_after, extra, accepted
):
    night_shift = night_shift_with_items
    before = {"flows": ["read", "update", "export"], "tools": ["read", "update"], "roles": ["read", "update"]}
    permissions = {**before, changed_type: actions_after}
    stored_before = dict(
        RolePermission.objects.filter(role=night_shift).values_list("resource_type", "permissions")
    )

    response = admin_client.patch(
        role_url(night_shift),
        {
            "permissions": [
                {"resource_type": resource_type, "actions": actions}
                for resource_type, actions in permissions.items()
            ],
            **extra,
        },
        format="json",
    )

    stored = dict(RolePermission.objects.filter(role=night_shift).values_list("resource_type", "permissions"))
    if accepted:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert stored[changed_type] == sum(ACTION_BITS[action] for action in actions_after)
    else:
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert [error["attr"] for error in response.json()["errors"]] == [f"permissions.{changed_type}"]
        assert stored == stored_before


@pytest.mark.django_db
def test_giving_actions_everywhere_reaches_every_flow(admin_client, support, acme):
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)
    hidden_bot = Graph.objects.create(name="Hidden bot", org=acme)
    give_rule(support, billing_bot, READ)
    give_rule(support, hidden_bot, 0)

    response = admin_client.patch(
        role_url(support),
        {"give_actions_everywhere": [{"entity_kind": "flow", "actions": ["read", "update"]}]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert actions_on(support, "flow", refund_bot) == READ | UPDATE | EXPORT
    assert actions_on(support, "flow", billing_bot) == READ | UPDATE
    assert actions_on(support, "flow", hidden_bot) == READ | UPDATE
    # Only the items: the Default Actions, which new flows get, stay as they were.
    assert RolePermission.objects.get(role=support, resource_type="flows").permissions == READ | EXPORT


@pytest.mark.django_db
@pytest.mark.parametrize("payroll_rule", [None, 0], ids=["every-flow-holds-view", "a-flow-holds-nothing"])
def test_giving_actions_everywhere_without_view_is_400_whatever_the_flows_hold(
    admin_client, support, acme, payroll_rule
):
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    payroll_bot = Graph.objects.create(name="Payroll bot", org=acme)
    if payroll_rule is not None:
        give_rule(support, payroll_bot, payroll_rule)

    response = admin_client.patch(
        role_url(support),
        {"give_actions_everywhere": [{"entity_kind": "flow", "actions": ["update"]}]},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    # On the key, or on its one entry: the request alone is refused, never an item.
    assert [error["attr"].split(".")[0] for error in response.json()["errors"]] == [
        "give_actions_everywhere"
    ]
    assert actions_on(support, "flow", refund_bot) == READ | EXPORT
    assert actions_on(support, "flow", payroll_bot) == (READ | EXPORT if payroll_rule is None else 0)


@pytest.mark.django_db
def test_giving_create_alone_everywhere_on_files_reaches_folders_only(admin_client, support, acme):
    inbox, hr, plan, top = store(acme, "inbox/", "hr/", "hr/plan.csv", "top.csv")

    response = admin_client.patch(
        role_url(support),
        {"give_actions_everywhere": [{"entity_kind": "file", "actions": ["create"]}]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert [actions_on(support, "file", item) for item in (inbox, hr, plan, top)] == [
        READ | CREATE,
        READ | CREATE,
        READ,
        READ,
    ]


@pytest.mark.django_db
def test_dry_run_of_a_rename_alone_reports_a_change(admin_client, support):
    response = admin_client.patch(
        f"{role_url(support)}?dry_run=true", {"name": "Renamed"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json() == {"changed": True, "summary": []}
    support.refresh_from_db()
    assert support.name == "Support"


@pytest.mark.django_db
def test_refused_dry_run_answers_like_a_real_save(admin_client, support):
    edit_without_view = {"permissions": [{"resource_type": "flows", "actions": ["update"]}]}

    dry_run = admin_client.patch(f"{role_url(support)}?dry_run=true", edit_without_view, format="json")
    real = admin_client.patch(role_url(support), edit_without_view, format="json")

    assert dry_run.status_code == real.status_code == status.HTTP_400_BAD_REQUEST
    assert dry_run.json() == real.json()


# ---- the items of one kind ----


@pytest.mark.django_db
def test_list_flows_of_a_role_shows_actions_and_source(admin_client, support, acme):
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    RoleFlowEntityPermission.objects.create(role=support, graph=refund_bot, permissions=READ | UPDATE)

    response = admin_client.get(items_url(support), {"entity_kind": "flow"})

    assert response.status_code == status.HTTP_200_OK, response.content
    body = response.json()
    assert body["count"] == 2
    every_flow_action = ["read", "update", "delete", "export", "use"]
    assert body["results"] == [
        {
            "entity_id": refund_bot.id,
            "name": "Refund bot",
            "actions": ["read", "update"],
            "source": "own",
            "editable_actions": every_flow_action,
        },
        {
            "entity_id": billing_bot.id,
            "name": "Billing bot",
            "actions": ["read", "export"],
            "source": "default_actions",
            "editable_actions": every_flow_action,
        },
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "default_actions",
    [READ | EXPORT, READ | CREATE | EXPORT],
    ids=["same-actions", "create-is-type-level"],
)
def test_a_rule_equal_to_the_default_actions_is_not_own(admin_client, acme, default_actions):
    night_shift = make_role(acme, "Night shift", flows=default_actions)
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    # A rule a save naming only other flows left in place: the same actions as the Default Actions.
    RoleFlowEntityPermission.objects.create(role=night_shift, graph=refund_bot, permissions=READ | EXPORT)

    response = admin_client.get(items_url(night_shift), {"entity_kind": "flow"})

    assert response.status_code == status.HTTP_200_OK, response.content
    [row] = response.json()["results"]
    assert (row["actions"], row["source"]) == (["read", "export"], "default_actions")


@pytest.fixture
def support_flows(acme, limited_role, support):
    """Flows of Support (Default Actions View and Export): two whose actions differ, one whose rule
    equals the Default Actions, one without a rule, and one that differs but is hidden from the
    limited admin."""
    refund, payroll, billing, _old, secret = (
        Graph.objects.create(name=name, org=acme)
        for name in ("Refund bot", "Payroll bot", "Billing bot", "Old bot", "Secret bot")
    )
    for flow, mask in ((refund, READ | UPDATE), (payroll, 0), (billing, READ | EXPORT), (secret, READ | DELETE)):
        RoleFlowEntityPermission.objects.create(role=support, graph=flow, permissions=mask)
    RoleFlowEntityPermission.objects.create(role=limited_role, graph=secret, permissions=0)


@pytest.mark.django_db
def test_own_rule_summary_counts_the_viewable_flows_that_differ(limited_admin_client, support, support_flows):
    response = limited_admin_client.get(items_url(support), {"entity_kind": "flow"})

    assert response.status_code == status.HTTP_200_OK, response.content
    # Refund bot (View, Edit) and Payroll bot (nothing); Secret bot is hidden from the caller.
    assert summary_of(response) == {
        "rules": 2,
        "rules_with_action": {"read": 1, "update": 1},
        "rules_without_action": {"read": 1, "update": 1, "delete": 2, "export": 2, "use": 2},
        "has_items_without_rule": True,
    }


@pytest.mark.django_db
def test_own_rule_summary_describes_the_whole_kind_on_the_first_page_only(
    limited_admin_client, support, support_flows
):
    def body_for(**query):
        response = limited_admin_client.get(items_url(support), {"entity_kind": "flow", **query})
        assert response.status_code == status.HTTP_200_OK, response.content
        return response.json()

    first_page = body_for(page_size=1)
    second_page = body_for(page_size=1, page=2)
    no_match = body_for(search="nothing like this")

    assert first_page["own_rule_summary"]["rules"] == 2
    # Whatever the search: the first page of no match describes the same kind.
    assert no_match["own_rule_summary"] == first_page["own_rule_summary"]
    # A later page leaves it out: it would be read again for each page scrolled.
    assert len(second_page["results"]) == 1
    assert second_page["own_rule_summary"] is None


@pytest.mark.django_db
def test_list_searches_by_name_and_pages(admin_client, support, acme):
    for number in range(3):
        Graph.objects.create(name=f"Refund bot {number}", org=acme)
    Graph.objects.create(name="Billing bot", org=acme)

    response = admin_client.get(
        items_url(support), {"entity_kind": "flow", "search": "refund", "page_size": 2, "page": 2}
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    body = response.json()
    assert body["count"] == 3
    # Newest first: "Refund bot 2", "Refund bot 1" fill page 1.
    assert [row["name"] for row in body["results"]] == ["Refund bot 0"]


@pytest.mark.django_db
def test_list_omits_items_the_caller_cannot_view(limited_admin_client, limited_role, support, acme):
    Graph.objects.create(name="Billing bot", org=acme)
    secret_bot = Graph.objects.create(name="Secret bot", org=acme)
    RoleFlowEntityPermission.objects.create(role=limited_role, graph=secret_bot, permissions=0)
    # The edited role holds a rule there: still nothing about the item may reach the caller.
    RoleFlowEntityPermission.objects.create(role=support, graph=secret_bot, permissions=READ)

    response = limited_admin_client.get(items_url(support), {"entity_kind": "flow"})

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["count"] == 1
    assert list(rows_by_name(response)) == ["Billing bot"]
    assert "Secret bot" not in response.content.decode()


@pytest.mark.django_db
def test_list_omits_binned_items_and_built_in_tools(admin_client, support, acme, beta):
    binned = Graph.objects.create(name="Binned bot", org=acme)
    move_to_recycle_bin(binned, None)
    Graph.objects.create(name="Beta bot", org=beta)
    Graph.objects.create(name="Refund bot", org=acme)

    def python_tool(name, **fields):
        code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main", global_kwargs={})
        return PythonCodeTool.objects.create(name=name, description="", python_code=code, **fields)

    python_tool("Shared built-in", built_in=True, org=None)
    python_tool("Refund lookup", org=acme)

    flows = admin_client.get(items_url(support), {"entity_kind": "flow"})
    tools = admin_client.get(items_url(support), {"entity_kind": "python_tool"})

    assert list(rows_by_name(flows)) == ["Refund bot"]
    assert list(rows_by_name(tools)) == ["Refund lookup"]


VIEW_EDIT_DELETE_EXPORT = ["read", "update", "delete", "export"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("entity_kind", "resource_type", "own_rule", "own_actions", "actions_of_the_kind"),
    [
        ("agent", "agents", READ | UPDATE, ["read", "update"], VIEW_EDIT_DELETE_EXPORT),
        ("mcp_tool", "tools", READ | DELETE, ["read", "delete"], VIEW_EDIT_DELETE_EXPORT),
        (
            "knowledge_source",
            "knowledge_sources",
            READ | EXPORT,
            ["read", "export"],
            VIEW_EDIT_DELETE_EXPORT,
        ),
        # A secret has its own actions: View, Edit (change its value), Delete and Use.
        ("secret", "secrets", READ | USE, ["read", "use"], ["read", "update", "delete", "use"]),
    ],
)
def test_list_returns_the_items_of_every_other_kind(
    admin_client, acme, beta, entity_kind, resource_type, own_rule, own_actions, actions_of_the_kind
):
    """The role "Night shift" views the items of the kind by default and has one own rule."""
    kind = kind_for(entity_kind)
    night_shift = make_role(acme, "Night shift", **{resource_type: READ})
    by_default = ITEM_FACTORIES[entity_kind](acme, "Alpha")
    with_a_rule = ITEM_FACTORIES[entity_kind](acme, "Bravo")
    ITEM_FACTORIES[entity_kind](beta, "Charlie of Beta")
    kind.rule_model.objects.create(
        role=night_shift, permissions=own_rule, **{kind.link_field: with_a_rule}
    )

    response = admin_client.get(items_url(night_shift), {"entity_kind": entity_kind})

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["results"] == [
        {
            "entity_id": with_a_rule.pk,
            "name": "Bravo",
            "actions": own_actions,
            "source": "own",
            "editable_actions": actions_of_the_kind,
        },
        {
            "entity_id": by_default.pk,
            "name": "Alpha",
            "actions": ["read"],
            "source": "default_actions",
            "editable_actions": actions_of_the_kind,
        },
    ]


@pytest.mark.django_db
def test_list_omits_a_secret_the_platform_keeps_internal(admin_client, acme):
    night_shift = make_role(acme, "Night shift", secrets=READ)
    Secret.all_objects.create(name="system_storage", value="ciphertext", org=acme, system=True)
    Secret.objects.create(name="STRIPE_KEY", value="ciphertext", org=acme)

    response = admin_client.get(items_url(night_shift), {"entity_kind": "secret"})

    assert list(rows_by_name(response)) == ["STRIPE_KEY"]


@pytest.mark.django_db
def test_built_in_role_lists_default_actions_in_the_named_organization(
    admin_client, role_member, acme
):
    Graph.objects.create(name="Refund bot", org=acme)

    response = admin_client.get(items_url(role_member), {"entity_kind": "flow", "org_id": acme.id})

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["results"] == [
        {
            "entity_id": Graph.objects.get(name="Refund bot").id,
            "name": "Refund bot",
            "actions": ["read", "update", "use"],
            "source": "default_actions",
            # A built-in role cannot hold own rules.
            "editable_actions": [],
        }
    ]


@pytest.mark.django_db
def test_built_in_role_needs_an_organization(admin_client, role_member):
    response = admin_client.get(items_url(role_member), {"entity_kind": "flow"})

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert [error["attr"] for error in response.json()["errors"]] == ["org_id"]


@pytest.mark.django_db
def test_built_in_role_in_an_organization_the_caller_cannot_read_is_404(
    admin_client, role_member, beta
):
    response = admin_client.get(items_url(role_member), {"entity_kind": "flow", "org_id": beta.id})

    assert response.status_code == status.HTTP_404_NOT_FOUND, response.content


@pytest.mark.django_db
def test_user_api_key_lists_a_built_in_role_in_its_own_organization_only(
    issue_api_key, admin_acme, role_member, role_org_admin, acme, beta
):
    OrganizationUser.objects.create(user=admin_acme, org=beta, role=role_org_admin)
    Graph.objects.create(name="Acme bot", org=acme)
    Graph.objects.create(name="Beta bot", org=beta)
    raw_key, _ = issue_api_key(user=admin_acme, org=acme)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)

    response = client.get(items_url(role_member), {"entity_kind": "flow", "org_id": beta.id})

    assert response.status_code == status.HTTP_200_OK, response.content
    assert list(rows_by_name(response)) == ["Acme bot"]


# ---- the file tree ----


@pytest.mark.django_db
def test_file_tree_reports_inherited_from(admin_client, support, acme):
    finance, _report = store(acme, "finance/", "finance/a.csv")
    RoleFileEntityPermission.objects.create(
        role=support, storage_file=finance, permissions=READ | UPDATE | CREATE
    )

    root = admin_client.get(files_url(support))
    inside = admin_client.get(files_url(support), {"parent_path": "finance/"})

    assert root.status_code == inside.status_code == status.HTTP_200_OK, root.content
    assert root.json()["results"] == [
        {
            "entity_id": finance.id,
            "path": "finance/",
            "name": "finance",
            "item_type": "folder",
            "actions": ["create", "read", "update"],
            "source": "own",
            "inherited_from": None,
            "items_inside_differ": False,
            "own_rules_inside": 0,
            "editable_actions": ["create", "read", "update", "delete", "export"],
        }
    ]
    assert inside.json()["results"] == [
        {
            "entity_id": StorageFile.objects.get(path="finance/a.csv").id,
            "path": "finance/a.csv",
            "name": "a.csv",
            "item_type": "file",
            # A file never holds Create: it is asked of the folder.
            "actions": ["read", "update"],
            "source": "inherited",
            "inherited_from": "finance/",
            "items_inside_differ": False,
            "own_rules_inside": 0,
            "editable_actions": ["read", "update", "delete", "export"],
        }
    ]


@pytest.mark.django_db
def test_file_tree_marks_folders_whose_items_differ(admin_client, support, acme):
    _same, _differ, _equal, _plain, odd, even, _top = store(
        acme, "same/", "differ/", "equal/", "same/a.csv", "differ/deep/b.csv", "equal/c.csv", "top.csv"
    )
    RoleFileEntityPermission.objects.create(role=support, storage_file=odd, permissions=READ | EXPORT)
    # The same actions the folder passes on: an own rule, and still nothing differs.
    RoleFileEntityPermission.objects.create(role=support, storage_file=even, permissions=READ)

    response = admin_client.get(files_url(support), {"parent_path": ""})

    assert response.status_code == status.HTTP_200_OK, response.content
    differ = {row["path"]: row["items_inside_differ"] for row in response.json()["results"]}
    assert differ == {"differ/": True, "equal/": False, "same/": False, "top.csv": False}
    sources = {row["path"]: row["source"] for row in response.json()["results"]}
    assert set(sources.values()) == {"default_actions"}


@pytest.mark.django_db
def test_folder_marker_ignores_rules_on_items_the_caller_cannot_view(
    limited_admin_client, limited_role, support, acme
):
    _differ, hidden = store(acme, "differ/", "differ/deep/b.csv")
    RoleFileEntityPermission.objects.create(role=limited_role, storage_file=hidden, permissions=0)
    RoleFileEntityPermission.objects.create(role=support, storage_file=hidden, permissions=READ | EXPORT)

    response = limited_admin_client.get(files_url(support))

    assert response.status_code == status.HTTP_200_OK, response.content
    assert [(row["path"], row["items_inside_differ"]) for row in response.json()["results"]] == [
        ("differ/", False)
    ]


@pytest.mark.django_db
def test_file_tree_inherits_from_the_nearest_folder_rule(admin_client, support, acme):
    outer, inner, _report = store(acme, "a/", "a/b/", "a/b/c.csv")
    RoleFileEntityPermission.objects.create(role=support, storage_file=outer, permissions=READ | UPDATE)
    RoleFileEntityPermission.objects.create(role=support, storage_file=inner, permissions=READ | DELETE)

    response = admin_client.get(files_url(support), {"parent_path": "a/b/"})

    assert response.status_code == status.HTTP_200_OK, response.content
    [row] = response.json()["results"]
    assert (row["source"], row["inherited_from"], row["actions"]) == (
        "inherited",
        "a/b/",
        ["read", "delete"],
    )


@pytest.mark.django_db
def test_file_rules_equal_to_what_the_item_inherits_are_not_own(admin_client, support, acme):
    finance, report, top = store(acme, "finance/", "finance/a.csv", "top.csv")
    RoleFileEntityPermission.objects.create(
        role=support, storage_file=finance, permissions=READ | UPDATE | CREATE
    )
    # Equal within what a file can hold: a file never holds Create.
    RoleFileEntityPermission.objects.create(role=support, storage_file=report, permissions=READ | UPDATE)
    # Equal to the Default Actions of Storage Files, which a top-level item inherits.
    RoleFileEntityPermission.objects.create(role=support, storage_file=top, permissions=READ)

    root = rows_by_name(admin_client.get(files_url(support)))
    inside = rows_by_name(admin_client.get(files_url(support), {"parent_path": "finance/"}))

    assert (inside["a.csv"]["source"], inside["a.csv"]["inherited_from"]) == ("inherited", "finance/")
    assert (root["top.csv"]["source"], root["top.csv"]["inherited_from"]) == ("default_actions", None)


@pytest.mark.django_db
def test_own_rule_summary_of_files_counts_create_on_folders_only(admin_client, support, acme):
    hr, inbox, notes, same, _plan, _readme = store(
        acme, "hr/", "inbox/", "hr/notes.txt", "hr/same.csv", "hr/plan.csv", "readme.txt"
    )
    for item, mask in (
        (hr, READ | UPDATE),
        (inbox, READ | CREATE),
        # Differs from the View and Edit it inherits from "hr/".
        (notes, READ | EXPORT),
        # Equal to what it inherits from "hr/": not counted.
        (same, READ | UPDATE),
    ):
        RoleFileEntityPermission.objects.create(role=support, storage_file=item, permissions=mask)

    root = admin_client.get(files_url(support))
    inside = admin_client.get(files_url(support), {"parent_path": "hr/"})

    assert root.status_code == inside.status_code == status.HTTP_200_OK, root.content
    # "hr/notes.txt" cannot hold Create: it is in neither map for it.
    assert summary_of(root) == {
        "rules": 3,
        "rules_with_action": {"read": 3, "update": 1, "create": 1, "export": 1},
        "rules_without_action": {"create": 1, "update": 2, "delete": 3, "export": 2},
        "has_items_without_rule": True,
    }
    assert summary_of(inside) == summary_of(root)
    assert root.json()["more_matches"] is False


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("paths", "has_items_without_rule"),
    [
        # Only "hr/plan.csv" does not differ, and it is not a top-level item.
        (("hr/", "hr/plan.csv"), False),
        (("hr/", "hr/plan.csv", "readme.txt"), True),
    ],
    ids=["only-nested-items-without-rule", "a-top-level-item-without-rule"],
)
def test_files_have_items_without_rule_only_for_top_level_items(
    admin_client, support, acme, paths, has_items_without_rule
):
    hr, *_ = store(acme, *paths)
    RoleFileEntityPermission.objects.create(role=support, storage_file=hr, permissions=READ | UPDATE)

    response = admin_client.get(files_url(support))

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["own_rule_summary"]["has_items_without_rule"] is has_items_without_rule


# ---- searching the file tree ----


def search_paths(response):
    assert response.status_code == status.HTTP_200_OK, response.content
    return sorted(row["path"] for row in response.json()["results"])


@pytest.mark.django_db
def test_file_search_returns_a_deep_match_with_every_folder_above_it(admin_client, support, acme):
    _a, middle, *_ = store(acme, "a/", "a/b/", "a/b/c/", "a/b/c/Budget-2026.csv", "a/other.txt")
    RoleFileEntityPermission.objects.create(role=support, storage_file=middle, permissions=READ | UPDATE)

    response = admin_client.get(files_url(support), {"search": "bUdGeT"})

    assert search_paths(response) == ["a/", "a/b/", "a/b/c/", "a/b/c/Budget-2026.csv"]
    # Full rows, with the role's actions as the tree lists them.
    rows = rows_by_name(response)
    assert (rows["Budget-2026.csv"]["source"], rows["Budget-2026.csv"]["inherited_from"]) == (
        "inherited",
        "a/b/",
    )
    assert rows["Budget-2026.csv"]["actions"] == ["read", "update"]
    assert rows["c"]["item_type"] == "folder"


@pytest.mark.django_db
def test_file_search_returns_a_shared_folder_once(admin_client, support, acme):
    store(acme, "reports/", "reports/budget-q1.csv", "reports/budget-q2.csv")

    response = admin_client.get(files_url(support), {"search": "budget"})

    assert search_paths(response) == ["reports/", "reports/budget-q1.csv", "reports/budget-q2.csv"]


@pytest.mark.django_db
def test_file_search_skips_other_organizations_and_hidden_items(
    limited_admin_client, limited_role, support, acme, beta
):
    store(acme, *(f"budget-{number:02}.csv" for number in range(50)))
    [hidden] = store(acme, "aaa-budget-hidden.csv")
    RoleFileEntityPermission.objects.create(role=limited_role, storage_file=hidden, permissions=0)
    store(beta, "aaa-budget-beta.csv")

    response = limited_admin_client.get(files_url(support), {"search": "budget"})

    # Neither counts towards the 50: they would be the first two by path.
    assert search_paths(response) == [f"budget-{number:02}.csv" for number in range(50)]
    assert response.json()["more_matches"] is False
    assert "aaa-budget" not in response.content.decode()


@pytest.mark.django_db
def test_file_search_returns_the_first_fifty_matches_by_path(admin_client, support, acme):
    store(acme, *(f"budget-{number:02}.csv" for number in range(51)))

    searched = admin_client.get(files_url(support), {"search": "budget"})
    listed = admin_client.get(files_url(support))

    assert search_paths(searched) == [f"budget-{number:02}.csv" for number in range(50)]
    assert searched.json()["more_matches"] is True
    # Listing a folder is not cut: every item, and no more matches.
    assert len(listed.json()["results"]) == 51
    assert listed.json()["more_matches"] is False


@pytest.mark.django_db
def test_file_search_together_with_a_folder_is_400(admin_client, support, acme):
    store(acme, "reports/", "reports/budget.csv")

    response = admin_client.get(files_url(support), {"search": "budget", "parent_path": "reports/"})

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert [error["attr"] for error in response.json()["errors"]] == ["search"]


@pytest.mark.django_db
def test_file_search_leaves_out_a_folder_above_the_match_hidden_from_the_caller(
    limited_admin_client, limited_role, support, acme
):
    secret, budget = store(acme, "secret/", "secret/budget.csv")
    RoleFileEntityPermission.objects.create(role=limited_role, storage_file=secret, permissions=0)
    RoleFileEntityPermission.objects.create(role=limited_role, storage_file=budget, permissions=READ)

    response = limited_admin_client.get(files_url(support), {"search": "budget"})

    assert search_paths(response) == ["secret/budget.csv"]


@pytest.mark.django_db
def test_file_tree_reads_a_folder_with_or_without_its_final_slash(admin_client, support, acme):
    store(acme, "finance/", "finance/a.csv")

    with_slash = admin_client.get(files_url(support), {"parent_path": "finance/"})
    without_slash = admin_client.get(files_url(support), {"parent_path": "finance"})

    assert with_slash.status_code == without_slash.status_code == status.HTTP_200_OK
    assert [row["path"] for row in without_slash.json()["results"]] == ["finance/a.csv"]
    assert without_slash.json() == with_slash.json()


@pytest.mark.django_db
def test_missing_and_hidden_folders_answer_alike(
    limited_admin_client, limited_role, support, acme
):
    secret, _inside = store(acme, "secret/", "secret/plans.txt")
    RoleFileEntityPermission.objects.create(role=limited_role, storage_file=secret, permissions=0)

    missing = limited_admin_client.get(files_url(support), {"parent_path": "nothing-here/"})
    hidden = limited_admin_client.get(files_url(support), {"parent_path": "secret/"})

    assert missing.status_code == hidden.status_code == status.HTTP_200_OK
    assert missing.json() == hidden.json()
    assert missing.json()["results"] == []


@pytest.mark.django_db
def test_superadmin_sees_every_item_and_may_give_every_action(client_as, superadmin, support, acme):
    Graph.objects.create(name="Refund bot", org=acme)
    store(acme, "finance/", "notes.txt")
    client = client_as(superadmin)

    flows = rows_by_name(client.get(items_url(support), {"entity_kind": "flow"}))
    files = rows_by_name(client.get(files_url(support)))

    assert flows["Refund bot"]["editable_actions"] == ["read", "update", "delete", "export", "use"]
    assert files["finance"]["editable_actions"] == ["create", "read", "update", "delete", "export"]
    assert files["notes.txt"]["editable_actions"] == ["read", "update", "delete", "export"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("entity_kind", "resource_type"),
    [
        ("flow", "flows"),
        ("agent", "agents"),
        ("python_tool", "tools"),
        ("mcp_tool", "tools"),
        ("knowledge_source", "knowledge_sources"),
        ("secret", "secrets"),
    ],
)
def test_list_orders_newest_first_then_by_id(admin_client, acme, entity_kind, resource_type):
    """Names sort one way, ids another, creation dates a third: the list follows the dates,
    and of two items created at the same moment the later stored comes first."""
    night_shift = make_role(acme, "Night shift", **{resource_type: READ})
    created_on = {"Zulu": (2026, 1, 1), "Alpha": (2026, 3, 1), "Mike": (2026, 3, 1), "Bravo": (2026, 2, 1)}
    for name, (year, month, day) in created_on.items():
        item = ITEM_FACTORIES[entity_kind](acme, name)
        type(item).objects.filter(pk=item.pk).update(
            created_at=datetime(year, month, day, tzinfo=dt_timezone.utc)
        )

    response = admin_client.get(items_url(night_shift), {"entity_kind": entity_kind})

    assert response.status_code == status.HTTP_200_OK, response.content
    assert [row["name"] for row in response.json()["results"]] == ["Mike", "Alpha", "Bravo", "Zulu"]


@pytest.mark.django_db
def test_file_tree_rejects_a_path_starting_with_a_slash(admin_client, support):
    response = admin_client.get(files_url(support), {"parent_path": "/finance/"})

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert [error["attr"] for error in response.json()["errors"]] == ["parent_path"]


# ---- what the caller may turn on ----


@pytest.mark.django_db
def test_editable_actions_follow_the_ceiling(limited_admin_client, limited_role, support, acme):
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    RoleFlowEntityPermission.objects.create(
        role=limited_role, graph=refund_bot, permissions=READ | UPDATE | DELETE
    )
    store(acme, "finance/", "notes.txt")

    flows = rows_by_name(limited_admin_client.get(items_url(support), {"entity_kind": "flow"}))
    files = rows_by_name(limited_admin_client.get(files_url(support)))

    assert flows["Billing bot"]["entity_id"] == billing_bot.id
    assert flows["Billing bot"]["editable_actions"] == ["read", "update"]
    assert flows["Refund bot"]["editable_actions"] == ["read", "update", "delete"]
    # Create is held for the whole type: a folder rule may hold it, a file rule may not.
    assert files["finance"]["editable_actions"] == ["create", "read"]
    assert files["notes.txt"]["editable_actions"] == ["read"]


# ---- refusals ----


@pytest.mark.django_db
@pytest.mark.parametrize("entity_kind", ["nothing", "file", ""])
def test_unknown_entity_kind_is_400(admin_client, support, entity_kind):
    response = admin_client.get(items_url(support), {"entity_kind": entity_kind})

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    errors = response.json()["errors"]
    assert [error["attr"] for error in errors] == ["entity_kind"]
    if entity_kind == "file":
        assert "entity-permissions/files/" in errors[0]["detail"]


@pytest.mark.django_db
def test_other_org_role_is_404(admin_client, beta):
    beta_role = make_role(beta, "Beta support", flows=READ)

    for response in (
        admin_client.get(items_url(beta_role), {"entity_kind": "flow"}),
        admin_client.get(files_url(beta_role)),
    ):
        assert response.status_code == status.HTTP_404_NOT_FOUND, response.content


@pytest.mark.django_db
def test_caller_without_roles_read_is_refused(client_as, member_only, support):
    client = client_as(member_only)

    for response in (
        client.get(items_url(support), {"entity_kind": "flow"}),
        client.get(files_url(support)),
    ):
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content


@pytest.mark.django_db
def test_listing_uses_one_query_per_page(limited_admin_client, limited_role, support, acme):
    def add_flows(numbers):
        flows = Graph.objects.bulk_create([Graph(name=f"flow {number:03}", org=acme) for number in numbers])
        # Rules of both roles, so neither side can be answered without reading them.
        RoleFlowEntityPermission.objects.bulk_create(
            [RoleFlowEntityPermission(role=support, graph=flow, permissions=READ) for flow in flows[::2]]
            + [RoleFlowEntityPermission(role=limited_role, graph=flow, permissions=READ) for flow in flows[1::2]]
        )

    def queries_to_list(expected_rows):
        with CaptureQueriesContext(connection) as captured:
            response = limited_admin_client.get(items_url(support), {"entity_kind": "flow"})
        assert response.status_code == status.HTTP_200_OK, response.content
        assert len(response.json()["results"]) == expected_rows
        return [query["sql"] for query in captured]

    add_flows(range(2))
    for_two = queries_to_list(2)
    add_flows(range(2, 40))
    for_forty = queries_to_list(40)

    # The masks of both roles travel inside the page: no query per row.
    assert len(for_forty) == len(for_two)


@pytest.mark.django_db
def test_file_tree_query_count_does_not_grow_with_the_folder(
    limited_admin_client, limited_role, support, acme
):
    def add_files(numbers):
        files = store(acme, "big/", *(f"big/file-{number:03}.txt" for number in numbers))[1:]
        RoleFileEntityPermission.objects.bulk_create(
            [RoleFileEntityPermission(role=support, storage_file=item, permissions=READ) for item in files[::2]]
            + [RoleFileEntityPermission(role=limited_role, storage_file=item, permissions=READ) for item in files[1::2]]
        )

    def queries_to_list():
        with CaptureQueriesContext(connection) as captured:
            response = limited_admin_client.get(files_url(support))
        assert response.status_code == status.HTTP_200_OK, response.content
        return len(captured)

    add_files(range(2))
    for_two = queries_to_list()
    add_files(range(2, 40))
    for_forty = queries_to_list()

    assert for_forty == for_two


@pytest.mark.django_db
def test_dry_run_query_count_does_not_grow_with_the_rule_changes(admin_client, support, acme):
    flows = [Graph.objects.create(name=f"Flow {number}", org=acme) for number in range(6)]
    folders = store(acme, *(f"folder-{number}/" for number in range(6)))
    for item in (*folders, *store(acme, *(f"folder-{number}/plan.csv" for number in range(6)))):
        RoleFileEntityPermission.objects.create(role=support, storage_file=item, permissions=READ)

    def queries_of(count):
        body = {
            "entity_permission_changes": [
                *({"entity_kind": "flow", "entity_id": flow.id, "actions": ["read"]} for flow in flows[:count]),
                *(
                    {"entity_kind": "file", "entity_id": folder.id, "actions": None, "include_inside": True}
                    for folder in folders[:count]
                ),
            ]
        }
        with CaptureQueriesContext(connection) as captured:
            response = admin_client.patch(f"{role_url(support)}?dry_run=true", body, format="json")
        assert response.status_code == status.HTTP_200_OK, response.content
        assert sum("1 rule inside it" in line for line in response.json()["summary"]) == count
        return len(captured)

    queries_of(1)

    assert queries_of(6) == queries_of(1)


# ---- resetting a folder with the rules inside it ----


def reset_with_inside(item):
    return {
        "entity_permission_changes": [
            {"entity_kind": "file", "entity_id": item.id, "actions": None, "include_inside": True}
        ]
    }


@pytest.fixture
def folder_with_rules(acme, limited_role, support):
    """A folder "hr" with rules of Support on it and on two items inside, one of them hidden
    from the limited admin; a rule of Support outside it."""
    hr, plan, _sub, hidden, outside = store(acme, "hr/", "hr/plan.csv", "hr/sub/", "hr/sub/pay.csv", "other.csv")
    RoleFileEntityPermission.objects.create(role=limited_role, storage_file=hidden, permissions=0)
    for item, mask in ((hr, READ), (plan, READ | EXPORT), (hidden, READ), (outside, READ | EXPORT)):
        RoleFileEntityPermission.objects.create(role=support, storage_file=item, permissions=mask)
    return hr, plan, hidden, outside


def rule_paths(role):
    return sorted(RoleFileEntityPermission.objects.filter(role=role).values_list("storage_file__path", flat=True))


@pytest.mark.django_db
def test_folder_reset_with_inside_removes_every_rule_inside_hidden_included(
    limited_admin_client, limited_role, support, folder_with_rules
):
    hr, *_ = folder_with_rules

    before = rows_by_name(limited_admin_client.get(files_url(support)))
    response = limited_admin_client.patch(role_url(support), reset_with_inside(hr), format="json")

    # "hr/plan.csv" only: the rule on the file hidden from the caller is not counted.
    assert before["hr"]["own_rules_inside"] == 1
    assert before["other.csv"]["own_rules_inside"] == 0
    assert response.status_code == status.HTTP_200_OK, response.content
    assert rule_paths(support) == ["other.csv"]
    # Only the edited role's rules go.
    assert rule_paths(limited_role) == ["hr/sub/pay.csv"]


def restore_storage_batch(row):
    """Bring the row's batch back out of the recycle bin, as the storage restore does to the rows."""
    batch = StorageFile.all_objects.get(pk=row.pk).soft_delete_batch
    StorageFile.all_objects.filter(soft_delete_batch=batch).update(
        active=True, soft_deleted_at=None, soft_delete_batch=None
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("folder_actions", "rules_after", "old_file_after_restore"),
    [([], ["hr/", "other.csv"], 0), (None, ["other.csv"], READ)],
    ids=["set-to-no-actions", "reset-to-default"],
)
def test_folder_reset_with_inside_removes_the_rule_of_a_binned_item_inside(
    admin_client, support, acme, folder_with_rules, folder_actions, rules_after, old_file_after_restore
):
    """Support views and edits "hr/old.csv" by a rule, and the file is in the recycle bin.
    "hr/" is reset with what is inside it: the rule goes too, and restored, the file follows
    the folder (no actions, or the Default Actions View)."""
    hr, *_ = folder_with_rules
    [old] = store(acme, "hr/old.csv")
    RoleFileEntityPermission.objects.create(role=support, storage_file=old, permissions=READ | UPDATE)
    StorageFileSync.on_soft_delete(acme.id, "hr/old.csv", user=None)
    change = {"entity_kind": "file", "entity_id": hr.id, "actions": folder_actions, "include_inside": True}

    response = admin_client.patch(role_url(support), {"entity_permission_changes": [change]}, format="json")
    restore_storage_batch(old)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert rule_paths(support) == rules_after
    assert actions_on(support, "file", old) == old_file_after_restore


@pytest.mark.django_db
def test_items_named_in_the_save_keep_their_own_change(admin_client, support, acme, folder_with_rules):
    hr, plan, _hidden, _outside = folder_with_rules
    sub = StorageFile.objects.get(org=acme, path="hr/sub/")
    RoleFileEntityPermission.objects.create(role=support, storage_file=sub, permissions=READ)
    # "hr/sub/pay.csv" lies inside both folders reset with what is inside.
    body = {
        "entity_permission_changes": [
            {"entity_kind": "file", "entity_id": hr.id, "actions": None, "include_inside": True},
            {"entity_kind": "file", "entity_id": plan.id, "actions": []},
            {"entity_kind": "file", "entity_id": sub.id, "actions": None, "include_inside": True},
        ]
    }

    dry_run = admin_client.patch(f"{role_url(support)}?dry_run=true", body, format="json")
    response = admin_client.patch(role_url(support), body, format="json")

    assert dry_run.status_code == status.HTTP_200_OK, dry_run.content
    summary = dry_run.json()["summary"]
    assert 'File "hr": reset to default, and 1 rule inside it' in summary
    assert 'File "sub": reset to default' in summary
    assert response.status_code == status.HTTP_200_OK, response.content
    rules = RoleFileEntityPermission.objects.filter(role=support)
    assert dict(rules.values_list("storage_file__path", "permissions")) == {
        "hr/plan.csv": 0,
        "other.csv": READ | EXPORT,
    }


@pytest.mark.django_db
def test_dry_run_of_a_folder_reset_counts_the_rules_inside(limited_admin_client, support, folder_with_rules):
    hr, *_ = folder_with_rules

    response = limited_admin_client.patch(f"{role_url(support)}?dry_run=true", reset_with_inside(hr), format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["changed"] is True
    reset_line, export_line = response.json()["summary"]
    assert_tells_of_hidden_items_without_a_number(reset_line, 'File "hr": reset to default, and 1 rule inside it ')
    assert export_line == "Export will be removed from 1 file."
    assert rule_paths(support) == ["hr/", "hr/plan.csv", "hr/sub/pay.csv", "other.csv"]


@pytest.mark.django_db
def test_folder_reset_that_would_give_the_role_more_than_the_admin_holds_is_refused(
    limited_admin_client, support, folder_with_rules
):
    hr, _plan, hidden, _outside = folder_with_rules
    # Support sees nothing of the hidden file: resetting gives it View there, which the admin lacks.
    RoleFileEntityPermission.objects.filter(role=support, storage_file=hidden).update(permissions=0)

    response = limited_admin_client.patch(role_url(support), reset_with_inside(hr), format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_codes(response.json())[0] == "permission_escalation_denied"
    assert error_context(response.json())["denied_entities"] == []
    assert error_context(response.json())["has_hidden_denied_entities"] is True
    assert rule_paths(support) == ["hr/", "hr/plan.csv", "hr/sub/pay.csv", "other.csv"]


@pytest.mark.django_db
def test_include_inside_on_a_file_is_400(admin_client, support, acme, folder_with_rules):
    item = StorageFile.objects.get(org=acme, path="hr/plan.csv")
    change = {"entity_kind": "file", "entity_id": item.id, "actions": None, "include_inside": True}

    response = admin_client.patch(role_url(support), {"entity_permission_changes": [change]}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert [error["attr"] for error in response.json()["errors"]] == ["entity_permission_changes.0"]
    assert rule_paths(support) == ["hr/", "hr/plan.csv", "hr/sub/pay.csv", "other.csv"]


@pytest.mark.django_db
def test_folder_set_with_inside_removes_the_rules_inside_and_everything_inside_follows_it(
    admin_client, support, folder_with_rules
):
    hr, plan, hidden, _outside = folder_with_rules
    change = {"entity_kind": "file", "entity_id": hr.id, "actions": ["read", "update"], "include_inside": True}

    response = admin_client.patch(role_url(support), {"entity_permission_changes": [change]}, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert rule_paths(support) == ["hr/", "other.csv"]
    assert [actions_on(support, "file", item) for item in (hr, plan, hidden)] == [READ | UPDATE] * 3


# ---- removing actions from every own rule of a kind ----


def remove_everywhere(entity_kind, *actions):
    return {"remove_actions_everywhere": [{"entity_kind": entity_kind, "actions": list(actions)}]}


def flow_rules(role):
    rules = RoleFlowEntityPermission.objects.filter(role=role)
    return dict(rules.values_list("graph__name", "permissions"))


@pytest.fixture
def flows_with_rules(acme, beta, limited_role, support):
    """Support's own rules on flows: one the limited admin can view, one hidden from them and
    one without Edit; plus Edit rules of another role and of a role in another organization."""
    refund, payroll, billing = (
        Graph.objects.create(name=name, org=acme) for name in ("Refund bot", "Payroll bot", "Billing bot")
    )
    give_rule(limited_role, payroll, 0)
    for flow, mask in ((refund, READ | UPDATE | EXPORT), (payroll, READ | UPDATE), (billing, READ)):
        give_rule(support, flow, mask)
    other_role = make_role(acme, "Other", flows=READ)
    give_rule(other_role, refund, READ | UPDATE)
    beta_role = make_role(beta, "Beta support", flows=READ)
    give_rule(beta_role, Graph.objects.create(name="Beta bot", org=beta), READ | UPDATE)
    return refund, other_role, beta_role


@pytest.mark.django_db
def test_removing_an_action_everywhere_narrows_every_own_rule_hidden_included(
    limited_admin_client, support, flows_with_rules
):
    refund, other_role, beta_role = flows_with_rules

    response = limited_admin_client.patch(role_url(support), remove_everywhere("flow", "update"), format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    # The rule left equal to the Default Actions goes; the flow keeps what it had, less Edit.
    assert actions_on(support, "flow", refund) == READ | EXPORT
    assert flow_rules(support) == {"Payroll bot": READ, "Billing bot": READ}
    assert flow_rules(other_role) == {"Refund bot": READ | UPDATE}
    assert flow_rules(beta_role) == {"Beta bot": READ | UPDATE}


@pytest.mark.django_db
def test_removing_view_everywhere_leaves_rules_with_no_actions(limited_admin_client, support, flows_with_rules):
    dry_run = limited_admin_client.patch(
        f"{role_url(support)}?dry_run=true", remove_everywhere("flow", "read"), format="json"
    )
    response = limited_admin_client.patch(role_url(support), remove_everywhere("flow", "read"), format="json")

    # The line names every action that went, not only the one asked for.
    # Only the flows the caller can view are counted; the hidden one is "some".
    assert_tells_of_hidden_items_without_a_number(
        dry_run.json()["summary"][0], "Removed View, Edit, Export from 2 flows "
    )
    assert response.status_code == status.HTTP_200_OK, response.content
    # A rule with no actions stays: it hides the item, the narrowing asked for.
    assert flow_rules(support) == {"Refund bot": 0, "Payroll bot": 0, "Billing bot": 0}


@pytest.mark.django_db
def test_an_item_named_in_the_save_keeps_its_change_over_removing_everywhere(
    limited_admin_client, support, flows_with_rules
):
    refund, *_ = flows_with_rules
    body = {
        **remove_everywhere("flow", "update"),
        "entity_permission_changes": [{"entity_kind": "flow", "entity_id": refund.id, "actions": ["read", "update"]}],
    }

    response = limited_admin_client.patch(role_url(support), body, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert flow_rules(support)["Refund bot"] == READ | UPDATE
    assert flow_rules(support)["Payroll bot"] == READ


@pytest.mark.django_db
def test_dry_run_of_removing_everywhere_counts_the_rules(limited_admin_client, support, flows_with_rules):
    response = limited_admin_client.patch(
        f"{role_url(support)}?dry_run=true", remove_everywhere("flow", "update"), format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    body = response.json()
    assert body["changed"] is True
    removed_line, impact_line = body["summary"]
    assert_tells_of_hidden_items_without_a_number(removed_line, "Removed Edit from 1 flow ")
    assert_tells_of_hidden_items_without_a_number(impact_line, "Edit will be removed from 1 flow ")
    assert flow_rules(support)["Payroll bot"] == READ | UPDATE


@pytest.mark.django_db
@pytest.mark.parametrize("key", ["remove_actions_everywhere", "give_actions_everywhere"])
@pytest.mark.parametrize(
    ("entry", "field"),
    [
        ({"entity_kind": "nothing", "actions": ["update"]}, ".0.entity_kind"),
        ({"entity_kind": "flow", "actions": ["fly"]}, ".0.actions"),
        ({"entity_kind": "flow", "actions": []}, ".0.actions"),
    ],
    ids=["unknown-kind", "unknown-action", "no-action"],
)
def test_actions_everywhere_refuse_an_unknown_kind_or_action(admin_client, support, flows_with_rules, key, entry, field):
    response = admin_client.patch(role_url(support), {key: [entry]}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert [error["attr"] for error in response.json()["errors"]] == [f"{key}{field}"]
    assert flow_rules(support)["Payroll bot"] == READ | UPDATE


@pytest.mark.django_db
def test_removing_view_everywhere_on_files_keeps_create_on_folders(admin_client, support, acme):
    drop_box, shared, plan = store(acme, "inbox/", "hr/", "hr/plan.csv")
    for item, mask in ((drop_box, CREATE), (shared, READ | UPDATE | CREATE), (plan, READ | UPDATE)):
        RoleFileEntityPermission.objects.create(role=support, storage_file=item, permissions=mask)

    response = admin_client.patch(role_url(support), remove_everywhere("file", "read"), format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    # A folder with Create and no View is a drop box: the one action kept without View.
    rules = RoleFileEntityPermission.objects.filter(role=support)
    assert dict(rules.values_list("storage_file__path", "permissions")) == {
        "inbox/": CREATE,
        "hr/": CREATE,
    }
    # The file left with nothing is what its drop box folder passes on: it needs no rule.
    assert actions_on(support, "file", plan) == 0


# ---- the items of an organization, for a role being created ----


ROLE_LESS_ITEMS_URL = "/api/admin/roles/entity-permissions/"
ROLE_LESS_FILES_URL = "/api/admin/roles/entity-permissions/files/"


@pytest.fixture
def role_creator(acme):
    """The custom role of an admin who creates roles and holds View and Edit on flows,
    View and Create on files."""
    return make_role(acme, "Role creator", roles=READ | CREATE, flows=READ | UPDATE, files=READ | CREATE)


@pytest.fixture
def role_creator_client(client_as, django_user_model, acme, role_creator):
    user = django_user_model.objects.create_user(email="role-creator@example.com", password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=acme, role=role_creator)
    return client_as(user)


@pytest.mark.django_db
def test_role_less_items_list_shows_only_items_the_caller_can_view(role_creator_client, role_creator, acme, beta):
    Graph.objects.create(name="Billing bot", org=acme)
    give_rule(role_creator, Graph.objects.create(name="Secret bot", org=acme), 0)
    Graph.objects.create(name="Beta bot", org=beta)

    response = role_creator_client.get(ROLE_LESS_ITEMS_URL, {"org_id": acme.id, "entity_kind": "flow"})

    assert response.status_code == status.HTTP_200_OK, response.content
    body = response.json()
    assert list(rows_by_name(response)) == ["Billing bot"]
    # Neither the count nor the summary tells of the hidden flow.
    assert body["count"] == 1
    assert summary_of(response)["rules"] == 0
    assert summary_of(response)["rules_with_action"] == summary_of(response)["rules_without_action"] == {}
    assert "Secret bot" not in response.content.decode()


@pytest.mark.django_db
def test_role_less_items_list_needs_roles_create_in_the_org(
    client_as, django_user_model, acme, beta, limited_role, role_org_admin
):
    """The caller creates roles in Beta only; in Acme they read and edit roles but cannot create one."""
    user = django_user_model.objects.create_user(email="beta-admin@example.com", password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=acme, role=limited_role)
    OrganizationUser.objects.create(user=user, org=beta, role=role_org_admin)
    client = client_as(user)
    missing_org_id = Organization.objects.order_by("-id").first().id + 1

    for url in (ROLE_LESS_ITEMS_URL, ROLE_LESS_FILES_URL):
        allowed = client.get(url, {"org_id": beta.id, "entity_kind": "flow"})
        without_create = client.get(url, {"org_id": acme.id, "entity_kind": "flow"})
        missing = client.get(url, {"org_id": missing_org_id, "entity_kind": "flow"})

        assert allowed.status_code == status.HTTP_200_OK, allowed.content
        assert without_create.status_code == missing.status_code == status.HTTP_404_NOT_FOUND, without_create.content
        assert without_create.json() == missing.json()


@pytest.mark.django_db
def test_role_less_items_list_reads_the_organization_of_an_api_key(
    issue_api_key, admin_acme, role_org_admin, acme, beta
):
    OrganizationUser.objects.create(user=admin_acme, org=beta, role=role_org_admin)
    Graph.objects.create(name="Acme bot", org=acme)
    Graph.objects.create(name="Beta bot", org=beta)
    raw_key, _ = issue_api_key(user=admin_acme, org=acme)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)

    response = client.get(ROLE_LESS_ITEMS_URL, {"org_id": beta.id, "entity_kind": "flow"})

    assert response.status_code == status.HTTP_200_OK, response.content
    assert list(rows_by_name(response)) == ["Acme bot"]


@pytest.mark.django_db
def test_role_less_item_rows_give_nothing(role_creator_client, role_creator, acme):
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    give_rule(role_creator, refund_bot, READ | UPDATE | DELETE)

    response = role_creator_client.get(ROLE_LESS_ITEMS_URL, {"org_id": acme.id, "entity_kind": "flow"})

    assert response.status_code == status.HTTP_200_OK, response.content
    # A role not yet created holds nothing; the caller may give what they hold on each flow.
    assert response.json()["results"] == [
        {
            "entity_id": refund_bot.id,
            "name": "Refund bot",
            "actions": [],
            "source": "default_actions",
            "editable_actions": ["read", "update", "delete"],
        },
        {
            "entity_id": billing_bot.id,
            "name": "Billing bot",
            "actions": [],
            "source": "default_actions",
            "editable_actions": ["read", "update"],
        },
    ]


def role_less_file_row(item, name, item_type, editable_actions):
    return {
        "entity_id": item.id,
        "path": item.path,
        "name": name,
        "item_type": item_type,
        "actions": [],
        "source": "default_actions",
        "inherited_from": None,
        "items_inside_differ": False,
        "own_rules_inside": 0,
        "editable_actions": editable_actions,
    }


def sorted_by_path(response):
    return sorted(response.json()["results"], key=lambda row: row["path"])


@pytest.mark.django_db
def test_role_less_file_tree_lists_the_root_and_searches(role_creator_client, role_creator, acme):
    finance, budget, notes, hidden = store(
        acme, "finance/", "finance/budget.csv", "notes.txt", "secret-budget.csv"
    )
    give_rule(role_creator, hidden, 0)
    # A rule of the caller's own role inside "finance/": nothing of it reaches the new role.
    give_rule(role_creator, budget, READ)

    root = role_creator_client.get(ROLE_LESS_FILES_URL, {"org_id": acme.id})
    searched = role_creator_client.get(ROLE_LESS_FILES_URL, {"org_id": acme.id, "search": "budget"})

    assert root.status_code == searched.status_code == status.HTTP_200_OK, root.content
    folder_row = role_less_file_row(finance, "finance", "folder", ["create", "read"])
    assert sorted_by_path(root) == [folder_row, role_less_file_row(notes, "notes.txt", "file", ["read"])]
    assert sorted_by_path(searched) == [
        folder_row,
        role_less_file_row(budget, "budget.csv", "file", ["read"]),
    ]
    assert searched.json()["more_matches"] is False
    assert summary_of(root)["rules"] == 0


@pytest.mark.django_db
@pytest.mark.parametrize("listing", ["flows", "files"])
def test_role_less_listing_query_count_does_not_grow_with_the_page(role_creator_client, role_creator, acme, listing):
    def add_items(numbers):
        if listing == "flows":
            items = Graph.objects.bulk_create([Graph(name=f"flow {number:03}", org=acme) for number in numbers])
        else:
            items = store(acme, "big/", *(f"big/file-{number:03}.txt" for number in numbers))[1:]
        # Rules of the caller's role, so the editable actions cannot be answered without reading them.
        for item in items[::2]:
            give_rule(role_creator, item, READ | UPDATE)

    def queries_to_list(expected_rows):
        query = {"org_id": acme.id}
        query.update({"entity_kind": "flow"} if listing == "flows" else {"parent_path": "big/"})
        url = ROLE_LESS_ITEMS_URL if listing == "flows" else ROLE_LESS_FILES_URL
        with CaptureQueriesContext(connection) as captured:
            response = role_creator_client.get(url, query)
        assert response.status_code == status.HTTP_200_OK, response.content
        assert len(response.json()["results"]) == expected_rows
        return len(captured)

    add_items(range(2))
    queries_to_list(2)
    for_two = queries_to_list(2)
    add_items(range(2, 40))
    for_forty = queries_to_list(40)

    assert for_forty == for_two
