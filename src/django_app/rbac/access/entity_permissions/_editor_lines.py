"""The plain lines that say what a save changes in a role, and what that does to items."""

from collections.abc import Mapping, Sequence
from functools import reduce
from operator import or_
from typing import TYPE_CHECKING

from rbac.access.catalog import ACTION_METADATA, RESOURCE_TYPE_METADATA
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role, RolePermission
from rbac.models.enums import Permission

if TYPE_CHECKING:
    from rbac.access.entity_permissions._editor_diff import (
        _AccessDiff,
        _AutoGrantChange,
        _DefaultActionsChange,
        _OwnRuleChange,
    )

_MASK = "entity_permissions_mask"
_ACTIONS: tuple[tuple[int, str], ...] = tuple(
    (entry["bit"], entry["label"]) for entry in ACTION_METADATA
)
_ACTIONS_WITH_A_LABEL = reduce(or_, (bit for bit, _ in _ACTIONS))
_RESOURCE_TYPE_LABELS = {entry["code"]: entry["label"] for entry in RESOURCE_TYPE_METADATA}


def _action_labels(mask: int) -> list[str]:
    """Return the names people see for the actions in `mask`, in catalog order.

    An action the catalog does not draw comes last, under its code.
    """
    without_a_label = Permission(mask & ~_ACTIONS_WITH_A_LABEL)
    return [
        *(label for bit, label in _ACTIONS if mask & bit),
        *(action.name.capitalize() for action in without_a_label),
    ]


def _listed(mask: int) -> str:
    return ", ".join(_action_labels(mask))


def _added_and_removed(before: int, after: int) -> str:
    changes = {"added": after & ~before, "removed": before & ~after}
    return "; ".join(f"{change} {_listed(mask)}" for change, mask in changes.items() if mask)


def _item_noun(kind: EntityPermissionKind) -> str:
    # A kind's code is its singular name in snake case.
    return kind.code.replace("_", " ")


class _ChangeLines:
    """Says what one save changed in a role: one line per thing the person changed.

    Written for the audit and for the save dialog alike, so every line names the
    resource type or the item it is about.
    """

    def __init__(self, diff: "_AccessDiff"):
        self._diff = diff

    def lines(self) -> list[str]:
        return [
            *map(self._default_actions_line, self._diff.default_actions),
            *map(self._auto_grant_line, self._diff.auto_grant),
            *map(self._own_rule_line, self._diff.rules),
        ]

    def _default_actions_line(self, change: "_DefaultActionsChange") -> str:
        resource_type = self._resource_type_label(change.resource_type)
        changes = _added_and_removed(change.before, change.after)
        return f"{resource_type}: Default Actions changed: {changes}."

    def _auto_grant_line(self, change: "_AutoGrantChange") -> str:
        resource_type = self._resource_type_label(change.resource_type)
        turned = "on" if change.enabled else "off"
        return f'{resource_type}: "Apply Default Actions to new items" turned {turned}.'

    @staticmethod
    def _own_rule_line(change: "_OwnRuleChange") -> str:
        item = f'{_item_noun(change.kind).capitalize()} "{change.name}"'
        if change.after is None:
            return f"{item}: own rule removed."
        if change.before is None:
            return f"{item}: own rule added: {_listed(change.after) or 'no actions'}."
        return f"{item}: own rule changed: {_added_and_removed(change.before, change.after)}."

    @staticmethod
    def _resource_type_label(resource_type: str) -> str:
        return _RESOURCE_TYPE_LABELS.get(resource_type, resource_type)


class _ImpactOnItems:
    """Counts the items one save gives an action on and the items it takes one from.

    Compares the role's actions on every item of the given kinds before and after the
    write, as the resolver answers them. So the counts follow whatever decides an
    item's actions: the Default Actions, its own rule, a folder rule above it.

    The actions before are read on construction: build this before the write, ask for
    `lines` after it.

    Args:
        role: The role being changed.
        kinds: The kinds whose items the save can reach; none means nothing is read.
    """

    # ponytail: every item of the kinds is read twice, id and mask, and compared here.
    # Fine for a save dialog up to tens of thousands of items; beyond that, count in
    # the database against a temporary table of the masks before.
    def __init__(self, role: Role, kinds: Sequence[EntityPermissionKind]):
        self._role = role
        self._kinds = kinds
        self._before = self._masks()

    def lines(self) -> list[str]:
        after = self._masks()
        return [
            line
            for kind in self._kinds
            for line in self._lines_of(kind, self._before[kind.code], after[kind.code])
        ]

    def _masks(self) -> dict[str, dict[int, int]]:
        """The role's actions on each item, by kind code and item id."""
        if not self._kinds:
            return {}
        # Read from the table, not from `role.permissions_set`: a prefetched role would
        # answer with the Default Actions it had before the write.
        default_actions = dict(
            RolePermission.objects.filter(role=self._role).values_list(
                "resource_type", "permissions"
            )
        )
        role_access = EffectivePermissions(
            is_superadmin=False, role=self._role, by_resource=default_actions
        )
        resolver = EntityPermissionResolver(role_access, self._role.org_id)
        return {
            kind.code: dict(resolver.with_actions(kind).values_list("pk", _MASK))
            for kind in self._kinds
        }

    @staticmethod
    def _lines_of(
        kind: EntityPermissionKind, before: Mapping[int, int], after: Mapping[int, int]
    ) -> list[str]:
        lines = []
        # Create is held for a whole resource type, not on an item: only the kind's own
        # actions are counted.
        for bit, label in _ACTIONS:
            if not bit & kind.entity_actions:
                continue
            # An item another request stored in between has no mask on one side.
            gained = sum(
                mask & bit & ~before.get(item_id, 0) != 0 for item_id, mask in after.items()
            )
            lost = sum(mask & bit & ~after.get(item_id, 0) != 0 for item_id, mask in before.items())
            if gained:
                lines.append(f"{label} will be added to {_counted_items(kind, gained)}.")
            if lost:
                lines.append(f"{label} will be removed from {_counted_items(kind, lost)}.")
        return lines


def _counted_items(kind: EntityPermissionKind, count: int) -> str:
    return f"{count} {_item_noun(kind)}{'' if count == 1 else 's'}"
