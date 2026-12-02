"""The "Who has access" report of one item: every role of the organization, what it may do with
the item, and why.

The caller needs View on the item, then ROLES read: an item they cannot view, one in the
recycle bin and one of another organization all answer like a missing one.
"""

import json
from types import SimpleNamespace

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from rbac.access.entity_permissions.registry import kind_for
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tests.entity_permission_fixtures import (
    ITEM_FACTORIES,
    client_of,
    give_rule,
    make_python_tool,
    make_role,
    store,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE, EXPORT = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.EXPORT,
)
ROLES = ResourceType.ROLES.value
MISSING_ID = 999_999
MISSING_PATH = "missing.txt"

ROUTES = {
    "flow": "/api/graphs/",
    "agent": "/api/agent-definitions/",
    "python_tool": "/api/python-code-tool/",
    "mcp_tool": "/api/mcp-tools/",
    "knowledge_source": "/api/source-collections/",
    "secret": "/api/secrets/",
}
STORAGE_ROLE_ACCESS_URL = "/api/storage/role-access/"


def reference_of(kind_code, item):
    """How a request names the item: a file by its path, any other item by its id."""
    if kind_code == "file":
        return MISSING_PATH if item is None else item.path
    return str(MISSING_ID if item is None else item.pk)


def role_access(client, kind_code, item=None):
    """Ask for the report of `item`; None asks for an item that does not exist."""
    reference = reference_of(kind_code, item)
    if kind_code == "file":
        return client.get(STORAGE_ROLE_ACCESS_URL, {"path": reference})
    return client.get(f"{ROUTES[kind_code]}{reference}/role-access/")


def body_without_reference(response, kind_code, item=None):
    """The body with the item's own reference blanked: storage echoes the path it was asked."""
    content = response.content.decode().replace(reference_of(kind_code, item), "<asked>")
    return json.loads(content)


def resource_type_of(kind_code):
    return kind_for(kind_code).resource_type.value


