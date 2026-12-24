"""What one save changes in a role's stored access, and the writing of it."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db.models import Model

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions._editor_rules import _ItemChange, _KindRuleChanges, _KindSave
from rbac.access.entity_permissions.ceiling import RoleAccessSnapshot
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.registry import kinds_of
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role, RolePermission

if TYPE_CHECKING:
    from rbac.access.entity_permissions.editor import RoleAccessChanges

_ROW_KEY = ["role", "resource_type"]
# What a resource type holds while the role has no row for it.
_NO_ACTIONS = 0


@dataclass(frozen=True)
class _DefaultActionsChange:
    resource_type: str
    before: int
    after: int


@dataclass(frozen=True)
class _AccessDiff:
    """The differences between a role's stored access and what a save asks for.

    Holds only what really differs: saving what is already stored gives an empty diff.

    Attributes:
        stored_default_actions: The permissions for new items before the save, by resource type;
            the changes are read against them.
        items: Every item whose rule or actions the save changes (`_ItemChange`), the
            items it names first, in the order listed.
        items_follow_default_actions: The role holds no rules (a built-in role): its
            permissions for new items reach every item, and no item is read to keep its actions.
    """

    default_actions: tuple[_DefaultActionsChange, ...]
    items: tuple[_ItemChange, ...]
    stored_default_actions: Mapping[str, int]
    items_follow_default_actions: bool = False

    @property
    def rules(self) -> tuple[_ItemChange, ...]:
        """The item changes that add, change or remove an own rule: what is written and
        held to the ceiling. An item whose actions change while no rule of its own does
        follows what it inherits (the permissions for new items, or a folder rule above it), which
        the ceiling already judges."""
        return tuple(change for change in self.items if change.changes_rule)

    @property
    def changed(self) -> bool:
        return bool(self.default_actions or self.rules)

    @property
    def kinds_with_changed_access(self) -> tuple[EntityPermissionKind, ...]:
        """The kinds where some item gets other actions.

        A kind whose changes only keep the actions its items had (rules written or
        deleted on a change of the permissions for new items) is left out.
        """
        by_default = (
            (kind for change in self.default_actions for kind in kinds_of(change.resource_type))
            if self.items_follow_default_actions
            else ()
        )
        by_item = (change.kind for change in self.items if change.changes_actions)
        return tuple(dict.fromkeys([*by_default, *by_item]))

    @property
    def access_before(self) -> RoleAccessSnapshot:
        """The role's access as stored, at what the save changes."""
        return RoleAccessSnapshot(
            default_actions=self.stored_default_actions,
            entity_rules={
                (change.kind, change.entity_id): change.rule_before for change in self.rules
            },
        )

    @property
    def access_after(self) -> RoleAccessSnapshot:
        """The role's access once the diff is written, at what the save changes."""
        default_actions = {
            **self.stored_default_actions,
            **{change.resource_type: change.after for change in self.default_actions},
        }
        return RoleAccessSnapshot(
            default_actions=default_actions,
            entity_rules={
                (change.kind, change.entity_id): change.rule_after for change in self.rules
            },
        )


