"""Invariants the built-in role seeds must satisfy.

Migration 0242 re-seeded the three built-in roles so that every stored bit is
one the code enforces *and* the catalog can grant. These tests pin that state,
because a bit which grants nothing is not harmless: the escalation ceiling
compares these masks when deciding whether the holder of one role may assign
another, so dead data can refuse a legitimate assignment. That is exactly how
`flows: USE` on Viewer -- seeded in 0171 as "can run flows", enforced nowhere,
dormant until `use` became a catalog action for `secrets` -- came to block
every Org Admin from assigning Viewer. `use` on flows now gates running a flow
and writing trigger nodes; Viewer does not hold it.
"""

import json

import pytest

from rbac.access.bitmask import actions_to_bitmask
from rbac.access.builtin_roles import BUILTIN_ROLES_PATH, BuiltInRoleSeeder
from rbac.access.catalog import grantable_bits_for
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions import ActionDependencies
from rbac.models import Role, RolePermission
from rbac.models.enums import BuiltInRole, Permission, ResourceType

DELEGATED = [BuiltInRole.ORG_ADMIN, BuiltInRole.MEMBER, BuiltInRole.VIEWER]


def _builtin(name):
    return Role.objects.get(name=name, is_built_in=True, org__isnull=True)


@pytest.mark.django_db
@pytest.mark.parametrize("role_name", DELEGATED)
def test_every_stored_bit_is_grantable_on_its_resource(role_name):
    """No built-in may hold a bit that is not an action of its own resource.

    Guards against a future seed reintroducing one: an ungrantable bit cannot
    be reached through the permission matrix, is enforced nowhere, and only
    ever distorts the ceiling comparison.
    """
    role = _builtin(role_name)

    stray = {
        row.resource_type: row.permissions & ~grantable_bits_for(row.resource_type)
        for row in RolePermission.objects.filter(role=role)
        if row.permissions & ~grantable_bits_for(row.resource_type)
    }

    assert stray == {}, f"{role_name} holds ungrantable bits: {stray}"


@pytest.mark.django_db
def test_superadmin_role_holds_no_permission_rows():
    """Superadmin authority is the `User.is_superadmin` flag, never a bitmask."""
    role = _builtin(BuiltInRole.SUPERADMIN)

    assert not RolePermission.objects.filter(role=role).exclude(permissions=0).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("target_name", [BuiltInRole.MEMBER, BuiltInRole.VIEWER])
def test_org_admin_can_assign_the_lesser_built_ins(target_name):
    """The property the bug broke: an Org Admin must be able to hand out every
    role weaker than their own."""
    org_admin = EffectivePermissions.from_role(_builtin(BuiltInRole.ORG_ADMIN))

    assert org_admin.covers(EffectivePermissions.bits_of(_builtin(target_name)))


@pytest.mark.django_db
def test_secrets_use_is_held_by_org_admin_only():
    """Among the built-ins only the Org Admin is trusted with `use` on secrets."""
    holders = {
        name
        for name in DELEGATED
        if EffectivePermissions.from_role(_builtin(name)).can(
            ResourceType.SECRETS.value, Permission.USE
        )
    }

    assert holders == {BuiltInRole.ORG_ADMIN}


@pytest.mark.django_db
@pytest.mark.parametrize("role_name", DELEGATED)
def test_no_built_in_holds_use_outside_secrets_flows_and_chats(role_name):
    """`use` belongs to secrets, flows and chats: SecretUseService enforces it
    on secrets, the flow run and trigger-node checks on flows, and the chat service
    on chats, so it means nothing on any other resource."""
    role = _builtin(role_name)

    elsewhere = [
        row.resource_type
        for row in RolePermission.objects.filter(role=role).exclude(
            resource_type__in=[
                ResourceType.SECRETS.value,
                ResourceType.FLOWS.value,
                ResourceType.CHATS.value,
            ]
        )
        if row.permissions & int(Permission.USE)
    ]

    assert elsewhere == []


@pytest.mark.django_db
@pytest.mark.parametrize("role_name", DELEGATED)
def test_no_built_in_holds_the_list_bit(role_name):
    """`Permission.LIST` is checked nowhere and is absent from the catalog."""
    role = _builtin(role_name)

    holding = [
        row.resource_type
        for row in RolePermission.objects.filter(role=role)
        if row.permissions & int(Permission.LIST)
    ]

    assert holding == []


@pytest.mark.django_db
def test_viewer_can_still_read_flows():
    """Removing the dead `flows: USE` bit must not cost Viewer READ on flows."""
    viewer = EffectivePermissions.from_role(_builtin(BuiltInRole.VIEWER))

    assert viewer.can(ResourceType.FLOWS.value, Permission.READ)


@pytest.mark.django_db
@pytest.mark.parametrize("role_name", [BuiltInRole.ORG_ADMIN, BuiltInRole.MEMBER])
def test_org_admin_and_member_may_run_flows(role_name):
    """Running a flow requires `flows: use` (views.py RunSession)."""
    role = EffectivePermissions.from_role(_builtin(role_name))

    assert role.can(ResourceType.FLOWS.value, Permission.USE)


@pytest.mark.django_db
def test_viewer_may_not_run_flows():
    """Viewer is read-only: it holds no `flows: use`, so it cannot run a flow."""
    viewer = EffectivePermissions.from_role(_builtin(BuiltInRole.VIEWER))

    assert not viewer.can(ResourceType.FLOWS.value, Permission.USE)


def test_every_built_in_role_satisfies_the_strict_rule():
    """Every action a built-in role holds comes with View on the same resource type.

    A resource type that does not offer View cannot be held to the rule.
    """
    definitions = json.loads(BUILTIN_ROLES_PATH.read_text(encoding="utf-8"))

    actions_without_view = {
        f"{role_name}.{resource_type}": violations
        for role_name, definition in definitions.items()
        for resource_type, actions in definition["permissions"].items()
        if grantable_bits_for(resource_type) & Permission.READ
        and (
            violations := ActionDependencies().violations(
                actions_to_bitmask(actions) & grantable_bits_for(resource_type)
            )
        )
    }

    assert actions_without_view == {}


@pytest.mark.django_db
def test_seeder_sets_allowed_permissions():
    """The computed mask of a built-in role is its permissions: it holds no rules of its own.

    One row per way the seeder writes: a row it creates, a row whose actions it corrects,
    and a row whose actions were already right but whose computed mask was not.
    """
    viewer_rows = RolePermission.objects.filter(role=_builtin(BuiltInRole.VIEWER))
    viewer_rows.filter(resource_type="agents").delete()
    viewer_rows.filter(resource_type="flows").update(
        permissions=Permission.READ | Permission.EXPORT,
        allowed_permissions=Permission.READ | Permission.EXPORT,
    )
    viewer_rows.filter(resource_type="tools").update(allowed_permissions=0)

    BuiltInRoleSeeder().seed()

    assert dict(
        viewer_rows.filter(resource_type__in=["agents", "flows", "tools"]).values_list(
            "resource_type", "allowed_permissions"
        )
    ) == {"agents": Permission.READ, "flows": Permission.READ, "tools": Permission.READ}
    assert not [
        row
        for row in RolePermission.objects.filter(role__is_built_in=True, role__org__isnull=True)
        if row.allowed_permissions != row.permissions
    ]
