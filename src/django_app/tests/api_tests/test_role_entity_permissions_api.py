"""The role editor's API for per-item rules: a dry run of a save, the items of one kind, the file tree."""

import uuid

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from rbac.access.entity_permissions import kind_for
from rbac.models import (
    OrganizationUser,
    RoleFileEntityPermission,
    RoleFlowEntityPermission,
    RolePermission,
)
from rbac.models.enums import Permission
from tables.models import Graph, PythonCode, PythonCodeTool, Secret, StorageFile
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tests.entity_permission_fixtures import *  # noqa: F401,F403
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
        },
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json() == {
        "changed": True,
        "summary": [
            "Default Actions for flows: − Export",
            "Export will be removed from 2 flows.",
        ],
    }
    support.refresh_from_db()
    assert support.name == "Support"
    stored = dict(
        RolePermission.objects.filter(role=support).values_list("resource_type", "permissions")
    )
    assert stored == {"flows": READ | EXPORT, "files": READ}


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
            "entity_id": billing_bot.id,
            "name": "Billing bot",
            "actions": ["read", "export"],
            "source": "default_actions",
            "editable_actions": every_flow_action,
        },
        {
            "entity_id": refund_bot.id,
            "name": "Refund bot",
            "actions": ["read", "update"],
            "source": "own",
            "editable_actions": every_flow_action,
        },
    ]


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
    assert [row["name"] for row in body["results"]] == ["Refund bot 2"]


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
            "entity_id": by_default.pk,
            "name": "Alpha",
            "actions": ["read"],
            "source": "default_actions",
            "editable_actions": actions_of_the_kind,
        },
        {
            "entity_id": with_a_rule.pk,
            "name": "Bravo",
            "actions": own_actions,
            "source": "own",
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
    assert [error["field"] for error in response.json()["errors"]] == ["org_id"]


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
    assert missing.json() == hidden.json() == {"results": []}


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
def test_list_orders_by_name_ignoring_case(admin_client, support, acme):
    for name in ("beta bot", "Alpha bot", "Gamma bot"):
        Graph.objects.create(name=name, org=acme)

    response = admin_client.get(items_url(support), {"entity_kind": "flow"})

    assert [row["name"] for row in response.json()["results"]] == ["Alpha bot", "beta bot", "Gamma bot"]


@pytest.mark.django_db
def test_file_tree_rejects_a_path_starting_with_a_slash(admin_client, support):
    response = admin_client.get(files_url(support), {"parent_path": "/finance/"})

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert [error["field"] for error in response.json()["errors"]] == ["parent_path"]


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
    assert [error["field"] for error in errors] == ["entity_kind"]
    if entity_kind == "file":
        assert "entity-permissions/files/" in errors[0]["reason"]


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

    assert len(for_forty) == len(for_two)
    reading_flows = [sql for sql in for_forty if 'FROM "tables_graph"' in sql]
    # The page itself and the paginator's count: the masks of both roles travel inside the page.
    assert len(reading_flows) == 2
    assert sum("COUNT(" in sql for sql in reading_flows) == 1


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

    assert before["hr"]["own_rules_inside"] == 2
    assert before["other.csv"]["own_rules_inside"] == 0
    assert response.status_code == status.HTTP_200_OK, response.content
    assert rule_paths(support) == ["other.csv"]
    # Only the edited role's rules go.
    assert rule_paths(limited_role) == ["hr/sub/pay.csv"]


@pytest.mark.django_db
def test_folder_reset_with_inside_leaves_the_rule_of_a_binned_item(admin_client, support, acme, folder_with_rules):
    hr, *_ = folder_with_rules
    [old] = store(acme, "hr/old.csv")
    RoleFileEntityPermission.objects.create(role=support, storage_file=old, permissions=READ | EXPORT)
    StorageFile.all_objects.filter(pk=old.pk).update(
        active=False, soft_deleted_at=timezone.now(), soft_delete_batch=uuid.uuid4()
    )

    before = rows_by_name(admin_client.get(files_url(support)))
    response = admin_client.patch(role_url(support), reset_with_inside(hr), format="json")

    # A binned item is not inside the folder as stored: its rule comes back with it.
    assert before["hr"]["own_rules_inside"] == 2
    assert response.status_code == status.HTTP_200_OK, response.content
    assert rule_paths(support) == ["hr/old.csv", "other.csv"]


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
    assert response.json() == {
        "changed": True,
        "summary": [
            "File \"hr\": reset to default, and 2 rules inside it (1 you can't see)",
            "Export will be removed from 1 file.",
        ],
    }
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
    assert response.json()["code"] == "permission_escalation_denied"
    assert response.json()["denied_entities"] == []
    assert response.json()["hidden_denied_count"] == 1
    assert rule_paths(support) == ["hr/", "hr/plan.csv", "hr/sub/pay.csv", "other.csv"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("target", "actions", "field"),
    [
        ("hr/plan.csv", None, "entity_permission_changes"),
        ("hr/", ["read"], "entity_permission_changes[0].include_inside"),
    ],
    ids=["on-a-file", "with-actions"],
)
def test_include_inside_needs_a_folder_reset(admin_client, support, acme, folder_with_rules, target, actions, field):
    item = StorageFile.objects.get(org=acme, path=target)
    change = {"entity_kind": "file", "entity_id": item.id, "actions": actions, "include_inside": True}

    response = admin_client.patch(role_url(support), {"entity_permission_changes": [change]}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert [error["field"] for error in response.json()["errors"]] == [field]
    assert rule_paths(support) == ["hr/", "hr/plan.csv", "hr/sub/pay.csv", "other.csv"]


# ---- removing actions from every own rule of a kind ----


def remove_everywhere(entity_kind, *actions):
    return {"remove_actions_everywhere": [{"entity_kind": entity_kind, "actions": list(actions)}]}


def flow_rules(role):
    rules = RoleFlowEntityPermission.objects.filter(role=role)
    return dict(rules.values_list("graph__name", "permissions"))


@pytest.fixture
def flows_with_rules(acme, beta, limited_role, support):
    """Support's own rules on flows: one the limited admin can view, one hidden from them,
    one without Edit and one on a binned flow; plus Edit rules of another role and of a
    role in another organization."""
    refund, payroll, billing, binned = (
        Graph.objects.create(name=name, org=acme) for name in ("Refund bot", "Payroll bot", "Billing bot", "Old bot")
    )
    give_rule(limited_role, payroll, 0)
    for flow, mask in ((refund, READ | UPDATE | EXPORT), (payroll, READ | UPDATE), (billing, READ), (binned, READ | UPDATE)):
        give_rule(support, flow, mask)
    move_to_recycle_bin(binned, None)
    other_role = make_role(acme, "Other", flows=READ)
    give_rule(other_role, refund, READ | UPDATE)
    beta_role = make_role(beta, "Beta support", flows=READ)
    give_rule(beta_role, Graph.objects.create(name="Beta bot", org=beta), READ | UPDATE)
    return refund, other_role, beta_role


@pytest.mark.django_db
def test_removing_an_action_everywhere_narrows_every_own_rule_hidden_included(
    limited_admin_client, support, flows_with_rules
):
    _refund, other_role, beta_role = flows_with_rules

    response = limited_admin_client.patch(role_url(support), remove_everywhere("flow", "update"), format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    # The binned flow keeps its rule, as with a folder reset.
    assert flow_rules(support) == {
        "Refund bot": READ | EXPORT,
        "Payroll bot": READ,
        "Billing bot": READ,
        "Old bot": READ | UPDATE,
    }
    assert flow_rules(other_role) == {"Refund bot": READ | UPDATE}
    assert flow_rules(beta_role) == {"Beta bot": READ | UPDATE}


@pytest.mark.django_db
def test_removing_view_everywhere_leaves_rules_with_no_actions(limited_admin_client, support, flows_with_rules):
    dry_run = limited_admin_client.patch(
        f"{role_url(support)}?dry_run=true", remove_everywhere("flow", "read"), format="json"
    )
    response = limited_admin_client.patch(role_url(support), remove_everywhere("flow", "read"), format="json")

    # The line names every action that went, not only the one asked for.
    assert dry_run.json()["summary"][0] == "Removed View, Edit, Export from 3 own rules on flows (1 you can't see)"
    assert response.status_code == status.HTTP_200_OK, response.content
    # A rule with no actions stays: it hides the item, the narrowing asked for.
    assert flow_rules(support) == {"Refund bot": 0, "Payroll bot": 0, "Billing bot": 0, "Old bot": READ | UPDATE}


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
    assert response.json() == {
        "changed": True,
        "summary": [
            "Removed Edit from 2 own rules on flows (1 you can't see)",
            "Edit will be removed from 1 flow and 1 item you can't see.",
        ],
    }
    assert flow_rules(support)["Payroll bot"] == READ | UPDATE


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("entry", "field"),
    [
        ({"entity_kind": "nothing", "actions": ["update"]}, "remove_actions_everywhere[0].entity_kind"),
        ({"entity_kind": "flow", "actions": ["fly"]}, "remove_actions_everywhere[0].actions"),
        ({"entity_kind": "flow", "actions": []}, "remove_actions_everywhere[0].actions"),
    ],
    ids=["unknown-kind", "unknown-action", "no-action"],
)
def test_removing_everywhere_refuses_an_unknown_kind_or_action(admin_client, support, flows_with_rules, entry, field):
    response = admin_client.patch(role_url(support), {"remove_actions_everywhere": [entry]}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert [error["field"] for error in response.json()["errors"]] == [field]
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
        "hr/plan.csv": 0,
    }
