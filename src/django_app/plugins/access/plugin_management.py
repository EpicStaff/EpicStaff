"""The permission that lets someone manage the plugins of an organization from the Store.

`organizations.update`: adding, removing and resuming a plugin there, and receiving members'
requests for one. Of the built-in roles only Org Admin holds it; a custom role holding it may
do the same. No resource type of its own, so no built-in role changes.
"""

from rbac.access.effective import EffectivePermissions
from rbac.models.enums import Permission, ResourceType

MANAGE_PLUGINS_RESOURCE = ResourceType.ORGANIZATIONS
MANAGE_PLUGINS_PERMISSION = Permission.UPDATE


def can_manage_plugins(effective: EffectivePermissions) -> bool:
    """Whether the caller may add, remove and resume plugins in the organization."""
    return effective.can(MANAGE_PLUGINS_RESOURCE, MANAGE_PLUGINS_PERMISSION)
