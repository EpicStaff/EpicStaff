"""Who in an organization holds a permission: the people a request to act there can go to."""

from django.contrib.auth import get_user_model
from django.db.models import Exists, F, OuterRef, QuerySet

from rbac.models import OrganizationUser, RolePermission
from rbac.models.enums import Permission, ResourceType


def active_members_holding(
    org_id: int, resource_type: ResourceType, permission: Permission
) -> QuerySet:
    """The active users whose membership of active organization `org_id` has a role holding
    `permission` on `resource_type`, by id.

    Read from the role's permission rows, the bits `PermissionResolver` resolves a member's
    permissions from. Built-in roles are global rows seeded from `builtin_roles.json`, so a
    built-in Org Admin counts like a custom role holding the bit. The built-in Superadmin role
    holds no bits (a SuperAdmin's authority is the account's flag), so the bootstrap
    SuperAdmin's membership never counts, and a SuperAdmin who is not a member never does
    either. Users without an address are included; the caller decides what it needs.
    """
    holding_role = (
        RolePermission.objects.filter(role_id=OuterRef("role_id"), resource_type=resource_type)
        .annotate(held=F("permissions").bitand(int(permission)))
        .filter(held__gt=0)
    )
    memberships = (
        OrganizationUser.objects.filter(org_id=org_id, org__is_active=True)
        .filter(Exists(holding_role))
        .values("user_id")
    )
    return get_user_model().objects.filter(is_active=True, pk__in=memberships).order_by("pk")
