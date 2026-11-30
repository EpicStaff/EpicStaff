"""Apply the strict View rule to stored roles and seed the computed mask.

From this release every action a role holds on a resource type requires View on it.
Forward, for every `RolePermission` row, built-in roles included:

- View is added when the row holds an action of its resource type without it. Left as
  they are: a row whose resource type does not offer View or is unknown, and a row that
  holds no action of its type (only bits that grant nothing). No bit is ever removed.
- `permissions` is added to `allowed_permissions`. The computed mask is the role's default
  actions plus the actions of its own rules on single items; no such rule exists at the
  upgrade, so the mask then equals `permissions`. Added, not assigned: applying this
  migration again later must not drop the actions that own rules contribute.
- `auto_grant_new_entities` is not written. Migration 0016 created it as true on every
  row, and writing it here would undo an administrator's later choice on a second run.

Every row that gained View is printed and logged as a warning, for the release notes.

The actions of each resource type are frozen below as `rbac/access/catalog.py` listed them
when this migration was written, so later changes to the catalog cannot change what this
migration does. Backward does nothing: the added View stays.
"""

import itertools

from django.db import migrations
from django.db.models import F
from loguru import logger

BATCH_SIZE = 1000

# Permission bits.
_CREATE, _READ, _UPDATE, _DELETE, _EXPORT, _USE = 1, 2, 4, 8, 16, 64
_CREATE_READ_UPDATE_DELETE = _CREATE | _READ | _UPDATE | _DELETE

# The actions a role can be granted on each resource type. A type missing here has no
# action that could need View.
_ACTIONS_BY_RESOURCE_TYPE = {
    "organizations": _READ | _UPDATE,
    "memberships": _CREATE_READ_UPDATE_DELETE,
    "roles": _CREATE_READ_UPDATE_DELETE,
    "api_keys": _READ | _DELETE,
    "flows": _CREATE_READ_UPDATE_DELETE | _EXPORT | _USE,
    "agents": _CREATE_READ_UPDATE_DELETE | _EXPORT,
    "tools": _CREATE_READ_UPDATE_DELETE | _EXPORT,
    "surfaces": _CREATE_READ_UPDATE_DELETE,
    "knowledge_sources": _CREATE_READ_UPDATE_DELETE | _EXPORT,
    "files": _CREATE_READ_UPDATE_DELETE | _EXPORT,
    "projects": _CREATE_READ_UPDATE_DELETE | _EXPORT,
    "llm_configs": _CREATE_READ_UPDATE_DELETE,
    "secrets": _CREATE | _READ | _DELETE | _USE,
    "audit": _READ | _EXPORT,
    "user_audit": _READ | _EXPORT,
    "voice": _CREATE_READ_UPDATE_DELETE,
    "webhooks": _CREATE_READ_UPDATE_DELETE,
    "key_value_tables": _CREATE_READ_UPDATE_DELETE,
    "venvs": _CREATE_READ_UPDATE_DELETE,
    "custom_libraries": _CREATE_READ_UPDATE_DELETE,
    "chats": _CREATE_READ_UPDATE_DELETE | _USE,
}


class _EntityPermissionDefaults:
    """Brings the stored role permission rows to what the per-item permissions expect."""

    def __init__(self, role_permissions) -> None:
        self._role_permissions = role_permissions

    def apply(self) -> list:
        """Change every row and return the rows that gained View, as they were before."""
        gained_view = []
        for batch in itertools.batched(self._rows_holding_an_action_without_view(), BATCH_SIZE):
            self._role_permissions.filter(pk__in=[row.pk for row in batch]).update(
                permissions=F("permissions").bitor(_READ)
            )
            gained_view.extend(batch)
        # After View is added, so that the computed mask holds it too.
        self._role_permissions.update(
            allowed_permissions=F("allowed_permissions").bitor(F("permissions"))
        )
        return gained_view

    def _rows_holding_an_action_without_view(self):
        without_view = (
            self._role_permissions.annotate(
                view_bit=F("permissions").bitand(_READ),
                role_name=F("role__name"),
                organization_id=F("role__org_id"),
                organization_name=F("role__org__name"),
            )
            .filter(view_bit=0)
            .order_by("pk")
            .values_list(
                "pk",
                "permissions",
                "resource_type",
                "role_id",
                "role_name",
                "organization_id",
                "organization_name",
                named=True,
            )
        )
        return (
            row
            for row in without_view.iterator(chunk_size=BATCH_SIZE)
            if self._needs_view(row.resource_type, row.permissions)
        )

    @staticmethod
    def _needs_view(resource_type: str, permissions: int) -> bool:
        actions = _ACTIONS_BY_RESOURCE_TYPE.get(resource_type, 0)
        return bool(actions & _READ and permissions & actions)


def apply_entity_permission_defaults(apps, schema_editor):
    role_permissions = apps.get_model("rbac", "RolePermission").objects
    for row in _EntityPermissionDefaults(role_permissions).apply():
        # Ids first: the log sink cuts long messages, and names can be long.
        line = (
            f"Strict View rule: View added to role_id={row.role_id} "
            f"resource_type={row.resource_type} role={row.role_name!r} "
            f"organization_id={row.organization_id} organization={row.organization_name!r}"
        )
        # Printed on purpose: the `migrate` output is what an operator reads during an upgrade.
        print(line)
        logger.warning("{}", line)


class Migration(migrations.Migration):
    dependencies = [
        ("rbac", "0016_entity_permissions"),
    ]

    operations = [
        migrations.RunPython(apply_entity_permission_defaults, migrations.RunPython.noop),
    ]
