"""The plain lines that say what a save changes in a role, and what that does to items."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from functools import reduce
from operator import or_
from typing import TYPE_CHECKING

from rbac.access.catalog import RESOURCE_TYPE_METADATA
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions._wording import _ACTIONS, _action_labels, _item_noun
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, EntityPermissionKind
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role, RolePermission

if TYPE_CHECKING:
    from rbac.access.entity_permissions._editor_diff import (
        _AccessDiff,
        _AutoGrantChange,
        _DefaultActionsChange,
        _OwnRuleChange,
    )

_RESOURCE_TYPE_LABELS = {entry["code"]: entry["label"] for entry in RESOURCE_TYPE_METADATA}


def _listed(mask: int) -> str:
    return ", ".join(_action_labels(mask))


def _added_and_removed(before: int, after: int) -> str:
    """Return the actions added, each after "+ ", then those removed, after a minus sign.

    The minus is U+2212, not a hyphen: "+ Edit, \N{MINUS SIGN} Export".
    """
    added = (f"+ {label}" for label in _action_labels(after & ~before))
    removed = (f"\N{MINUS SIGN} {label}" for label in _action_labels(before & ~after))
    return ", ".join([*added, *removed])


def _resource_type_noun(resource_type: str) -> str:
    """Return the resource type as named inside a sentence: "flows", "LLM configs"."""
    label = _RESOURCE_TYPE_LABELS.get(resource_type, resource_type)
    # Lower case, except words written in capitals, which are abbreviations.
    return " ".join(word if word.isupper() else word.lower() for word in label.split())


class _ChangeLines:
    """Says what one save changed in a role: one line per thing the person changed.

    The one wording of these lines, for the role's audit record and for the save
    dialog alike, so every line names the resource type or the item it is about.

    Args:
        to_the_saver: The lines answer whoever saves (a dry run), so items they cannot
            view are "you can't see"; otherwise they go to the audit record, which
            others read, and say "hidden from the saver".
    """

    def __init__(self, diff: "_AccessDiff", *, to_the_saver: bool):
        self._diff = diff
        self._to_the_saver = to_the_saver

    def lines(self) -> list[str]:
        return [
            *map(self._default_actions_line, self._diff.default_actions),
            *map(self._auto_grant_line, self._diff.auto_grant),
            *self._own_rule_lines(),
            *self._removed_everywhere_lines(),
        ]

    def _own_rule_lines(self) -> list[str]:
        """One line per rule the save names; the rules a folder's removal takes along are
        counted in that folder's line, or in a line of their own when the folder had no
        rule to remove."""
        inside: dict[tuple[EntityPermissionKind, int], list[_OwnRuleChange]] = defaultdict(list)
        for change in self._diff.rules:
            if change.inside_folder is not None:
                inside[change.kind, change.inside_folder.entity_id].append(change)
        lines = []
        for change in self._diff.rules:
            if change.inside_folder is not None or change.removed_everywhere:
                continue
            line = self._own_rule_line(change)
            taken_along = inside.pop((change.kind, change.entity_id), None)
            if taken_along:
                line += f", and {self._counted_rules(taken_along)}"
            lines.append(line)
        for changes in inside.values():
            folder = _item_line_start(changes[0].kind, changes[0].inside_folder.name)
            lines.append(f"{folder}: {self._counted_rules(changes)} reset to default")
        return lines

    def _removed_everywhere_lines(self) -> list[str]:
        """One line per kind whose own rules all lose some actions: "Removed Edit from 7 own
        rules on files (2 you can't see)". It names the actions that really went, View
        taking the others along, not those asked for."""
        narrowed: dict[EntityPermissionKind, list[_OwnRuleChange]] = defaultdict(list)
        for change in self._diff.rules:
            if change.removed_everywhere:
                narrowed[change.kind].append(change)
        lines = []
        for kind, changes in narrowed.items():
            removed = reduce(or_, (change.before & ~change.after for change in changes))
            rules = f"{len(changes)} own {_plural('rule', len(changes))}"
            items = _plural(_item_noun(kind.code), 2)
            lines.append(
                f"Removed {_listed(removed)} from {rules} on {items}{self._hidden_count(changes)}"
            )
        return lines

    def _counted_rules(self, changes: Sequence["_OwnRuleChange"]) -> str:
        """Return "3 rules inside it (1 you can't see)": the rules removed with a folder."""
        return (
            f"{len(changes)} {_plural('rule', len(changes))} inside it{self._hidden_count(changes)}"
        )

    def _hidden_count(self, changes: Sequence["_OwnRuleChange"]) -> str:
        """Return " (1 you can't see)", or "" when the saver can view every item changed."""
        hidden_count = sum(change.hidden for change in changes)
        hidden_from = "you can't see" if self._to_the_saver else "hidden from the saver"
        return f" ({hidden_count} {hidden_from})" if hidden_count else ""

    @staticmethod
    def _default_actions_line(change: "_DefaultActionsChange") -> str:
        resource_type = _resource_type_noun(change.resource_type)
        actions = _added_and_removed(change.before, change.after)
        return f"Default Actions for {resource_type}: {actions}"

    @staticmethod
    def _auto_grant_line(change: "_AutoGrantChange") -> str:
        resource_type = _resource_type_noun(change.resource_type)
        setting = "on" if change.enabled else "off"
        return f"Apply Default Actions to new {resource_type}: {setting}"

    @staticmethod
    def _own_rule_line(change: "_OwnRuleChange") -> str:
        item = _item_line_start(change.kind, change.name)
        if change.after is None:
            return f"{item}: reset to default"
        if change.before is None:
            return f"{item}: set to {_listed(change.after) or 'no actions'}"
        return f"{item}: {_added_and_removed(change.before, change.after)}"


class _ImpactOnItems:
    """Counts the items one save gives an action on and the items it takes one from.

    Compares the role's actions on every item of the given kinds before and after the
    write, as the resolver answers them. So the counts follow whatever decides an
    item's actions: the Default Actions, its own rule, a folder rule above it.

    Items the saver cannot view are counted apart and never named: "Export will be
    removed from 12 flows and 4 items you can't see."

    The actions before, and what the saver can view, are read on construction: build
    this before the write, ask for `lines` after it.

    Args:
        role: The role being changed.
        kinds: The kinds whose items the save can reach; none means nothing is read.
        saver: The permissions, in the role's organization, of whoever saves.
    """

    # NOTE: every item of the kinds is read three times (ids the saver views, and
    # id and mask before and after) and compared here. Fine for a save dialog up to tens
    # of thousands of items; beyond that, count in the database against a temporary
    # table of the masks before.
    def __init__(
        self, role: Role, kinds: Sequence[EntityPermissionKind], saver: EffectivePermissions
    ):
        self._role = role
        self._kinds = kinds
        saver_resolver = EntityPermissionResolver(saver, role.org_id)
        self._viewable = {
            kind.code: set(saver_resolver.accessible(kind).values_list("pk", flat=True))
            for kind in kinds
        }
        self._before = self._masks()

    def lines(self) -> list[str]:
        after = self._masks()
        return [
            line
            for kind in self._kinds
            for line in self._lines_of(
                kind, self._before[kind.code], after[kind.code], self._viewable[kind.code]
            )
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
            kind.code: dict(resolver.with_actions(kind).values_list("pk", _MASK_ANNOTATION))
            for kind in self._kinds
        }

    @staticmethod
    def _lines_of(
        kind: EntityPermissionKind,
        before: Mapping[int, int],
        after: Mapping[int, int],
        viewable: AbstractSet[int],
    ) -> list[str]:
        lines = []
        # Create is held for a whole resource type, not on an item: only the kind's own
        # actions are counted.
        for bit, label in _ACTIONS:
            if not bit & kind.entity_actions:
                continue
            # An item another request stored in between has no mask on one side.
            gained = [
                item_id for item_id, mask in after.items() if mask & bit & ~before.get(item_id, 0)
            ]
            lost = [
                item_id for item_id, mask in before.items() if mask & bit & ~after.get(item_id, 0)
            ]
            if gained:
                lines.append(f"{label} will be added to {_counted_items(kind, gained, viewable)}.")
            if lost:
                lines.append(
                    f"{label} will be removed from {_counted_items(kind, lost, viewable)}."
                )
        return lines


def _item_line_start(kind: EntityPermissionKind, name: str) -> str:
    """Return how a line about one item starts: 'Flow "Refund bot"'."""
    return f'{_item_noun(kind.code).capitalize()} "{name}"'


def _counted_items(
    kind: EntityPermissionKind, item_ids: Sequence[int], viewable: AbstractSet[int]
) -> str:
    """Return "12 flows", "12 flows and 4 items you can't see" or "4 items you can't see"."""
    hidden_count = sum(item_id not in viewable for item_id in item_ids)
    visible_count = len(item_ids) - hidden_count
    counts = [
        f"{visible_count} {_plural(_item_noun(kind.code), visible_count)}" if visible_count else "",
        f"{hidden_count} {_plural('item', hidden_count)} you can't see" if hidden_count else "",
    ]
    return " and ".join(filter(None, counts))


def _plural(noun: str, count: int) -> str:
    return noun if count == 1 else f"{noun}s"
