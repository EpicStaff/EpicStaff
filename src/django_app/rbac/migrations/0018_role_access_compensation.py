"""Keep what stored custom roles could do now that writes inside an item need Edit or Export.

From this release these writes need a different action on their resource type:

- flows: deleting a session or a version needs Edit (was Delete);
- agents: creating or deleting the realtime part of an agent needs Edit (was Create or
  Delete);
- tools: creating or deleting a tool configuration needs Edit (was Create or Delete);
- knowledge sources: adding documents, creating or updating a RAG, initializing its
  configurations and deleting any of them need Edit (was Create or Delete);
- voice: deleting a realtime chat or a conversation recording needs Edit (was Delete);
- files: copying needs Export (was Edit); importing files from storage into a knowledge
  source needs Export on each file (was View on files).

Forward, for every custom role, the rules in `_RULES` add the action needed now wherever
the role holds an action that was enough before. Every action requires View, so View is
added next to an added action that lacks it. Each added bit goes into both the Default
Actions (`permissions`) and the computed mask (`allowed_permissions`), which is the
Default Actions plus the role's own rules on single items. No bit is removed, no row is
created, own rules on single items are not read or written (none existed before this
release), and built-in roles are left to the built-in role seeder. Applying it again adds
nothing.

Every row that gained a bit is logged as a warning, for the release notes.

Action bits and resource type codes are frozen below, so later changes to the app cannot
change what this migration does. Backward does nothing: the migration cannot tell a bit it
added from the same bit an administrator granted afterwards, so removing it could take
away access that was meant.
"""

import itertools
from collections import defaultdict
from dataclasses import dataclass

from django.db import migrations
from django.db.models import F
from loguru import logger

BATCH_SIZE = 1000

# Permission bits.
_CREATE, _READ, _UPDATE, _DELETE, _EXPORT = 1, 2, 4, 8, 16
_ACTION_CODES = {
    _CREATE: "create",
    _READ: "read",
    _UPDATE: "update",
    _DELETE: "delete",
    _EXPORT: "export",
}


@dataclass(frozen=True)
class _Rule:
    """Adds `added` to the role's `resource_type` row.

    Applies when, for every resource type in `held`, the role's Default Actions hold at
    least one of the actions given for it.
    """

    resource_type: str
    held: tuple[tuple[str, int], ...]
    added: int


_RULES = (
    _Rule("flows", (("flows", _CREATE | _DELETE),), _UPDATE),
    _Rule("agents", (("agents", _CREATE | _DELETE),), _UPDATE),
    _Rule("tools", (("tools", _CREATE | _DELETE),), _UPDATE),
    _Rule("knowledge_sources", (("knowledge_sources", _CREATE | _DELETE),), _UPDATE),
    _Rule("voice", (("voice", _DELETE),), _UPDATE),
    _Rule("files", (("files", _UPDATE),), _EXPORT),
    _Rule(
        "files",
        (("knowledge_sources", _CREATE | _UPDATE | _DELETE), ("files", _READ)),
        _EXPORT,
    ),
)
_RESOURCE_TYPES = {rule.resource_type for rule in _RULES} | {
    resource_type for rule in _RULES for resource_type, _ in rule.held
}


@dataclass(frozen=True)
class _Change:
    row: tuple
    added: int


class _RoleAccessCompensation:
    """Widens custom role rows so every write a role could do before stays possible."""

    def __init__(self, role_permissions) -> None:
        self._role_permissions = role_permissions

    def apply(self) -> list[_Change]:
        """Add the bits every rule asks for and return each changed row with its added bits."""
        changes = [
            change
            for _, rows in itertools.groupby(self._custom_role_rows(), key=lambda row: row.role_id)
            for change in self._changes_of({row.resource_type: row for row in rows})
        ]
        row_ids_by_added = defaultdict(list)
        for change in changes:
            row_ids_by_added[change.added].append(change.row.pk)
        for added, row_ids in row_ids_by_added.items():
            for batch in itertools.batched(row_ids, BATCH_SIZE):
                self._role_permissions.filter(pk__in=batch).update(
                    permissions=F("permissions").bitor(added),
                    allowed_permissions=F("allowed_permissions").bitor(added),
                )
        return changes

    def _custom_role_rows(self):
        return (
            self._role_permissions.filter(
                role__is_built_in=False, resource_type__in=_RESOURCE_TYPES
            )
            .annotate(
                role_name=F("role__name"),
                organization_id=F("role__org_id"),
                organization_name=F("role__org__name"),
            )
            .order_by("role_id", "pk")
            .values_list(
                "pk",
                "permissions",
                "allowed_permissions",
                "resource_type",
                "role_id",
                "role_name",
                "organization_id",
                "organization_name",
                named=True,
            )
            .iterator(chunk_size=BATCH_SIZE)
        )

    @staticmethod
    def _changes_of(rows_by_resource_type: dict) -> list[_Change]:
        """Return the changes one role needs, from its rows keyed by resource type."""
        added_by_resource_type = defaultdict(int)
        for rule in _RULES:
            if rule.resource_type in rows_by_resource_type and all(
                resource_type in rows_by_resource_type
                and rows_by_resource_type[resource_type].permissions & actions
                for resource_type, actions in rule.held
            ):
                added_by_resource_type[rule.resource_type] |= rule.added
        changes = []
        for resource_type, added in added_by_resource_type.items():
            row = rows_by_resource_type[resource_type]
            # Every action requires View; a bit already in both columns is not added again.
            missing = (added | _READ) & ~(row.permissions & row.allowed_permissions)
            if missing:
                changes.append(_Change(row, missing))
        return changes


def keep_custom_role_access(apps, schema_editor):
    role_permissions = apps.get_model("rbac", "RolePermission").objects
    for change in _RoleAccessCompensation(role_permissions).apply():
        # Ids first: the log sink cuts long messages, and names can be long.
        logger.warning(
            "Access kept on upgrade: added={} to role_id={} resource_type={} role={!r} "
            "organization_id={} organization={!r}",
            ",".join(code for bit, code in _ACTION_CODES.items() if change.added & bit),
            change.row.role_id,
            change.row.resource_type,
            change.row.role_name,
            change.row.organization_id,
            change.row.organization_name,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("rbac", "0017_entity_permission_defaults"),
    ]

    operations = [
        migrations.RunPython(keep_custom_role_access, migrations.RunPython.noop),
    ]