def member_client(django_user_model, role, org):
    user = django_user_model.objects.create_user(
        email=f"{role.name.lower().replace(' ', '-')}@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return client_of(user, org)


def row(role, actions, source, inherited_from=None):
    return {
        "role_id": role.pk,
        "role_name": role.name,
        "is_built_in": role.is_built_in,
        "actions": actions,
        "source": source,
        "inherited_from": inherited_from,
    }


def custom_rows(response):
    return {entry["role_name"]: entry for entry in response.json() if not entry["is_built_in"]}


@pytest.fixture
def admin_in_acme(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.mark.django_db
def test_lists_every_role_with_its_actions_and_source(
    admin_in_acme, acme, beta, role_member, role_org_admin, role_viewer
):
    flow = Graph.objects.create(name="Refund bot", org=acme)
    flows = ResourceType.FLOWS.value
    support = make_role(acme, "Support", **{flows: int(READ)})
    give_rule(support, flow, READ | DELETE)
    auditor = make_role(acme, "Auditor", **{flows: int(READ | EXPORT)})
    blocked = make_role(acme, "Blocked", **{flows: int(READ)})
    give_rule(blocked, flow, 0)
    make_role(beta, "Beta support", **{flows: int(READ)})

    response = role_access(admin_in_acme, "flow", flow)

    assert response.status_code == status.HTTP_200_OK, response.content
    # Built-in roles first, by their stored Default Actions; the built-in Superadmin is no
    # row, and no role of another organization is either.
    assert response.json() == [
        row(role_member, ["read", "update", "use"], "built_in_role"),
        row(role_org_admin, ["read", "update", "delete", "export", "use"], "built_in_role"),
        row(role_viewer, ["read"], "built_in_role"),
        row(auditor, ["read", "export"], "default_actions"),
        row(blocked, [], "own"),
        row(support, ["read", "delete"], "own"),
    ]


@pytest.mark.django_db
def test_file_reports_the_folder_it_inherits_from(admin_in_acme, acme):
    files = ResourceType.FILES.value
    reports, first_quarter, sales = store(acme, "reports/", "reports/q1/", "reports/q1/sales.csv")
    support = make_role(acme, "Support", **{files: int(READ)})
    # Create on a folder says "something may be put into it"; a file never takes it.
    give_rule(support, reports, READ | EXPORT | CREATE)
    auditor = make_role(acme, "Auditor", **{files: int(READ)})
    give_rule(auditor, reports, READ | UPDATE)
    give_rule(auditor, first_quarter, READ)
    owner = make_role(acme, "Owner", **{files: int(READ)})
    give_rule(owner, reports, READ)
    give_rule(owner, sales, READ | DELETE)
    newcomer = make_role(acme, "Newcomer", **{files: int(READ | CREATE)})

    response = role_access(admin_in_acme, "file", sales)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert custom_rows(response) == {
        "Auditor": row(auditor, ["read"], "inherited", "reports/q1/"),
        "Newcomer": row(newcomer, ["read"], "default_actions"),
        "Owner": row(owner, ["read", "delete"], "own"),
        "Support": row(support, ["read", "export"], "inherited", "reports/"),
    }


@pytest.mark.django_db
@pytest.mark.parametrize("kind_code", [*ROUTES, "file"])
def test_needs_view_on_the_item_and_view_on_roles(django_user_model, acme, kind_code):
    make_item = ITEM_FACTORIES[kind_code]
    visible, hidden = make_item(acme, "visible.txt"), make_item(acme, "hidden.txt")
    resource_type = resource_type_of(kind_code)
    support = make_role(acme, "Support", **{resource_type: int(READ)})
    give_rule(support, hidden, 0)
    lead = make_role(acme, "Support lead", **{resource_type: int(READ), ROLES: int(READ)})
    support_client = member_client(django_user_model, support, acme)

    hidden_answer = role_access(support_client, kind_code, hidden)
    missing_answer = role_access(support_client, kind_code)
    without_roles = role_access(support_client, kind_code, visible)
    with_both = role_access(member_client(django_user_model, lead, acme), kind_code, visible)

    # Asked before roles are: a hidden item is a 404 to a caller who cannot read roles either.
    assert hidden_answer.status_code == status.HTTP_404_NOT_FOUND, hidden_answer.content
    assert missing_answer.status_code == status.HTTP_404_NOT_FOUND, missing_answer.content
    assert body_without_reference(hidden_answer, kind_code, hidden) == body_without_reference(
        missing_answer, kind_code
    )
    assert without_roles.status_code == status.HTTP_403_FORBIDDEN, without_roles.content
    assert with_both.status_code == status.HTTP_200_OK, with_both.content
    assert custom_rows(with_both)["Support"]["source"] == "default_actions"


@pytest.mark.django_db
def test_binned_or_foreign_item_answers_like_a_missing_one(admin_in_acme, acme, beta):
    binned = Graph.objects.create(name="Old bot", org=acme)
    move_to_recycle_bin(binned, None)
    foreign = Graph.objects.create(name="Beta bot", org=beta)

    missing = role_access(admin_in_acme, "flow")
    answers = [role_access(admin_in_acme, "flow", item) for item in (binned, foreign)]

    assert missing.status_code == status.HTTP_404_NOT_FOUND, missing.content
    assert [(answer.status_code, answer.json()) for answer in answers] == [
        (missing.status_code, missing.json())
    ] * 2


@pytest.mark.django_db
# The same count with one role or four: the request, the item, the roles, the rules. The
# flow's own payload prefetches are left out.
@pytest.mark.parametrize(("kind_code", "query_count"), [("flow", 6), ("file", 6)])
def test_uses_a_constant_number_of_queries(
    django_assert_num_queries, admin_in_acme, acme, kind_code, query_count
):
    resource_type = resource_type_of(kind_code)
    if kind_code == "file":
        folder, item = store(acme, "reports/", "reports/sales.csv")
    else:
        folder, item = None, ITEM_FACTORIES[kind_code](acme, "Refund bot")
    make_role(acme, "Role 0", **{resource_type: int(READ)})
    with django_assert_num_queries(query_count):
        assert role_access(admin_in_acme, kind_code, item).status_code == status.HTTP_200_OK

    for number in range(1, 4):
        role = make_role(acme, f"Role {number}", **{resource_type: int(READ)})
        give_rule(role, item, READ | DELETE)
        if folder is not None:
            give_rule(role, folder, READ)
    with django_assert_num_queries(query_count):
        response = role_access(admin_in_acme, kind_code, item)

    assert len(custom_rows(response)) == 4


@pytest.mark.django_db
def test_shared_built_in_tool_reports_no_delete(admin_in_acme, acme, role_org_admin):
    tool = make_python_tool("Built-in search", built_in=True)
    make_role(acme, "Support", **{ResourceType.TOOLS.value: int(READ | DELETE)})

    response = role_access(admin_in_acme, "python_tool", tool)

    assert response.status_code == status.HTTP_200_OK, response.content
    actions = {entry["role_name"]: entry["actions"] for entry in response.json()}
    # Org Admin and Support hold Delete on tools by default; no one deletes a shared tool.
    assert actions[role_org_admin.name] == ["read", "update", "export"]
    assert actions["Support"] == ["read"]
    assert not any("delete" in held for held in actions.values())


def key_client(raw_key, org):
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


def plugin_credential_client(user, org):
    """A client whose credential is a plugin's: what `is_plugin_credential` recognises."""
    client = client_of(user, org)
    client.force_authenticate(user=user, token=SimpleNamespace(is_plugin_credential=True))
    return client


CREDENTIALS = {
    "user_key": lambda issue_api_key, user, org: key_client(
        issue_api_key(user=user, org=org)[0], org
    ),
    "system_key": lambda issue_api_key, user, org: key_client(issue_api_key()[0], org),
    "plugin_credential": lambda issue_api_key, user, org: plugin_credential_client(user, org),
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("credential", "expected_status"),
    [
        ("user_key", status.HTTP_200_OK),
        ("system_key", status.HTTP_403_FORBIDDEN),
        ("plugin_credential", status.HTTP_403_FORBIDDEN),
    ],
)
def test_credentials_are_held_as_on_the_role_endpoints(
    issue_api_key, admin_acme, acme, credential, expected_status
):
    flow = Graph.objects.create(name="Refund bot", org=acme)
    client = CREDENTIALS[credential](issue_api_key, admin_acme, acme)

    response = role_access(client, "flow", flow)

    assert response.status_code == expected_status, response.content