class _StoredAccess:
    """Reads the access a role has stored and compares a save's changes with it.

    Args:
        saver: The permissions, in the role's organization, of whoever saves: the rules
            the save changes without naming them are told apart by whether the saver can
            view their items.
    """

    def __init__(self, role: Role, saver: EffectivePermissions):
        self._role = role
        self._saver = EntityPermissionResolver(saver, role.org_id)

    def diff_to(
        self, changes: "RoleAccessChanges", targets: Mapping[tuple[str, int], Model]
    ) -> _AccessDiff:
        """Return what `changes` would change.

        Args:
            targets: The items the rule changes are about, by kind code and id.
        """
        stored_default_actions = self._rows()
        default_action_changes = tuple(
            self._default_action_changes(stored_default_actions, changes.default_actions)
        )
        return _AccessDiff(
            default_actions=default_action_changes,
            items=self._item_changes(
                changes, targets, stored_default_actions, default_action_changes
            ),
            stored_default_actions=stored_default_actions,
            items_follow_default_actions=self._role.is_built_in,
        )

    def _rows(self) -> dict[str, int]:
        """Permissions for new items of each resource type the role has a row for."""
        rows = RolePermission.objects.filter(role=self._role).order_by("resource_type")
        return dict(rows.values_list("resource_type", "permissions"))

    @staticmethod
    def _default_action_changes(
        rows: Mapping[str, int], default_actions: Mapping[str, int] | None
    ) -> Iterable[_DefaultActionsChange]:
        if default_actions is None:
            return
        # The map is the whole of the permissions for new items: a type it leaves out has none.
        left_out = dict.fromkeys(rows, _NO_ACTIONS)
        for resource_type, after in {**left_out, **default_actions}.items():
            before = rows.get(resource_type, _NO_ACTIONS)
            if after != before:
                yield _DefaultActionsChange(resource_type, before, after)

    def _item_changes(
        self,
        changes: "RoleAccessChanges",
        targets: Mapping[tuple[str, int], Model],
        stored_default_actions: Mapping[str, int],
        default_action_changes: Sequence[_DefaultActionsChange],
    ) -> tuple[_ItemChange, ...]:
        """The item changes of every kind the save reaches, the named ones first in the
        order listed.

        One read per kind (`_KindRuleChanges`).
        """
        # A built-in role holds no rules (its validation refuses them): its permissions for new
        # items reach every item, existing ones included.
        if self._role.is_built_in:
            return ()
        default_actions_after = {
            **stored_default_actions,
            **{change.resource_type: change.after for change in default_action_changes},
        }
        named_by_kind: dict[EntityPermissionKind, dict] = defaultdict(dict)
        for rule in changes.entity_rules:
            named_by_kind[rule.kind][rule.entity_id] = rule
        kinds = dict.fromkeys(
            [
                *(
                    kind
                    for change in default_action_changes
                    for kind in kinds_of(change.resource_type)
                ),
                *changes.give_actions_everywhere,
                *changes.remove_actions_everywhere,
                *named_by_kind,
            ]
        )
        item_changes: list[_ItemChange] = []
        for kind in kinds:
            resource_type = kind.resource_type.value
            before = stored_default_actions.get(resource_type, _NO_ACTIONS)
            after = default_actions_after.get(resource_type, _NO_ACTIONS)
            removed = changes.remove_actions_everywhere.get(kind, _NO_ACTIONS)
            if changes.keep_existing_item_actions is False:
                # The actions the permissions for new items lose leave every existing item too.
                removed |= before & ~after
            save = _KindSave(
                kind=kind,
                default_actions_before=before,
                default_actions_after=after,
                named=named_by_kind.get(kind, {}),
                given=changes.give_actions_everywhere.get(kind, _NO_ACTIONS),
                removed=removed,
            )
            item_changes.extend(_KindRuleChanges(self._role, self._saver, save, targets).evaluate())
        listed = {
            (rule.kind, rule.entity_id): index for index, rule in enumerate(changes.entity_rules)
        }
        # Stable: the changes the save does not name keep their order after the named ones.
        item_changes.sort(
            key=lambda change: listed.get((change.kind, change.entity_id), len(listed))
        )
        return tuple(item_changes)


class _AccessDiffWriter:
    """Writes a diff into a role's rows, each row in place.

    A `RolePermission` row is never deleted: a type left with no permissions for new items keeps
    its row. Writing the computed mask (`allowed_permissions`) is not done here.
    """

    def __init__(self, role: Role):
        self._role = role

    def write(self, diff: _AccessDiff) -> None:
        self._upsert_default_actions(
            {change.resource_type: change.after for change in diff.default_actions}
        )
        rules_by_kind = defaultdict(list)
        for change in diff.rules:
            rules_by_kind[change.kind].append(change)
        for kind, changes in rules_by_kind.items():
            self._write_rules(kind, changes)

    def _upsert_default_actions(self, mask_by_resource_type: Mapping[str, int]) -> None:
        """Set the permissions for new items of the given types; a type without a row gets one."""
        RolePermission.objects.bulk_create(
            [
                RolePermission(role=self._role, resource_type=resource_type, permissions=mask)
                for resource_type, mask in mask_by_resource_type.items()
            ],
            update_conflicts=True,
            unique_fields=_ROW_KEY,
            update_fields=["permissions"],
        )

    def _write_rules(self, kind: EntityPermissionKind, changes: Sequence[_ItemChange]) -> None:
        item_id = f"{kind.link_field}_id"
        kind.rule_model.objects.bulk_create(
            [
                kind.rule_model(
                    role=self._role, permissions=change.rule_after, **{item_id: change.entity_id}
                )
                for change in changes
                if change.rule_after is not None
            ],
            update_conflicts=True,
            unique_fields=["role", kind.link_field],
            update_fields=["permissions"],
        )
        removed_ids = [change.entity_id for change in changes if change.rule_after is None]
        if removed_ids:
            removed = kind.rule_model.objects.filter(
                role=self._role, **{f"{item_id}__in": removed_ids}
            )
            # One DELETE that names the items, nothing read first. A plain `delete()` would
            # read every rule to send `post_delete`, whose recompute of the computed mask
            # this editor already does itself; nothing points at a rule, so no cascade is
            # skipped either.
            removed._raw_delete(removed.db)
