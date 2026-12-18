import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from rbac.models import Organization, OrganizationUser, Role, RolePermission
from rbac.models.enums import BuiltInRole, Permission
from rbac.exceptions import (
    OrganizationNotFoundError,
    PermissionEscalationError,
    RoleNameConflictError,
    RoleNotFoundError,
)
from rbac.governance.roles import RoleManagementService


@pytest.fixture
def service():
    return RoleManagementService()


@pytest.fixture
def role_org_admin(db):
    return Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )


@pytest.fixture
def role_member(db):
    return Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Acme-write")


@pytest.fixture
def superadmin(db, django_user_model):
    return django_user_model.objects.create_superuser(
        email="su-write@example.com", password="StrongPass123!"
    )


@pytest.fixture
def org_admin(db, django_user_model, org, role_org_admin):
    user = django_user_model.objects.create_user(
        email="admin-write@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role_org_admin)
    return user


def _perm(resource, bitmask):
    return {"resource_type": resource, "bitmask": bitmask}


@pytest.mark.django_db
def test_create_role_superadmin_bypasses_ceiling(service, superadmin, org):
    role = service.create_role(
        actor=superadmin,
        org_id=org.id,
        name="Anything",
        description=None,
        permissions=[
            _perm("secrets", int(Permission.READ | Permission.CREATE | Permission.DELETE))
        ],
    )
    stored = RolePermission.objects.get(role=role, resource_type="secrets").permissions
    assert stored == int(Permission.READ | Permission.CREATE | Permission.DELETE)


@pytest.mark.django_db
def test_create_role_superadmin_nonexistent_org_is_404(service, superadmin):
    # Superadmin bypasses the membership check, so a bad org_id must be turned
    # into a 404 rather than an FK IntegrityError (500).
    with pytest.raises(OrganizationNotFoundError):
        service.create_role(
            actor=superadmin,
            org_id=999999,
            name="Ghost",
            description=None,
            permissions=[],
        )


@pytest.mark.django_db
def test_preview_delete_uses_same_auth_as_delete_no_read_required(
    service, django_user_model, org
):
    # A role holding ROLES.DELETE but NOT ROLES.READ can delete a role; the
    # preview must accept the same caller instead of demanding READ (else the
    # safe dry-run 404s while the destructive delete succeeds).
    deleter_role = Role.objects.create(name="Deleter", org=org, is_built_in=False)
    RolePermission.objects.create(
        role=deleter_role, resource_type="roles", permissions=int(Permission.DELETE)
    )
    deleter = django_user_model.objects.create_user(
        email="deleter-write@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=deleter, org=org, role=deleter_role)
    target = Role.objects.create(name="TargetDel", org=org, is_built_in=False)

    preview = service.preview_delete(actor=deleter, role_id=target.id)

    assert preview["role_id"] == target.id
    assert preview["assigned_count"] == 0
    assert Role.objects.filter(pk=target.id).exists()  # preview did not mutate


@pytest.mark.django_db
def test_preview_delete_cross_org_is_404(service, django_user_model, org, role_member):
    other_org = Organization.objects.create(name="Other-preview-del")
    stranger = django_user_model.objects.create_user(
        email="stranger-preview@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=stranger, org=other_org, role=role_member)
    secret_role = Role.objects.create(name="SecretPreview", org=org, is_built_in=False)
    with pytest.raises(RoleNotFoundError):
        service.preview_delete(actor=stranger, role_id=secret_role.id)


@pytest.mark.django_db
def test_update_role_replaces_name_desc_and_permissions(service, org_admin, org):
    role = service.create_role(
        actor=org_admin,
        org_id=org.id,
        name="Editable",
        description="old",
        permissions=[_perm("secrets", int(Permission.READ))],
    )
    updated = service.update_role(
        actor=org_admin,
        role_id=role.id,
        changes={
            "name": "Renamed",
            "description": "new",
            "permissions": [_perm("secrets", int(Permission.READ | Permission.UPDATE))],
        },
    )
    assert updated.name == "Renamed"
    assert updated.description == "new"
    row = RolePermission.objects.get(role=role, resource_type="secrets")
    assert row.permissions == int(Permission.READ | Permission.UPDATE)


@pytest.mark.django_db
def test_update_role_ceiling_blocks_added_bit(service, django_user_model, org):
    manager_role = Role.objects.create(name="RoleMgrUpd", org=org, is_built_in=False)
    RolePermission.objects.create(
        role=manager_role,
        resource_type="roles",
        permissions=int(
            Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE
        ),
    )
    RolePermission.objects.create(
        role=manager_role, resource_type="secrets", permissions=int(Permission.READ)
    )
    manager = django_user_model.objects.create_user(
        email="mgr-upd@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=manager, org=org, role=manager_role)
    target = service.create_role(
        actor=manager,
        org_id=org.id,
        name="TargetUpd",
        description=None,
        permissions=[_perm("secrets", int(Permission.READ))],
    )
    # DELETE, not UPDATE: the ceiling compares only actions the catalog can grant on
    # a resource, and `secrets` has no `update` action (a Secret is immutable).
    with pytest.raises(PermissionEscalationError):
        service.update_role(
            actor=manager,
            role_id=target.id,
            changes={
                "permissions": [
                    _perm("secrets", int(Permission.READ | Permission.DELETE))
                ]
            },
        )


@pytest.mark.django_db
def test_role_names_are_unique_per_org_case_insensitively(service, org_admin, org):
    service.create_role(
        actor=org_admin, org_id=org.id, name="Alpha", description=None, permissions=[]
    )
    beta = service.create_role(
        actor=org_admin, org_id=org.id, name="Beta", description=None, permissions=[]
    )

    with pytest.raises(RoleNameConflictError):
        service.create_role(
            actor=org_admin, org_id=org.id, name="alpha", description=None, permissions=[]
        )
    with pytest.raises(RoleNameConflictError):
        service.update_role(actor=org_admin, role_id=beta.id, changes={"name": "alpha"})
    beta.refresh_from_db()
    assert beta.name == "Beta"


def _role_row_locks(run):
    """The row-lock clause of every statement that locks a role while `run` runs."""
    with CaptureQueriesContext(connection) as captured:
        run()
    return [
        query["sql"][query["sql"].rindex(" FOR ") + 1 :]
        for query in captured.captured_queries
        if 'FROM "rbac_role"' in query["sql"] and " FOR " in query["sql"]
    ]


@pytest.mark.django_db
def test_saving_or_duplicating_a_role_leaves_its_row_open_to_new_rows_that_point_at_it(
    service, org_admin, org
):
    """An item created meanwhile writes its rules for the organization's roles, which
    only needs each role's key to stay as it is. A delete still takes the whole row."""
    role = service.create_role(
        actor=org_admin, org_id=org.id, name="Support", description=None, permissions=[]
    )

    saved = _role_row_locks(
        lambda: service.update_role(actor=org_admin, role_id=role.id, changes={"name": "Help desk"})
    )
    previewed = _role_row_locks(
        lambda: service.preview_update(
            actor=org_admin, role_id=role.id, changes={"description": "First line"}
        )
    )
    duplicated = _role_row_locks(
        lambda: service.duplicate_role(
            actor=org_admin, role_id=role.id, org_id=None, name="Second line", description=None
        )
    )
    deleted = _role_row_locks(lambda: service.delete_role(actor=org_admin, role_id=role.id))

    assert saved == previewed == duplicated == ["FOR NO KEY UPDATE"]
    assert deleted == ["FOR UPDATE"]
