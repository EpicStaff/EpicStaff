"""The plain lines that say what a save changes in a role, and what that does to items."""

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from functools import reduce
from operator import or_
from typing import TYPE_CHECKING

from rbac.access.catalog import RESOURCE_TYPE_METADATA
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions._wording import (
    _ACTIONS,
    _FUTURE_ROW_WORDS,
    _action_labels,
    _flat_row_words,
    _FutureRowWords,
    _item_noun,
)
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, EntityPermissionKind
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role, RolePermission

if TYPE_CHECKING:
    from rbac.access.entity_permissions._editor_diff import (
        _AccessDiff,
        _DefaultActionsChange,
    )
    from rbac.access.entity_permissions._editor_rules import _ItemChange

_RESOURCE_TYPE_LABELS = {entry["code"]: entry["label"] for entry in RESOURCE_TYPE_METADATA}


def _listed(mask: int) -> str:
    return ", ".join(_action_labels(mask))


def _added_and_removed(before: int, after: int) -> str:
    """Return the permissions added, each after "+ ", then those removed, after a minus sign.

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


def _future_row_words(resource_type: str) -> _FutureRowWords:
    """Return how people read the role's permissions for new items of a resource type; a
    type missing from `_FUTURE_ROW_WORDS` is read under its own name."""
    return _FUTURE_ROW_WORDS.get(resource_type) or _flat_row_words(
        _resource_type_noun(resource_type)
    )


class _ChangeLines:
    """Says what one save changed in a role, told by what happens to the items' permissions.

    One line per resource type whose permissions for new items change, one per item the
    save names, one counted line per kind for what is given or removed everywhere, and one
    line per kind whose existing items keep their permissions while the permissions for new
    items change. Items the save does not name are only counted, never listed.

    The one wording of these lines, for the role's audit record and for the save
    dialog alike, so every line names the resource type or the item it is about. A
    number counts only the items the saver can view (`_told_without_hidden_number`).
    """

    def __init__(self, diff: "_AccessDiff"):
        self._diff = diff

    def lines(self) -> list[str]:
        return [
            *map(self._default_actions_line, self._diff.default_actions),
            *self._named_item_lines(),
            *self._removed_everywhere_lines(),
            *self._given_everywhere_lines(),
            *self._kept_lines(),
        ]

    def _named_item_lines(self) -> list[str]:
        """One line per item the save names, unless its actions stay as they were; the
        rules a folder's reset takes along are counted in that folder's line, or in a
        line of their own when the folder had nothing to reset."""
        inside: dict[tuple[EntityPermissionKind, int], list[_ItemChange]] = defaultdict(list)
        for change in self._diff.items:
            if change.inside_folder is not None:
                inside[change.kind, change.inside_folder.entity_id].append(change)
        lines = []
        for change in self._diff.items:
            if change.named is None or (line := self._named_item_line(change)) is None:
                continue
            taken_along = inside.pop((change.kind, change.entity_id), None)
            if taken_along:
                line += f", and {self._counted_rules(taken_along)}"
            lines.append(line)
        for changes in inside.values():
            folder = _item_line_start(changes[0].kind, changes[0].inside_folder.name)
            lines.append(f"{folder}: {self._counted_rules(changes)} removed")
        return lines

    def _removed_everywhere_lines(self) -> list[str]:
        """One line per kind whose items lose permissions by being removed everywhere:
        "Removed Edit from 7 flows and from some you don't have access to." It names the
        permissions that really went, View taking the others along, not those asked for."""
        lines = []
        for kind, changes in self._changes_by_kind(lambda change: change.lost_by_removing).items():
            removed = reduce(or_, (change.lost_by_removing for change in changes))
            items = _counted_changes(kind, changes, preposition="from")
            lines.append(f"Removed {_listed(removed)} from {items}.")
        return lines

    def _given_everywhere_lines(self) -> list[str]:
        """One line per kind whose items gain permissions by being given them everywhere:
        "Added Edit to 7 flows." It names the permissions that really came, not those asked
        for."""
        lines = []
        for kind, changes in self._changes_by_kind(lambda change: change.gained_by_giving).items():
            given = reduce(or_, (change.gained_by_giving for change in changes))
            items = _counted_changes(kind, changes, preposition="to")
            lines.append(f"Added {_listed(given)} to {items}.")
        return lines

    def _kept_lines(self) -> list[str]:
        """One line per kind whose items keep their permissions while the permissions for new
        items they inherit change: "Existing flows keep their permissions."; the items are
        never listed."""
        return [
            f"Existing {_plural(_item_noun(kind.code), 2)} keep their permissions."
            for kind in self._changes_by_kind(lambda change: change.kept_from_default)
        ]

    def _changes_by_kind(
        self, counted: Callable[["_ItemChange"], object]
    ) -> dict[EntityPermissionKind, list["_ItemChange"]]:
        """The item changes `counted` picks, by kind, in the order of the diff."""
        by_kind: dict[EntityPermissionKind, list[_ItemChange]] = defaultdict(list)
        for change in self._diff.items:
            if counted(change):
                by_kind[change.kind].append(change)
        return by_kind

    @staticmethod
    def _counted_rules(changes: Sequence["_ItemChange"]) -> str:
        """Return "3 rules inside it": the rules removed with a folder.

        A folder reset removes only rules on items the saver can view (an item in the
        recycle bin as if restored), so each is counted.
        """
        return f"{len(changes)} {_plural('rule', len(changes))} inside it"

    @staticmethod
    def _default_actions_line(change: "_DefaultActionsChange") -> str:
        """Return "Future flow permissions: + Edit", or "LLM configs: + Edit" for a resource
        type without items, named as the role editor draws its row."""
        words = _FUTURE_ROW_WORDS.get(change.resource_type)
        if words is None:
            row = _resource_type_noun(change.resource_type)
            row = row[0].upper() + row[1:]
        else:
            row = f"Future {words.noun} permissions"
        return f"{row}: {_added_and_removed(change.before, change.after)}"

    @staticmethod
    def _named_item_line(change: "_ItemChange") -> str | None:
        """Say what the save did to an item it names; None when its permissions stay as they
        were.

        Told by the item's permissions, never by its rule: a rule deleted because the named
        permissions equal what the item inherits is no reset. Only a named reset says so.
        An item that had no rule is "set to" its new permissions.
        """
        item = _item_line_start(change.kind, change.name)
        if change.named.mask is None:
            return f"{item}: reset to {_future_row_words(change.kind.resource_type).reset_to}"
        if change.actions_after == change.actions_before:
            return None
        if change.rule_before is None:
            return f"{item}: set to {_listed(change.actions_after) or 'no permissions'}"
        return f"{item}: {_added_and_removed(change.actions_before, change.actions_after)}"


class _ImpactOnItems:
    """Counts the items one save gives a permission on and the items it takes one from.

    Compares the role's permissions on every item of the given kinds before and after the
    write, as the resolver answers them. So the counts follow whatever decides an item's
    permissions: the role's permissions for new items, its own rule, a folder rule above it.

    A number counts only the items the saver can view; the others are never named nor
    counted: "Export will be removed from 12 flows and from some items you don't have access
    to."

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
        # answer with the permissions for new items it had before the write.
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
                items = _counted_items(kind, gained, viewable, preposition="to")
                lines.append(f"{label} will be added to {items}.")
            if lost:
                items = _counted_items(kind, lost, viewable, preposition="from")
                lines.append(f"{label} will be removed from {items}.")
        return lines


