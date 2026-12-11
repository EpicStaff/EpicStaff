"""How many members hold a role, in the edge scopes the roles API does not reach.

A built-in role is one row shared by every org, so it is counted across the orgs the
request is scoped to. A custom role belongs to one org, so its holders are counted
there whatever the scope. The common scopes are pinned through the endpoint in
tests/api_tests/test_custom_roles_api.py.
"""

import pytest

from rbac.governance.roles import RoleManagementService
from rbac.models import Organization, OrganizationUser, Role
from rbac.serializers.permissions import RoleResponseSerializer

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


def _holder(django_user_model, org, role, email):
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)


def _shown(role, scope_org_ids) -> dict:
    """The role as the roles endpoints render it for a request scoped to `scope_org_ids`."""
    role = Role.objects.select_related("org").prefetch_related("permissions_set").get(pk=role.pk)
    RoleManagementService().attach_role_display(roles=[role], scope_org_ids=scope_org_ids)
    return RoleResponseSerializer(role).data


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("scope", "expected_count", "expected_orgs"),
    [
        ("nothing", 0, []),
        # An org in scope with no holders gets no breakdown entry.
        ("acme+empty", 2, ["acme"]),
    ],
)
def test_built_in_role_is_counted_across_the_request_scope(
    django_user_model, acme, beta, role_member, scope, expected_count, expected_orgs
):
    empty = Organization.objects.create(name="empty-count")
    _holder(django_user_model, acme, role_member, "m-acme-1@example.com")
    _holder(django_user_model, acme, role_member, "m-acme-2@example.com")
    _holder(django_user_model, beta, role_member, "m-beta-1@example.com")
    orgs = {"acme": acme, "beta": beta}
    scope_org_ids = {"nothing": set(), "acme+empty": {acme.id, empty.id}}[scope]

    shown = _shown(role_member, scope_org_ids)

    assert shown["assigned_count"] == expected_count
    assert [entry["org"]["id"] for entry in shown["assigned_by_org"]] == [orgs[name].id for name in expected_orgs]


@pytest.mark.django_db
def test_custom_role_is_counted_in_its_own_org_even_with_an_empty_scope(django_user_model, acme):
    billing = Role.objects.create(name="Billing-count", org=acme, is_built_in=False)
    _holder(django_user_model, acme, billing, "c-acme-0@example.com")
    _holder(django_user_model, acme, billing, "c-acme-1@example.com")

    # Its holders can only be in its own org, and the caller was already authorized there.
    shown = _shown(billing, set())

    assert shown["assigned_count"] == 2
    assert shown["assigned_by_org"] == [{"org": {"id": acme.id, "name": acme.name}, "count": 2}]
