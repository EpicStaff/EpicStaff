from unittest.mock import MagicMock

import pytest
from rbac.access.bitmask import (
    actions_to_bitmask,
    bitmask_to_actions,
)
from rbac.access.catalog import applicable_actions_for
from rbac.access.effective import EffectivePermissions
from rbac.access.org_context import OrgContextService
from rbac.access.resolver import PermissionResolver
from rbac.exceptions import (
    OrgContextRequiredError,
    OrgDeactivatedError,
    OrgMembershipRequiredError,
)
from rbac.models import Organization, OrganizationUser, Role, RolePermission
from rbac.models.enums import BuiltInRole, Permission


@pytest.mark.parametrize(
    ("actions", "expected"),
    [
        ([], 0),
        (["read"], int(Permission.READ)),
        (["create", "read", "update"], int(Permission.CREATE | Permission.READ | Permission.UPDATE)),
    ],
)
def test_actions_to_bitmask(actions, expected):
    assert actions_to_bitmask(actions) == expected


def test_unknown_action_code_is_rejected():
    with pytest.raises(ValueError, match="Unknown action code"):
        actions_to_bitmask(["fly"])


def test_bitmask_to_actions_keeps_only_applicable_actions_in_catalog_order():
    bitmask = int(Permission.UPDATE | Permission.READ | Permission.CREATE | Permission.EXPORT)

    assert bitmask_to_actions(bitmask, applicable=["create", "read", "update", "delete"]) == [
        "create", "read", "update",
    ]


def test_effective_permissions_superadmin_can_anything():
    eff = EffectivePermissions(is_superadmin=True, role=None, by_resource={})
    assert eff.can("flows", Permission.DELETE) is True
    assert eff.can("anything", Permission.EXPORT) is True


def test_effective_permissions_non_superadmin_respects_bitmask():
    eff = EffectivePermissions(
        is_superadmin=False,
        role=None,
        by_resource={"flows": int(Permission.READ | Permission.UPDATE)},
    )
    assert eff.can("flows", Permission.READ) is True
    assert eff.can("flows", Permission.UPDATE) is True
    assert eff.can("flows", Permission.DELETE) is False
    assert eff.can("agents", Permission.READ) is False  # not in by_resource


def test_to_action_codes_superadmin_returns_star():
    eff = EffectivePermissions(is_superadmin=True, role=None, by_resource={})
    assert eff.to_action_codes() == "*"


def test_to_action_codes_non_superadmin_returns_per_resource_lists():
    eff = EffectivePermissions(
        is_superadmin=False,
        role=None,
        by_resource={
            "flows": int(Permission.READ | Permission.CREATE),
            "agents": int(Permission.READ),
        },
    )
    result = eff.to_action_codes()
    assert isinstance(result, dict)
    assert set(result["flows"]) == {"create", "read"}
    assert result["agents"] == ["read"]


# ---- Default Actions and the computed mask ----


def test_type_gate_uses_allowed_permissions():
    effective = EffectivePermissions(
        is_superadmin=False,
        role=None,
        by_resource={"flows": int(Permission.READ)},
        allowed_by_resource={"flows": int(Permission.READ | Permission.UPDATE)},
    )

    assert effective.can("flows", Permission.UPDATE) is True
    assert effective.can_by_default("flows", Permission.UPDATE) is False
    assert effective.can_by_default("flows", Permission.READ) is True
    assert effective.can("flows", Permission.DELETE) is False
    assert effective.default_mask("flows") == 2
    assert effective.default_mask("agents") == 0


def test_allowed_defaults_to_default_actions():
    effective = EffectivePermissions(
        is_superadmin=False, role=None, by_resource={"flows": int(Permission.READ)}
    )

    assert effective.allowed_by_resource == {"flows": 2}
    assert effective.can("flows", Permission.READ) is True
    assert effective.can("flows", Permission.UPDATE) is False


def test_to_action_codes_reports_allowed_actions():
    effective = EffectivePermissions(
        is_superadmin=False,
        role=None,
        by_resource={"flows": int(Permission.READ)},
        allowed_by_resource={"flows": int(Permission.READ | Permission.UPDATE)},
    )

    assert effective.to_action_codes()["flows"] == ["read", "update"]


