import pytest
from rest_framework.exceptions import PermissionDenied

from rbac.models import OrganizationUser, Role, RolePermission
from rbac.models.enums import Permission, ResourceType
from rbac.governance.cross_org_base import CrossOrgResourceService
from rbac.exceptions import RoleNotFoundError

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


class _Svc(CrossOrgResourceService):
    rbac_resource_type = ResourceType.ROLES
    not_found_exception = RoleNotFoundError


def _orgs(request, names):
    return {request.getfixturevalue(name).id for name in names}


# `None` and `set()` are opposites: None means no filter at all (superadmin),
# set() means the request selected no org and nothing is in scope. A caller
# that conflated them would publish a cross-org total.
@pytest.mark.django_db
@pytest.mark.parametrize(
    "actor, selected, expected",
    [
        ("superadmin", None, None),
        ("superadmin", ["acme"], {"acme"}),
        ("admin_acme", None, {"acme"}),
        ("admin_acme", [], set()),
        ("member_only", None, set()),
    ],
)
def test_resolve_scope_org_ids(request, acme, beta, actor, selected, expected):
    org_ids = None if selected is None else list(_orgs(request, selected))

    scope = _Svc().resolve_scope_org_ids(request.getfixturevalue(actor), org_ids=org_ids)

    assert scope == (None if expected is None else _orgs(request, expected))


@pytest.mark.django_db
@pytest.mark.parametrize(
    "actor, expected_names",
    [("superadmin", {"Acme custom", "Beta custom"}), ("admin_acme", {"Acme custom"})],
)
def test_apply_org_scope_returns_only_rows_in_readable_orgs(
    request, acme, beta, actor, expected_names
):
    Role.objects.create(name="Acme custom", org=acme, is_built_in=False)
    Role.objects.create(name="Beta custom", org=beta, is_built_in=False)

    rows = _Svc().apply_org_scope(
        actor=request.getfixturevalue(actor),
        org_ids=None,
        base_qs=Role.objects.filter(is_built_in=False),
    )

    assert set(rows.values_list("name", flat=True)) == expected_names


@pytest.mark.django_db
def test_selecting_an_unreadable_org_fails_the_whole_request(admin_acme, acme, beta):
    service = _Svc()

    with pytest.raises(PermissionDenied):
        service.resolve_scope_org_ids(admin_acme, org_ids=[acme.id, beta.id])
    with pytest.raises(PermissionDenied):
        service.apply_org_scope(
            actor=admin_acme,
            org_ids=[acme.id, beta.id],
            base_qs=Role.objects.filter(is_built_in=False),
        )


# A row the caller can neither READ nor act on is 404 (never a 403 that would
# confirm the id); READ alone or the verb alone keeps it visible, so the
# deliberate write-without-read grant keeps working.
def _member_with(django_user_model, org, bits):
    role = Role.objects.create(name=f"Only-{int(bits)}", org=org, is_built_in=False)
    RolePermission.objects.create(
        role=role, resource_type=ResourceType.ROLES.value, permissions=int(bits)
    )
    user = django_user_model.objects.create_user(
        email=f"only-{int(bits)}@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


@pytest.mark.django_db
@pytest.mark.parametrize(
    "org", ["beta", "acme"], ids=["non-member", "member-without-read-or-verb"]
)
def test_resolve_for_write_hides_an_invisible_row_as_not_found(request, member_only, org):
    with pytest.raises(RoleNotFoundError):
        _Svc().resolve_for_write(
            member_only, request.getfixturevalue(org).id, action=Permission.UPDATE
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "held, can_update",
    [(Permission.READ, False), (Permission.UPDATE, True)],
    ids=["read-without-verb", "verb-without-read"],
)
def test_resolve_for_write_keeps_a_row_visible_with_read_or_the_verb(
    django_user_model, acme, held, can_update
):
    user = _member_with(django_user_model, acme, held)

    effective = _Svc().resolve_for_write(user, acme.id, action=Permission.UPDATE)

    assert effective.can(ResourceType.ROLES.value, Permission.UPDATE) is can_update
