"""Keep what stored custom roles could do now that many writes are checked per item.

From this release, several writes need a different action, or an action on a further
resource type, than before:

- Deleting a flow's session or version needs Edit on flows (was Delete). Saving a version
  of a flow needs Edit on it (was Create on flows).
- The realtime part of an agent, a tool configuration, and the documents, RAGs and
  configurations of a knowledge source need Edit on their type to create or delete
  (was Create or Delete).
- Copying a flow, agent, tool or knowledge source needs Export on the source as well as
  Create. Copying documents needs Edit on the target and Export on the documents.
- Copying a file needs Export (was Edit). Copying, moving or renaming a file into
  another folder needs Create in that folder. Importing files from storage into a
  knowledge source needs Export on each file (was View on files).
- Realtime chats and conversation recordings follow their agent: reading them needs View
  on agents, deleting them Edit on voice and on agents (was Delete on voice).
- A voice channel or a surface that answers as an agent follows that agent: reading it
  needs View on agents, any write or restore Edit on agents.
- Referencing an item needs its reference action on it: View on an agent, tool,
  knowledge source or file, Run on a flow used as a subflow. This applies to editing a
  flow, writing a surface, and copying a flow or an agent, which references everything
  its source does anew.

Forward, for every custom role, `_RULES` add what is needed now wherever the role holds
what was enough before. Every rule is applied once and decided only on the role's Default
Actions as they were before this migration: all rows are read before any is written, and
a bit one rule adds never satisfies another rule. Every action requires View, so View
comes with every added action. Each added
bit goes into both the Default Actions (`permissions`) and the computed mask
(`allowed_permissions`, the Default Actions plus the role's own rules on single items).
A resource type the role has no row for gets one, holding only the added bits. No bit is
removed; own rules on single items are not read or written (none existed before this
release); built-in roles are left to the built-in role seeder.

This grants more than strictly needed, on purpose: an added action applies to every item
of its type, not only to the items the old action was used on.

Running it again never fails and never removes a bit. It is not meant to add nothing on
a second run: a bit added by the first run can satisfy a rule then. Django records the
migration, so it does not normally run twice.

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
_CREATE, _READ, _UPDATE, _DELETE, _EXPORT, _USE = 1, 2, 4, 8, 16, 64
_WRITE = _CREATE | _UPDATE | _DELETE
_ACTION_CODES = {
    _CREATE: "create",
    _READ: "read",
    _UPDATE: "update",
    _DELETE: "delete",
    _EXPORT: "export",
    _USE: "use",
}
# What referencing an item needs on it, by the types a surface and a flow reference.
_REFERENCED_BY_SURFACES = {"tools": _READ, "knowledge_sources": _READ, "files": _READ}
_REFERENCED_BY_FLOWS = {"flows": _USE, "agents": _READ, **_REFERENCED_BY_SURFACES}


@dataclass(frozen=True)
class _Rule:
    """Adds `added` to a role whose Default Actions hold what `held` asks.

    `held` asks, for every resource type in it, at least one of the actions given for
    it. Both map a resource type code to action bits.
    """

    held: dict[str, int]
    added: dict[str, int]


_RULES = (
    # Deleting a session or a version; saving a version.
    _Rule({"flows": _DELETE}, {"flows": _UPDATE}),
    _Rule({"flows": _CREATE}, {"flows": _UPDATE}),
    # The realtime part of an agent; a tool configuration; documents, RAGs, configurations.
    _Rule({"agents": _CREATE | _DELETE}, {"agents": _UPDATE}),
    _Rule({"tools": _CREATE | _DELETE}, {"tools": _UPDATE}),
    _Rule({"knowledge_sources": _CREATE | _DELETE}, {"knowledge_sources": _UPDATE}),
    # Copy needs Export on the source. Document copy, which needed Create on knowledge
    # sources, now needs Edit (rule above) and Export (rule below) on them.
    _Rule({"flows": _CREATE}, {"flows": _EXPORT}),
    _Rule({"agents": _CREATE}, {"agents": _EXPORT}),
    _Rule({"tools": _CREATE}, {"tools": _EXPORT}),
    _Rule({"knowledge_sources": _CREATE}, {"knowledge_sources": _EXPORT}),
    # File copy needs Export; copy, move and rename into a folder need Create in it.
    _Rule({"files": _UPDATE}, {"files": _EXPORT | _CREATE}),
    # Import from storage needs Export on each file.
    _Rule({"knowledge_sources": _WRITE, "files": _READ}, {"files": _EXPORT}),
    # Realtime chats and recordings follow their agent; deleting one needs Edit on voice.
    _Rule({"voice": _DELETE}, {"voice": _UPDATE}),
    # Chats, recordings and channels that answer as an agent follow it.
    _Rule({"voice": _READ}, {"agents": _READ}),
    _Rule({"voice": _WRITE}, {"agents": _UPDATE}),
    # Surfaces owned by an agent follow it.
    _Rule({"surfaces": _READ}, {"agents": _READ}),
    _Rule({"surfaces": _WRITE}, {"agents": _UPDATE}),
    # References: editing a flow or a surface, copying a flow or an agent.
    _Rule({"flows": _UPDATE}, _REFERENCED_BY_FLOWS),
    _Rule({"flows": _CREATE}, _REFERENCED_BY_FLOWS),
    _Rule({"surfaces": _CREATE | _UPDATE}, _REFERENCED_BY_SURFACES),
    _Rule({"agents": _CREATE}, _REFERENCED_BY_SURFACES),
)
_RESOURCE_TYPES = {resource_type for rule in _RULES for resource_type in rule.held}


@dataclass(frozen=True)
class _Change:
    """Bits one role gains on one resource type.

    `role_row` is any row of the role (for its id, name and organization); `row_id` is
    the row to widen, None when the role has none of this type and one is created.
    """

    role_row: tuple
    resource_type: str
    row_id: int | None
    added: int


class _RoleAccessCompensation:
    """Widens custom role rows so every write a role could do before stays possible."""

    def __init__(self, role_permissions) -> None:
        self._role_permissions = role_permissions

    def apply(self) -> list[_Change]:
        """Add the bits the rules ask for and return every change made."""
        changes = [
            change
            for _, rows in itertools.groupby(self._custom_role_rows(), key=lambda row: row.role_id)
            for change in self._changes_of({row.resource_type: row for row in rows})
        ]
        row_ids_by_added = defaultdict(list)
        for change in changes:
            if change.row_id is not None:
                row_ids_by_added[change.added].append(change.row_id)
        for added, row_ids in row_ids_by_added.items():
            for batch in itertools.batched(row_ids, BATCH_SIZE):
                self._role_permissions.filter(pk__in=batch).update(
                    permissions=F("permissions").bitor(added),
                    allowed_permissions=F("allowed_permissions").bitor(added),
                )
        self._role_permissions.bulk_create(
            [
                self._role_permissions.model(
                    role_id=change.role_row.role_id,
                    resource_type=change.resource_type,
                    permissions=change.added,
                    allowed_permissions=change.added,
                )
                for change in changes
                if change.row_id is None
            ],
            batch_size=BATCH_SIZE,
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
        before = {
            resource_type: row.permissions for resource_type, row in rows_by_resource_type.items()
        }
        role_row = next(iter(rows_by_resource_type.values()))
        changes = []
        for resource_type, granted in _granted_by_rules(before).items():
            added = granted & ~before.get(resource_type, 0)
            if added:
                row = rows_by_resource_type.get(resource_type)
                changes.append(
                    _Change(role_row, resource_type, row.pk if row else None, added)
                )
        return changes


def _granted_by_rules(before: dict[str, int]) -> dict[str, int]:
    """Return what every rule grants, with View next to each action, decided on `before`.

    One pass: a bit one rule adds never satisfies another rule, so a role gains only what
    the actions it held before the upgrade need now.
    """
    granted = defaultdict(int)
    for rule in _RULES:
        if all(
            before.get(resource_type, 0) & actions for resource_type, actions in rule.held.items()
        ):
            for resource_type, added in rule.added.items():
                granted[resource_type] |= added | _READ
    return granted


def keep_custom_role_access(apps, schema_editor):
    role_permissions = apps.get_model("rbac", "RolePermission").objects
    for change in _RoleAccessCompensation(role_permissions).apply():
        # Ids first: the log sink cuts long messages, and names can be long.
        logger.warning(
            "Access kept on upgrade: added={} to role_id={} resource_type={} role={!r} "
            "organization_id={} organization={!r}",
            ",".join(code for bit, code in _ACTION_CODES.items() if change.added & bit),
            change.role_row.role_id,
            change.resource_type,
            change.role_row.role_name,
            change.role_row.organization_id,
            change.role_row.organization_name,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("rbac", "0017_entity_permission_defaults"),
    ]

    operations = [
        migrations.RunPython(keep_custom_role_access, migrations.RunPython.noop),
    ]