def _item_line_start(kind: EntityPermissionKind, name: str) -> str:
    """Return how a line about one item starts: 'Flow "Refund bot"'."""
    return f'{_item_noun(kind.code).capitalize()} "{name}"'


def _told_without_hidden_number(
    viewable_count: int,
    *,
    any_hidden: bool,
    counted: Callable[[int], str],
    hidden_too: str,
    hidden_only: str,
) -> str:
    """Return how many items something reached, with a number for those the reader can view only.

    The one place that keeps a line from telling how many items its reader cannot view:
    those are told as "some", never counted. At least one item was reached.

    Args:
        viewable_count: How many of the items the reader can view.
        any_hidden: Some of the items are hidden from the reader.
        counted: The words for the viewable items, given their number: "5 flows".
        hidden_too: What follows "and" when items are hidden too: "from some you don't have
            access to".
        hidden_only: The words when every item is hidden: "some flows you don't have
            access to".
    """
    if not viewable_count:
        return hidden_only
    told = counted(viewable_count)
    return f"{told} and {hidden_too}" if any_hidden else told


def _counted_changes(
    kind: EntityPermissionKind, changes: Sequence["_ItemChange"], *, preposition: str
) -> str:
    """Return "7 flows", "7 flows and from some you don't have access to" or "some flows you
    don't have access to"."""
    viewable_count = sum(not change.hidden for change in changes)
    noun = _item_noun(kind.code)
    return _told_without_hidden_number(
        viewable_count,
        any_hidden=viewable_count < len(changes),
        counted=lambda count: f"{count} {_plural(noun, count)}",
        hidden_too=f"{preposition} some you don't have access to",
        hidden_only=f"some {_plural(noun, 2)} you don't have access to",
    )


def _counted_items(
    kind: EntityPermissionKind,
    item_ids: Sequence[int],
    viewable: AbstractSet[int],
    *,
    preposition: str,
) -> str:
    """Return "12 flows", "12 flows and from some items you don't have access to" or "some
    items you don't have access to"."""
    viewable_count = sum(item_id in viewable for item_id in item_ids)
    noun = _item_noun(kind.code)
    return _told_without_hidden_number(
        viewable_count,
        any_hidden=viewable_count < len(item_ids),
        counted=lambda count: f"{count} {_plural(noun, count)}",
        hidden_too=f"{preposition} some items you don't have access to",
        hidden_only="some items you don't have access to",
    )


def _plural(noun: str, count: int) -> str:
    return noun if count == 1 else f"{noun}s"
