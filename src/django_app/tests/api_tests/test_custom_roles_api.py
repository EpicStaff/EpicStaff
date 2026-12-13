import pytest
from rest_framework import status
from rest_framework.test import APIClient

from rbac.models import (
    Organization,
    OrganizationUser,
    Role,
    RoleFlowEntityPermission,
    RolePermission,
)
from rbac.models.enums import BuiltInRole, Permission
from tables.models import Graph


@pytest.fixture
def role_org_admin(db):
    return Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )


@pytest.fixture
def role_member(db):
    return Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)


@pytest.fixture
def role_viewer(db):
    return Role.objects.get(name=BuiltInRole.VIEWER, is_built_in=True, org__isnull=True)


@pytest.fixture
def auth_client():
    def _make(user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    return _make


@pytest.fixture
def acme(db):
    return Organization.objects.create(name="Acme-api")


@pytest.fixture
def beta(db):
    return Organization.objects.create(name="Beta-api")


@pytest.fixture
def admin_acme(db, django_user_model, acme, role_org_admin):
    user = django_user_model.objects.create_user(
        email="admin-acme@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role_org_admin)
    return user


@pytest.fixture
def member_only(db, django_user_model, acme, role_member):
    user = django_user_model.objects.create_user(
        email="member-only@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role_member)
    return user


@pytest.mark.django_db
def test_list_denied_without_roles_permission(auth_client, member_only):
    resp = auth_client(member_only).get("/api/admin/roles/")
    assert resp.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.django_db
def test_list_returns_builtins_and_results_shape(auth_client, admin_acme, acme):
    Role.objects.create(name="Billing", org=acme, is_built_in=False)
    body = auth_client(admin_acme).get("/api/admin/roles/").json()
    assert {"built_in_roles", "results", "count"}.issubset(body.keys())
    builtin_names = {r["name"] for r in body["built_in_roles"]}
    assert {"Superadmin", "Org Admin", "Member", "Viewer"} == builtin_names
    assert body["results"][0]["name"] == "Billing"
    assert body["results"][0]["org"] == {"id": acme.id, "name": "Acme-api"}


@pytest.mark.django_db
@pytest.mark.parametrize("parameter", ["org_ids", "assignable_org_ids"])
def test_asking_for_an_org_without_roles_access_fails_loud(auth_client, admin_acme, beta, parameter):
    resp = auth_client(admin_acme).get(f"/api/admin/roles/?{parameter}={beta.id}")
    assert resp.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.django_db
def test_create_role(auth_client, admin_acme, acme):
    payload = {
        "org_id": acme.id,
        "name": "Billing Manager",
        "description": "manage billing",
        "permissions": [{"resource_type": "secrets", "actions": ["read", "use"]}],
    }
    resp = auth_client(admin_acme).post("/api/admin/roles/", payload, format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["name"] == "Billing Manager"


@pytest.mark.django_db
def test_create_role_escalation_denied(auth_client, django_user_model, acme):
    manager_role = Role.objects.create(name="RoleMgr-api", org=acme, is_built_in=False)
    RolePermission.objects.create(
        role=manager_role,
        resource_type="roles",
        permissions=int(
            Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE
        ),
    )
    manager = django_user_model.objects.create_user(
        email="mgr-api@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=manager, org=acme, role=manager_role)
    payload = {
        "org_id": acme.id,
        "name": "Escalate",
        "permissions": [{"resource_type": "secrets", "actions": ["read"]}],
    }
    resp = auth_client(manager).post("/api/admin/roles/", payload, format="json")
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert resp.json()["code"] == "permission_escalation_denied"


@pytest.mark.django_db
def test_update_builtin_is_403(auth_client, admin_acme, role_member):
    resp = auth_client(admin_acme).patch(
        f"/api/admin/roles/{role_member.id}/", {"name": "X"}, format="json"
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert resp.json()["code"] == "built_in_role_immutable"


@pytest.mark.django_db
def test_delete_dry_run_then_real(
    auth_client, admin_acme, acme, role_viewer, django_user_model
):
    custom = Role.objects.create(name="Temp-api", org=acme, is_built_in=False)
    victim = django_user_model.objects.create_user(
        email="victim-api@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=victim, org=acme, role=custom)

    dry = auth_client(admin_acme).delete(f"/api/admin/roles/{custom.id}/?dry_run=true")
    assert dry.status_code == status.HTTP_200_OK
    assert dry.json()["assigned_count"] == 1
    assert Role.objects.filter(pk=custom.id).exists()

    real = auth_client(admin_acme).delete(f"/api/admin/roles/{custom.id}/")
    assert real.status_code == status.HTTP_200_OK
    assert real.json()["reassigned_count"] == 1
    assert not Role.objects.filter(pk=custom.id).exists()
    assert OrganizationUser.objects.get(user=victim, org=acme).role_id == role_viewer.id


@pytest.mark.django_db
def test_delete_own_role_403(auth_client, django_user_model, acme):
    """A caller holding the role cannot delete it — the delete would reassign
    them to Viewer. The dry-run refuses identically, so the preview never
    promises a delete the real call rejects."""
    own = Role.objects.create(name="SelfHeld-api", org=acme, is_built_in=False)
    RolePermission.objects.create(
        role=own,
        resource_type="roles",
        permissions=int(
            Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE
        ),
    )
    holder = django_user_model.objects.create_user(
        email="selfheld-api@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=holder, org=acme, role=own)

    for url in (
        f"/api/admin/roles/{own.id}/",
        f"/api/admin/roles/{own.id}/?dry_run=true",
    ):
        resp = auth_client(holder).delete(url)
        assert resp.status_code == status.HTTP_403_FORBIDDEN, url
        assert resp.json()["code"] == "cannot_delete_own_role", url
    assert Role.objects.filter(pk=own.id).exists()


@pytest.mark.django_db
def test_list_excludes_orgs_without_roles_read(
    auth_client, django_user_model, role_org_admin, role_member, acme, beta
):
    user = django_user_model.objects.create_user(
        email="cross-iso@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(
        user=user, org=acme, role=role_org_admin
    )  # ROLES CRUD in acme
    OrganizationUser.objects.create(
        user=user, org=beta, role=role_member
    )  # no ROLES in beta
    Role.objects.create(name="AcmeCustom", org=acme, is_built_in=False)
    Role.objects.create(name="BetaCustom", org=beta, is_built_in=False)
    body = auth_client(user).get("/api/admin/roles/").json()
    names = [r["name"] for r in body["results"]]
    assert "AcmeCustom" in names
    assert "BetaCustom" not in names


@pytest.mark.django_db
def test_create_with_create_but_no_read_returns_201(
    auth_client, django_user_model, acme
):
    # Regression (final-review I1): a role granting ROLES=CREATE without READ
    # must not 404 a committed create when the response is built.
    mgr_role = Role.objects.create(name="CreatorOnly", org=acme, is_built_in=False)
    RolePermission.objects.create(
        role=mgr_role, resource_type="roles", permissions=int(Permission.CREATE)
    )
    user = django_user_model.objects.create_user(
        email="creator-only@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=mgr_role)
    resp = auth_client(user).post(
        "/api/admin/roles/",
        {"org_id": acme.id, "name": "MadeByCreator", "permissions": []},
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["name"] == "MadeByCreator"


@pytest.fixture
def superadmin_roles_api(db, django_user_model):
    return django_user_model.objects.create_user(
        email="sa-roles-count@example.com",
        password="StrongPass123!",
        is_superadmin=True,
    )


def _holder(django_user_model, org, role, email):
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


def _named(body, name):
    return next(role for role in body["built_in_roles"] if role["name"] == name)


# ---- the no-leak rule: a built-in count never reaches past readable orgs ----
#
# This is the test that fails if the scope is ever widened by accident.


@pytest.mark.django_db
def test_builtin_count_covers_only_orgs_the_caller_can_read_roles_in(
    auth_client, admin_acme, acme, beta, role_member, django_user_model
):
    _holder(django_user_model, acme, role_member, "leak-acme@example.com")
    _holder(django_user_model, beta, role_member, "leak-beta@example.com")

    body = auth_client(admin_acme).get("/api/admin/roles/").json()
    member = _named(body, "Member")

    # admin_acme is Org Admin of Acme only, so Beta contributes nothing and is
    # not named anywhere in the response.
    assert member["assigned_count"] == 1
    assert member["assigned_by_org"] == [
        {"org": {"id": acme.id, "name": "Acme-api"}, "count": 1}
    ]
    assert beta.id not in [entry["org"]["id"] for entry in member["assigned_by_org"]]


@pytest.mark.django_db
def test_builtin_count_reflects_real_holders(
    auth_client, admin_acme, acme, role_member, django_user_model
):
    _holder(django_user_model, acme, role_member, "real-1@example.com")
    _holder(django_user_model, acme, role_member, "real-2@example.com")

    body = auth_client(admin_acme).get("/api/admin/roles/").json()

    assert _named(body, "Member")["assigned_count"] == 2
    # admin_acme itself holds the built-in Org Admin role in Acme.
    assert _named(body, "Org Admin")["assigned_count"] == 1


@pytest.mark.django_db
@pytest.mark.parametrize("parameter", ["org_ids", "assignable_org_ids"])
def test_builtin_count_is_narrowed_by_the_org_filter(
    auth_client, superadmin_roles_api, acme, beta, role_member, django_user_model, parameter
):
    _holder(django_user_model, acme, role_member, "narrow-acme@example.com")
    _holder(django_user_model, beta, role_member, "narrow-beta-1@example.com")
    _holder(django_user_model, beta, role_member, "narrow-beta-2@example.com")
    client = auth_client(superadmin_roles_api)

    unfiltered = _named(client.get("/api/admin/roles/").json(), "Member")
    filtered = _named(client.get(f"/api/admin/roles/?{parameter}={beta.id}").json(), "Member")

    assert unfiltered["assigned_count"] == 3
    assert filtered["assigned_count"] == 2
    assert [entry["org"]["id"] for entry in filtered["assigned_by_org"]] == [beta.id]


@pytest.mark.django_db
def test_superadmin_caller_sees_every_org_in_the_breakdown(
    auth_client, superadmin_roles_api, acme, beta, role_member, django_user_model
):
    _holder(django_user_model, acme, role_member, "all-acme@example.com")
    _holder(django_user_model, beta, role_member, "all-beta@example.com")

    body = auth_client(superadmin_roles_api).get("/api/admin/roles/").json()
    member = _named(body, "Member")

    assert member["assigned_count"] == 2
    assert [entry["org"]["id"] for entry in member["assigned_by_org"]] == [
        acme.id,
        beta.id,
    ]


@pytest.mark.django_db
def test_superadmin_builtin_row_reports_no_count(
    auth_client, admin_acme, acme, django_user_model
):
    sa_role = Role.objects.get(
        name=BuiltInRole.SUPERADMIN, is_built_in=True, org__isnull=True
    )
    _holder(django_user_model, acme, sa_role, "bootstrap-sa@example.com")

    body = auth_client(admin_acme).get("/api/admin/roles/").json()
    superadmin_row = _named(body, "Superadmin")

    assert superadmin_row["assigned_count"] == 0
    assert superadmin_row["assigned_by_org"] == []


# ---- custom roles: one entry, their own org ----


@pytest.mark.django_db
def test_custom_role_breakdown_names_its_own_org(
    auth_client, admin_acme, acme, django_user_model
):
    billing = Role.objects.create(name="Billing-count-api", org=acme, is_built_in=False)
    _holder(django_user_model, acme, billing, "custom-holder@example.com")

    body = auth_client(admin_acme).get("/api/admin/roles/").json()
    row = next(role for role in body["results"] if role["name"] == "Billing-count-api")

    assert row["assigned_count"] == 1
    assert row["assigned_by_org"] == [
        {"org": {"id": acme.id, "name": "Acme-api"}, "count": 1}
    ]


@pytest.mark.django_db
def test_retrieve_returns_the_breakdown(
    auth_client, admin_acme, acme, role_member, django_user_model
):
    _holder(django_user_model, acme, role_member, "retrieve-holder@example.com")

    body = auth_client(admin_acme).get(f"/api/admin/roles/{role_member.id}/").json()

    assert body["assigned_count"] == 1
    assert body["assigned_by_org"] == [
        {"org": {"id": acme.id, "name": "Acme-api"}, "count": 1}
    ]


@pytest.mark.django_db
def test_create_response_carries_an_empty_breakdown(auth_client, admin_acme, acme):
    resp = auth_client(admin_acme).post(
        "/api/admin/roles/",
        {"org_id": acme.id, "name": "FreshRole-count", "permissions": []},
        format="json",
    )

    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["assigned_count"] == 0
    assert resp.json()["assigned_by_org"] == []


# ---- QA: writes must not confirm a role the read surface denies ----


@pytest.fixture
def admin_beta_member_acme(
    db, django_user_model, acme, beta, role_org_admin, role_member
):
    """Org Admin of beta (clears the ROLES door gate) and a plain Member of
    acme (no ROLES bits there) — the caller shape from the QA report."""
    user = django_user_model.objects.create_user(
        email="admin-beta-member-acme@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=beta, role=role_org_admin)
    OrganizationUser.objects.create(user=user, org=acme, role=role_member)
    return user


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["get", "patch", "delete"])
@pytest.mark.parametrize(
    "caller",
    ["admin_acme", "admin_beta_member_acme"],
    ids=["other-orgs-admin", "member-without-roles-bits-there"],
)
def test_a_role_the_caller_cannot_read_is_not_found_for_every_verb(request, auth_client, beta, acme, caller, method):
    """QA reported GET answering 404 while PATCH answered 403, confirming an id the
    read surface denies. Every verb must look the same."""
    org = beta if caller == "admin_acme" else acme
    target = Role.objects.create(name="Hidden-api", org=org, is_built_in=False)
    client = auth_client(request.getfixturevalue(caller))

    resp = getattr(client, method)(f"/api/admin/roles/{target.id}/", {"name": "X"}, format="json")

    assert resp.status_code == status.HTTP_404_NOT_FOUND
    assert resp.json()["code"] == "role_not_found"
    assert Role.objects.get(pk=target.id).name == "Hidden-api"


@pytest.mark.django_db
def test_patch_role_with_read_but_no_update_is_403(
    auth_client, django_user_model, acme, beta, role_org_admin
):
    """READ makes the role visible, so a missing UPDATE stays an honest 403.

    The caller is Org Admin of beta so the coarse door gate passes on UPDATE;
    the 403 therefore comes from the per-org check in RoleManagementService,
    which is the branch under test.
    """
    reader_role = Role.objects.create(
        name="ReaderOnly-api", org=acme, is_built_in=False
    )
    RolePermission.objects.create(
        role=reader_role, resource_type="roles", permissions=int(Permission.READ)
    )
    reader = django_user_model.objects.create_user(
        email="reader-only-api@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=reader, org=beta, role=role_org_admin)
    OrganizationUser.objects.create(user=reader, org=acme, role=reader_role)
    target = Role.objects.create(name="Visible-api", org=acme, is_built_in=False)

    resp = auth_client(reader).patch(
        f"/api/admin/roles/{target.id}/", {"name": "X"}, format="json"
    )

    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert resp.json()["code"] == "permission_denied"


# ---- ?assignable_org_ids= : only roles the caller may actually assign ----
#
# Same response shape as the unfiltered call; the parameter is opt-in so the
# Roles management list is unaffected. Parsed exactly like ?org_ids=.

ROLES_URL = "/api/admin/roles/"


def _names(payload, key):
    return {row["name"] for row in payload[key]}


@pytest.fixture
def member_manager(db, django_user_model, acme, beta, role_org_admin):
    """Delegated admin of acme holding only the admin resources, plus Org Admin
    of beta so the door gate passes."""
    role = Role.objects.create(name="Member Manager-af", org=acme, is_built_in=False)
    for resource in ("memberships", "roles"):
        RolePermission.objects.create(
            role=role,
            resource_type=resource,
            permissions=int(
                Permission.CREATE
                | Permission.READ
                | Permission.UPDATE
                | Permission.DELETE
            ),
        )
    user = django_user_model.objects.create_user(
        email="member-manager-af@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=beta, role=role_org_admin)
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return user


@pytest.mark.django_db
def test_assignable_filter_excludes_every_built_in_for_an_admin_only_role(
    auth_client, member_manager, acme
):
    """An admin-only role holds none of the workspace bits the built-ins grant,
    so all four are filtered out — the visible form of the accepted consequence
    that such a role cannot onboard anyone.

    Its own role is still offered: equal bits are within the ceiling.
    """
    resp = auth_client(member_manager).get(f"{ROLES_URL}?assignable_org_ids={acme.id}")

    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()
    assert body["built_in_roles"] == []
    assert _names(body, "results") == {"Member Manager-af"}


@pytest.mark.django_db
def test_assignable_filter_excludes_the_superadmin_role(auth_client, admin_acme, acme):
    """The Superadmin role carries zero permission rows, so the ceiling alone
    would consider it assignable — only the structural guard removes it."""
    resp = auth_client(admin_acme).get(f"{ROLES_URL}?assignable_org_ids={acme.id}")

    names = _names(resp.json(), "built_in_roles")
    assert "Superadmin" not in names
    assert {"Org Admin", "Member", "Viewer"} <= names


@pytest.mark.django_db
def test_assignable_filter_unions_across_requested_orgs(
    auth_client, django_user_model, acme, beta, role_org_admin
):
    """Org Admin of acme, roles-reader in beta. A built-in is included when it
    is assignable in at least one requested org, matching how ?org_ids= unions."""
    reader = Role.objects.create(name="Roles Reader-af", org=beta, is_built_in=False)
    RolePermission.objects.create(
        role=reader, resource_type="roles", permissions=int(Permission.READ)
    )
    user = django_user_model.objects.create_user(
        email="union-af@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role_org_admin)
    OrganizationUser.objects.create(user=user, org=beta, role=reader)
    client = auth_client(user)

    both = client.get(f"{ROLES_URL}?assignable_org_ids={acme.id},{beta.id}").json()
    beta_only = client.get(f"{ROLES_URL}?assignable_org_ids={beta.id}").json()

    assert "Org Admin" in _names(both, "built_in_roles")
    assert "Org Admin" not in _names(beta_only, "built_in_roles")


@pytest.mark.django_db
def test_assignable_filter_compares_custom_roles_against_their_own_org(
    auth_client, django_user_model, acme, beta, role_org_admin
):
    """Every custom role belongs to one org, so each is compared there."""
    reader = Role.objects.create(name="Roles Reader-af2", org=beta, is_built_in=False)
    RolePermission.objects.create(
        role=reader, resource_type="roles", permissions=int(Permission.READ)
    )
    user = django_user_model.objects.create_user(
        email="own-org-af@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role_org_admin)
    OrganizationUser.objects.create(user=user, org=beta, role=reader)

    in_acme = Role.objects.create(name="Acme Helper-af", org=acme, is_built_in=False)
    RolePermission.objects.create(
        role=in_acme, resource_type="flows", permissions=int(Permission.READ)
    )
    in_beta = Role.objects.create(name="Beta Power-af", org=beta, is_built_in=False)
    RolePermission.objects.create(
        role=in_beta, resource_type="flows", permissions=int(Permission.CREATE)
    )

    body = (
        auth_client(user)
        .get(f"{ROLES_URL}?assignable_org_ids={acme.id},{beta.id}")
        .json()
    )

    names = _names(body, "results")
    assert "Acme Helper-af" in names  # within the caller's acme bits
    assert "Beta Power-af" not in names  # above the caller's beta bits


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("caller", "assignable"),
    [("admin_acme", False), ("superadmin_user", True)],
    ids=["no-filter", "superadmin-is-never-filtered"],
)
def test_every_built_in_is_listed_when_nothing_filters_it(request, auth_client, acme, caller, assignable):
    query = f"?assignable_org_ids={acme.id}" if assignable else ""
    plain = auth_client(request.getfixturevalue(caller)).get(ROLES_URL).json()

    body = auth_client(request.getfixturevalue(caller)).get(ROLES_URL + query).json()

    assert _names(body, "built_in_roles") == {"Superadmin", "Org Admin", "Member", "Viewer"}
    # The filter is opt-in and leaves the response shape alone.
    assert set(body) == set(plain)


@pytest.mark.django_db
def test_assignable_filter_non_integer_is_400(auth_client, admin_acme):
    resp = auth_client(admin_acme).get(f"{ROLES_URL}?assignable_org_ids=abc")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert resp.json()["code"] == "org_context_required"


@pytest.mark.django_db
def test_assignable_org_ids_supersedes_org_ids(auth_client, member_manager, acme, beta):
    """When both are given the assignable parameter defines the scope, so the
    result is the filtered one rather than beta's unfiltered rows."""
    resp = auth_client(member_manager).get(
        f"{ROLES_URL}?org_ids={beta.id}&assignable_org_ids={acme.id}"
    )

    assert resp.status_code == status.HTTP_200_OK
    assert resp.json()["built_in_roles"] == []


# ---- ?search= : case-insensitive text search on custom roles ----


@pytest.mark.django_db
def test_search_filters_custom_roles_by_name(auth_client, admin_acme, acme):
    Role.objects.create(name="Billing Manager", org=acme, is_built_in=False)
    Role.objects.create(name="Deploy Operator", org=acme, is_built_in=False)

    body = auth_client(admin_acme).get(f"{ROLES_URL}?search=billing").json()

    custom_names = {r["name"] for r in body["results"]}
    assert "Billing Manager" in custom_names
    assert "Deploy Operator" not in custom_names


@pytest.mark.django_db
def test_search_filters_custom_roles_by_description(auth_client, admin_acme, acme):
    Role.objects.create(
        name="Auditor", description="Read-only access to billing data", org=acme, is_built_in=False
    )
    Role.objects.create(
        name="Deployer", description="Push to production", org=acme, is_built_in=False
    )

    body = auth_client(admin_acme).get(f"{ROLES_URL}?search=billing").json()

    custom_names = {r["name"] for r in body["results"]}
    assert "Auditor" in custom_names
    assert "Deployer" not in custom_names


@pytest.mark.django_db
@pytest.mark.parametrize("term", ["BILLING", "Billing", "billing"])
def test_search_is_case_insensitive(auth_client, admin_acme, acme, term):
    Role.objects.create(name="Billing Manager", org=acme, is_built_in=False)

    body = auth_client(admin_acme).get(f"{ROLES_URL}?search={term}").json()
    assert len(body["results"]) == 1
    assert body["results"][0]["name"] == "Billing Manager"


@pytest.mark.django_db
def test_search_filters_built_in_roles_too(auth_client, admin_acme, acme):
    """Search applies to both custom and built-in roles."""
    Role.objects.create(name="Custom Thing", org=acme, is_built_in=False)

    body = auth_client(admin_acme).get(f"{ROLES_URL}?search=admin").json()

    assert body["results"] == []
    builtin_names = {r["name"] for r in body["built_in_roles"]}
    assert "Org Admin" in builtin_names
    # Search reads descriptions too: Member's says "no organization administration", so
    # Viewer is the built-in role that says nothing of "admin".
    assert "Viewer" not in builtin_names

    body_none = auth_client(admin_acme).get(f"{ROLES_URL}?search=nonexistent").json()
    assert body_none["results"] == []
    assert body_none["built_in_roles"] == []


@pytest.mark.django_db
def test_search_with_empty_string_returns_all(auth_client, admin_acme, acme):
    Role.objects.create(name="Alpha", org=acme, is_built_in=False)
    Role.objects.create(name="Bravo", org=acme, is_built_in=False)

    body = auth_client(admin_acme).get(f"{ROLES_URL}?search=").json()

    assert len(body["results"]) == 2


@pytest.mark.django_db
def test_search_handles_null_description(auth_client, admin_acme, acme):
    """Roles with description=None must not crash the icontains filter."""
    Role.objects.create(name="NoDesc", description=None, org=acme, is_built_in=False)
    Role.objects.create(name="HasDesc", description="billing info", org=acme, is_built_in=False)

    body = auth_client(admin_acme).get(f"{ROLES_URL}?search=billing").json()

    custom_names = {r["name"] for r in body["results"]}
    assert "HasDesc" in custom_names
    assert "NoDesc" not in custom_names


@pytest.mark.django_db
def test_search_combines_with_org_ids(auth_client, superadmin_roles_api, acme, beta):
    Role.objects.create(name="Billing Acme", org=acme, is_built_in=False)
    Role.objects.create(name="Billing Beta", org=beta, is_built_in=False)
    client = auth_client(superadmin_roles_api)

    body = client.get(f"{ROLES_URL}?search=billing&org_ids={acme.id}").json()

    custom_names = {r["name"] for r in body["results"]}
    assert "Billing Acme" in custom_names
    assert "Billing Beta" not in custom_names


# ---- Default Actions, the new-items checkbox and own rules on items ----


def _stored_flow_rules(role):
    return dict(
        RoleFlowEntityPermission.objects.filter(role=role).values_list("graph_id", "permissions")
    )


def _permissions_of(body):
    return {entry["resource_type"]: entry for entry in body["permissions"]}


@pytest.mark.django_db
def test_patch_role_with_entity_permission_changes(auth_client, admin_acme, acme):
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    hidden_bot = Graph.objects.create(name="Hidden bot", org=acme)
    role = Role.objects.create(name="Support-api", org=acme, is_built_in=False)
    client = auth_client(admin_acme)

    resp = client.patch(
        f"{ROLES_URL}{role.id}/",
        {
            "permissions": [
                {"resource_type": "flows", "actions": ["read"], "auto_grant_new_entities": False},
                {"resource_type": "agents", "actions": ["read", "update"]},
            ],
            "entity_permission_changes": [
                {"entity_kind": "flow", "entity_id": refund_bot.id, "actions": ["read", "update"]},
                {"entity_kind": "flow", "entity_id": hidden_bot.id, "actions": []},
            ],
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_200_OK
    assert _stored_flow_rules(role) == {refund_bot.id: 6, hidden_bot.id: 0}
    flows_row = RolePermission.objects.get(role=role, resource_type="flows")
    assert (flows_row.permissions, flows_row.allowed_permissions) == (2, 6)
    for body in (resp.json(), client.get(f"{ROLES_URL}{role.id}/").json()):
        assert _permissions_of(body) == {
            "flows": {
                "resource_type": "flows",
                "actions": ["read"],
                "auto_grant_new_entities": False,
            },
            "agents": {
                "resource_type": "agents",
                "actions": ["read", "update"],
                "auto_grant_new_entities": True,
            },
        }

    resp = client.patch(
        f"{ROLES_URL}{role.id}/",
        {
            "entity_permission_changes": [
                {"entity_kind": "flow", "entity_id": refund_bot.id, "actions": None}
            ]
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_200_OK
    assert _stored_flow_rules(role) == {hidden_bot.id: 0}
    assert RolePermission.objects.get(role=role, resource_type="flows").allowed_permissions == 2


@pytest.mark.django_db
def test_create_role_with_the_new_items_checkbox_off(auth_client, admin_acme, acme):
    resp = auth_client(admin_acme).post(
        ROLES_URL,
        {
            "org_id": acme.id,
            "name": "Support-api",
            "permissions": [
                {"resource_type": "flows", "actions": ["read"], "auto_grant_new_entities": False}
            ],
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_201_CREATED
    assert _permissions_of(resp.json())["flows"]["auto_grant_new_entities"] is False
    row = RolePermission.objects.get(role_id=resp.json()["id"], resource_type="flows")
    assert (row.permissions, row.allowed_permissions, row.auto_grant_new_entities) == (2, 2, False)


@pytest.mark.django_db
def test_type_with_no_actions_is_still_listed_while_its_checkbox_is_off(
    auth_client, admin_acme, acme
):
    role = Role.objects.create(name="Support-api", org=acme, is_built_in=False)
    client = auth_client(admin_acme)
    client.patch(
        f"{ROLES_URL}{role.id}/",
        {
            "permissions": [
                {"resource_type": "flows", "actions": ["read"], "auto_grant_new_entities": False},
                {"resource_type": "agents", "actions": ["read"]},
            ]
        },
        format="json",
    )

    resp = client.patch(
        f"{ROLES_URL}{role.id}/",
        {"permissions": [], "keep_existing_item_actions": True},
        format="json",
    )

    assert resp.status_code == status.HTTP_200_OK
    assert resp.json()["permissions"] == [
        {"resource_type": "flows", "actions": [], "auto_grant_new_entities": False}
    ]


@pytest.fixture
def role_with_flows_files_and_roles(acme):
    """A custom role holding a type with the new-items setting, files (per-item rules, no
    setting) and an admin type (neither)."""
    role = Role.objects.create(name="Support-api", org=acme, is_built_in=False)
    RolePermission.objects.create(
        role=role, resource_type="flows", permissions=2, allowed_permissions=2,
        auto_grant_new_entities=False,
    )
    RolePermission.objects.create(
        role=role, resource_type="files", permissions=3, allowed_permissions=3
    )
    RolePermission.objects.create(
        role=role, resource_type="roles", permissions=2, allowed_permissions=2
    )
    return role


@pytest.mark.django_db
def test_only_a_type_that_has_the_new_items_setting_carries_it(
    auth_client, admin_acme, role_with_flows_files_and_roles
):
    role = role_with_flows_files_and_roles

    body = auth_client(admin_acme).get(f"{ROLES_URL}{role.id}/").json()

    assert _permissions_of(body) == {
        "flows": {"resource_type": "flows", "actions": ["read"], "auto_grant_new_entities": False},
        "files": {"resource_type": "files", "actions": ["create", "read"]},
        "roles": {"resource_type": "roles", "actions": ["read"]},
    }


@pytest.mark.django_db
def test_role_read_and_saved_back_unchanged_is_accepted_and_changes_nothing(
    auth_client, admin_acme, role_with_flows_files_and_roles
):
    role = role_with_flows_files_and_roles
    client = auth_client(admin_acme)
    stored = lambda: list(
        RolePermission.objects.filter(role=role)
        .order_by("id")
        .values("id", "resource_type", "permissions", "allowed_permissions", "auto_grant_new_entities")
    )
    stored_before = stored()
    received = client.get(f"{ROLES_URL}{role.id}/").json()

    resp = client.patch(
        f"{ROLES_URL}{role.id}/", {"permissions": received["permissions"]}, format="json"
    )

    assert resp.status_code == status.HTTP_200_OK, resp.json()
    assert resp.json()["permissions"] == received["permissions"]
    assert stored() == stored_before


@pytest.mark.django_db
def test_rule_on_another_organizations_flow_is_refused_as_not_found(
    auth_client, admin_acme, acme, beta
):
    foreign_flow = Graph.objects.create(name="Foreign bot", org=beta)
    role = Role.objects.create(name="Support-api", org=acme, is_built_in=False)

    resp = auth_client(admin_acme).patch(
        f"{ROLES_URL}{role.id}/",
        {
            "name": "Renamed-api",
            "entity_permission_changes": [
                {"entity_kind": "flow", "entity_id": foreign_flow.id, "actions": ["read"]}
            ],
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert resp.json()["errors"] == [
        {
            "field": "entity_permission_changes",
            "value": {"entity_kind": "flow", "entity_id": foreign_flow.id},
            "reason": "Not found.",
        }
    ]
    assert _stored_flow_rules(role) == {}
    assert Role.objects.get(pk=role.id).name == "Support-api"


@pytest.mark.django_db
def test_default_actions_without_view_are_refused(auth_client, admin_acme, acme):
    role = Role.objects.create(name="Support-api", org=acme, is_built_in=False)

    resp = auth_client(admin_acme).patch(
        f"{ROLES_URL}{role.id}/",
        {"permissions": [{"resource_type": "flows", "actions": ["update"]}]},
        format="json",
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert [(error["field"], error["reason"]) for error in resp.json()["errors"]] == [
        ("permissions", "Edit cannot be given without View.")
    ]
    assert not RolePermission.objects.filter(role=role).exists()