def test_superadmin_can_by_default_anything():
    superadmin = EffectivePermissions(is_superadmin=True, role=None, by_resource={})

    assert superadmin.can_by_default("flows", Permission.CREATE) is True


@pytest.mark.parametrize(
    ("is_superadmin", "role", "expected"),
    [
        (True, None, False),
        (False, None, False),
        (False, Role(name="Built-in", is_built_in=True), False),
        (False, Role(name="Custom", is_built_in=False), True),
    ],
    ids=["superadmin", "no-role", "built-in-role", "custom-role"],
)
def test_only_a_custom_role_can_have_entity_rules(is_superadmin, role, expected):
    effective = EffectivePermissions(is_superadmin=is_superadmin, role=role, by_resource={})

    assert effective.has_entity_rules is expected


# ---- DB fixtures for resolver tests ----


@pytest.fixture
def role_org_admin(db):
    return Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )


@pytest.fixture
def role_member(db):
    return Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)


@pytest.fixture
def org_acme(db):
    return Organization.objects.create(name="Acme Inc (resolver tests)")


@pytest.fixture
def superadmin_user(db, django_user_model):
    return django_user_model.objects.create_superuser(
        email="super-resolver@example.com", password="StrongPass123!"
    )


@pytest.fixture
def org_admin_user(db, django_user_model, org_acme, role_org_admin):
    user = django_user_model.objects.create_user(
        email="admin-resolver@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_acme, role=role_org_admin)
    return user


@pytest.fixture
def member_user(db, django_user_model, org_acme, role_member):
    user = django_user_model.objects.create_user(
        email="member-resolver@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_acme, role=role_member)
    return user


@pytest.fixture
def custom_role_user(db, django_user_model, org_acme):
    """A member whose custom role holds View on flows by default and Edit on some flow."""
    role = Role.objects.create(name="Support (resolver tests)", org=org_acme, is_built_in=False)
    RolePermission.objects.create(
        role=role,
        resource_type="flows",
        permissions=int(Permission.READ),
        allowed_permissions=int(Permission.READ | Permission.UPDATE),
    )
    user = django_user_model.objects.create_user(
        email="support-resolver@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_acme, role=role)
    return user


@pytest.fixture
def resolver():
    return PermissionResolver()


# ---- Resolver tests ----


@pytest.mark.django_db
def test_resolver_superadmin_bypass(resolver, superadmin_user, org_acme):
    effective = resolver.resolve(user=superadmin_user, org_id=org_acme.id)
    assert effective.is_superadmin is True
    assert effective.can("anything", Permission.DELETE) is True


@pytest.mark.django_db
def test_resolver_org_admin_membership(resolver, org_admin_user, org_acme):
    effective = resolver.resolve(user=org_admin_user, org_id=org_acme.id)
    assert effective.is_superadmin is False
    assert effective.role.name == "Org Admin"
    # Org Admin has CRUD on memberships per the seed (memberships bitmask = 15).
    assert effective.can("memberships", Permission.UPDATE) is True
    # Org Admin has no permissions on organizations resource per seed.
    assert effective.can("organizations", Permission.DELETE) is False


@pytest.mark.django_db
def test_resolver_keeps_default_actions_apart_from_the_computed_mask(
    resolver, custom_role_user, org_acme
):
    effective = resolver.resolve(user=custom_role_user, org_id=org_acme.id)

    assert effective.by_resource == {"flows": 2}
    assert effective.allowed_by_resource == {"flows": 6}
    assert effective.can("flows", Permission.UPDATE) is True
    assert effective.can_by_default("flows", Permission.UPDATE) is False
    assert effective.has_entity_rules is True


@pytest.mark.django_db
def test_resolver_never_gates_narrower_than_default_actions(resolver, custom_role_user, org_acme):
    """A row whose computed mask was never written still passes the gate for its Default Actions."""
    RolePermission.objects.filter(role__name="Support (resolver tests)").update(
        allowed_permissions=0
    )

    effective = resolver.resolve(user=custom_role_user, org_id=org_acme.id)

    assert effective.allowed_by_resource == {"flows": 2}
    assert effective.can("flows", Permission.READ) is True


@pytest.mark.django_db
def test_resolver_query_count_unchanged(
    resolver, custom_role_user, org_acme, django_assert_num_queries
):
    # The membership with its role, then the role's permission rows.
    with django_assert_num_queries(2):
        resolver.resolve(user=custom_role_user, org_id=org_acme.id)


@pytest.mark.django_db
def test_resolver_built_in_role_has_no_entity_rules(resolver, member_user, org_acme):
    effective = resolver.resolve(user=member_user, org_id=org_acme.id)

    assert effective.has_entity_rules is False
    assert effective.allowed_by_resource == effective.by_resource


@pytest.mark.django_db
@pytest.mark.parametrize("other_org_is_active", [True, False], ids=["active", "deactivated"])
def test_resolver_no_membership_raises(resolver, member_user, other_org_is_active):
    other_org = Organization.objects.create(
        name="Other Inc (resolver tests)", is_active=other_org_is_active
    )
    with pytest.raises(OrgMembershipRequiredError) as exc_info:
        resolver.resolve(user=member_user, org_id=other_org.id)
    assert exc_info.type is OrgMembershipRequiredError


@pytest.mark.django_db
def test_resolver_inactive_org_raises_organization_deactivated_for_its_member(
    resolver, member_user, org_acme
):
    org_acme.is_active = False
    org_acme.save(update_fields=["is_active"])
    with pytest.raises(OrgDeactivatedError):
        resolver.resolve(user=member_user, org_id=org_acme.id)


@pytest.mark.django_db
def test_resolver_inactive_org_allowed_for_superadmin(
    resolver, superadmin_user, org_acme
):
    org_acme.is_active = False
    org_acme.save(update_fields=["is_active"])
    effective = resolver.resolve(user=superadmin_user, org_id=org_acme.id)
    assert effective.is_superadmin is True


# ---- OrgContextService ----


def _request_with_header(value, user=None):
    request = MagicMock()
    request.headers = {"X-Organization-Id": value} if value is not None else {}
    request.user = user
    return request


@pytest.fixture
def org_context():
    return OrgContextService()


@pytest.mark.django_db
def test_org_context_url_kwarg_wins(org_context, member_user, org_acme):
    request = _request_with_header("999", user=member_user)
    assert (
        org_context.resolve(request=request, view_kwargs={"org_id": org_acme.id})
        == org_acme.id
    )


@pytest.mark.django_db
def test_org_context_falls_back_to_header(org_context, member_user, org_acme):
    request = _request_with_header(str(org_acme.id), user=member_user)
    assert org_context.resolve(request=request, view_kwargs={}) == org_acme.id


@pytest.mark.django_db
def test_org_context_missing_raises(org_context, member_user):
    request = _request_with_header(None, user=member_user)
    with pytest.raises(OrgContextRequiredError):
        org_context.resolve(request=request, view_kwargs={})


@pytest.mark.django_db
def test_org_context_malformed_header_raises(org_context, member_user):
    request = _request_with_header("not-an-int", user=member_user)
    with pytest.raises(OrgContextRequiredError):
        org_context.resolve(request=request, view_kwargs={})


@pytest.mark.django_db
def test_org_context_member_of_other_org_raises(org_context, member_user):
    other = Organization.objects.create(name="Other Inc (org-context tests)")
    request = _request_with_header(str(other.id), user=member_user)
    with pytest.raises(OrgMembershipRequiredError):
        org_context.resolve(request=request, view_kwargs={})


@pytest.mark.django_db
def test_org_context_superadmin_bypass(org_context, superadmin_user):
    other = Organization.objects.create(name="Other Inc 2 (org-context tests)")
    request = _request_with_header(str(other.id), user=superadmin_user)
    assert org_context.resolve(request=request, view_kwargs={}) == other.id


def test_use_action_code_maps_to_its_own_bit_on_flows():
    assert actions_to_bitmask(["use"]) == int(Permission.USE) == 64
    flows_actions = applicable_actions_for("flows")
    assert bitmask_to_actions(int(Permission.READ | Permission.USE), applicable=flows_actions) == [
        "read",
        "use",
    ]


def test_run_is_not_an_action_code():
    with pytest.raises(ValueError):
        actions_to_bitmask(["run"])


def test_holding_read_does_not_grant_use_on_flows():
    eff = EffectivePermissions(
        is_superadmin=False, role=None, by_resource={"flows": int(Permission.READ)}
    )
    assert eff.can("flows", Permission.USE) is False
