"""active_members_holding: the members of one organization whose role holds a permission bit."""

import pytest
from rbac.access.permission_holders import active_members_holding
from rbac.models import OrganizationUser, Role
from rbac.models.enums import BuiltInRole, Permission, ResourceType

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db


def _holders(org, resource_type=ResourceType.ORGANIZATIONS, permission=Permission.UPDATE):
    return list(active_members_holding(org.pk, resource_type, permission).values_list("email", flat=True))


def test_only_members_of_the_organization_whose_role_holds_the_bit_count(
    acme, beta, admin_acme, member_only, viewer_only, custom_role_user, django_user_model, role_org_admin
):
    custom_admin = custom_role_user(acme, "custom-admin@example.com", {ResourceType.ORGANIZATIONS: Permission.UPDATE})
    custom_reader = custom_role_user(acme, "custom-reader@example.com", {ResourceType.ORGANIZATIONS: Permission.READ})
    beta_admin = django_user_model.objects.create_user(email="beta-admin@example.com", password="x" * 16)
    OrganizationUser.objects.create(user=beta_admin, org=beta, role=role_org_admin)

    # By id: the built-in Org Admin was created first.
    assert _holders(acme) == [admin_acme.email, custom_admin.email]
    assert custom_reader.email not in _holders(acme)
    assert _holders(beta) == [beta_admin.email]


def test_an_inactive_user_is_left_out(acme, admin_acme, django_user_model):
    django_user_model.objects.filter(pk=admin_acme.pk).update(is_active=False)

    assert _holders(acme) == []


def test_an_inactive_organization_has_no_holders(acme, admin_acme):
    acme.is_active = False
    acme.save(update_fields=["is_active"])

    assert _holders(acme) == []


def test_the_built_in_superadmin_role_holds_no_bit_so_its_membership_never_counts(acme, superadmin):
    superadmin_role = Role.objects.get(name=BuiltInRole.SUPERADMIN, is_built_in=True, org__isnull=True)
    OrganizationUser.objects.create(user=superadmin, org=acme, role=superadmin_role)

    assert _holders(acme) == []


def test_a_superadmin_who_is_not_a_member_never_counts(acme, superadmin):
    assert _holders(acme) == []


def test_another_bit_on_the_same_resource_is_not_the_one_asked_for(acme, admin_acme):
    # Org Admin holds organizations read and update, never delete.
    assert _holders(acme, permission=Permission.DELETE) == []
    assert _holders(acme, permission=Permission.READ) == [admin_acme.email]
