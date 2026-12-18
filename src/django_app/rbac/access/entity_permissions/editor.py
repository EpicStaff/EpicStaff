"""The one place a role's access is written: Default Actions, the new-items setting, own rules."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import reduce
from operator import or_

from django.db import transaction

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions._editor_copy import RoleAccessCopyResult, _RoleAccessCopy
from rbac.access.entity_permissions._editor_diff import _AccessDiffWriter, _StoredAccess
from rbac.access.entity_permissions._editor_lines import _ChangeLines, _ImpactOnItems
from rbac.access.entity_permissions._editor_validation import _AccessChangeValidator
from rbac.access.entity_permissions.ceiling import EntityPermissionCeiling
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.registry import ENTITY_PERMISSION_KINDS
from rbac.models import Role, RolePermission

# Default Actions and computed mask of a resource type the role has no row for.
_NO_ROW = (0, 0)


@dataclass(frozen=True)
class EntityRuleChange:
    """A change of one role's own rule on one item.

    Attributes:
        kind: The item's kind.
        entity_id: Primary key of the item.
        mask: The actions the item holds from now on; 0 is no actions, which hides
            the item. A rule holds them only where they differ from what the item
            inherits after the save. None removes the rule: the item gets what it
            inherits after the save, the role's Default Actions (a file or folder: the
            nearest folder rule above first).
        include_inside: On a folder, also remove every own rule of the role on the items
            inside it, those the saver cannot view included, and those in the recycle
            bin that a restore puts inside it: everything inside then follows the
            folder, which gets `mask` (None: what it inherits). An item the save names
            itself keeps its own change.
    """

    kind: EntityPermissionKind
    entity_id: int
    mask: int | None
    include_inside: bool = False


@dataclass(frozen=True)
class RoleAccessChanges:
    """What one save changes in a role's access.

    Every stored item ends with its named change, else its old actions plus what is
    given everywhere, minus what is removed everywhere; a rule holds them only where
    they differ from what the item inherits (see `_KindRuleChanges`).

    Attributes:
        default_actions: The Default Actions of every resource type, as a bit mask per
            type; a type left out gets none. None leaves all Default Actions as they are.
            They are what new items get: an existing item keeps the actions it had,
            unless `keep_existing_item_actions` is false.
        auto_grant_new_entities: Per resource type, whether the Default Actions apply to
            items other roles create. Only the types being changed.
        entity_rules: The own rules to set or remove; an item is listed once at most.
        give_actions_everywhere: Per kind, the actions to give every stored item of the
            kind, those the saver cannot view or in the recycle bin included. An action
            an item cannot hold is left out for that item. The set must hold View
            next to any other action, judged on the set alone (on files Create alone
            is allowed: it reaches folders only).
        remove_actions_everywhere: Per kind, the actions to take out of every stored
            item of the kind, those the saver cannot view or in the recycle bin
            included. Taking out View takes out every action except Create on a folder
            (a drop box). An item `entity_rules` names, and every item inside a folder
            it names with `include_inside`, keeps its own change over both.
        keep_existing_item_actions: What the existing items do with the actions
            `default_actions` removes from a resource type with per-item rules: True
            keeps them on every item, False removes them from every item of every
            kind of the type, as `remove_actions_everywhere` does. None, not given,
            refuses such a removal unless `remove_actions_everywhere` already removes
            those actions from every kind of the type. Never needed to add actions.
    """

    default_actions: Mapping[str, int] | None
    auto_grant_new_entities: Mapping[str, bool]
    entity_rules: Sequence[EntityRuleChange]
    give_actions_everywhere: Mapping[EntityPermissionKind, int] = field(default_factory=dict)
    remove_actions_everywhere: Mapping[EntityPermissionKind, int] = field(default_factory=dict)
    keep_existing_item_actions: bool | None = None


@dataclass(frozen=True)
class RoleAccessChangeSummary:
    """What a save changed, or would change.

    Attributes:
        lines: Plain text, one line per change: a resource type's Default Actions, its
            new-items setting, an item the save names, the items of a kind that gain or
            lose actions everywhere, counted, and the kinds whose existing items keep
            their actions. A dry run adds how many items gain or lose each action.
            A number counts only the items the actor can view; the others are told
            as "some you don't have access to", never counted.
        changed: Whether anything stored differs from before.
    """

    lines: list[str]
    changed: bool


class _OwnRuleMasks:
    """Reads what a role's own rules give on each resource type, all items taken together.

    Every rule of the role counts, the rule of an item in the recycle bin too. The
    result only opens the resource-type gate, and each item is still checked on its
    own, so counting such a rule leaves the gate a little wide at most. Leaving it out
    would close the gate on an action the rule grants again once the item is restored.
    """

    def __init__(self, role: Role):
        self._role = role

    def by_resource_type(self) -> dict[str, int]:
        """Return the union of the role's rule masks per resource type, one query per kind."""
        masks: dict[str, int] = defaultdict(int)
        for kind in ENTITY_PERMISSION_KINDS.values():
            masks[kind.resource_type.value] |= self._of_kind(kind)
        return masks

    def _of_kind(self, kind: EntityPermissionKind) -> int:
        rules = kind.rule_model.objects.filter(role=self._role)
        # A mask is a handful of bits, so the distinct ones are few however many rules.
        return reduce(or_, rules.values_list("permissions", flat=True).distinct(), 0)


class RolePermissionEditor:
    """Writes a role's access: Default Actions, the new-items setting and own rules on items.

    Every write of these goes through `apply`, so one place validates them, keeps each
    row in place and keeps the computed mask (`RolePermission.allowed_permissions`,
    what the resource-type gate reads) in step with the rules. Access comes from the
    role and its rules alone; who created an item plays no part.
    """

    _ceiling = EntityPermissionCeiling()

    def apply(
        self,
        *,
        role: Role,
        changes: RoleAccessChanges,
        actor: EffectivePermissions,
        dry_run: bool = False,
    ) -> RoleAccessChangeSummary:
        """Validate the changes, write what differs and return what changed.

        Runs in one transaction; the caller holds the lock on the role row. Nothing
        is written when a change is refused.

        Args:
            role: The role to change.
            actor: The permissions, in the role's organization, of whoever asks. An
                item the actor cannot view is refused as "not found".
            dry_run: Write nothing: everything runs and is rolled back. The summary
                then also counts the items that would gain or lose each action.

        Raises:
            FormValidationError: A change is refused (400); names every refused
                resource type, kind given everywhere and item with its reason. An
                item of another organization, in the recycle bin, missing or hidden
                from the actor is "Not found." alike.
            PermissionEscalationError: The changes are valid, but give the role an
                action the actor does not hold (403); see `EntityPermissionCeiling`.
        """
        with transaction.atomic():
            summary = self._apply(role, changes, actor, dry_run=dry_run)
            if dry_run:
                # Rolls back this block alone: the caller's transaction stays usable.
                transaction.set_rollback(True)
        return summary

    def copy_access(
        self, *, source: Role, target: Role, actor: EffectivePermissions
    ) -> RoleAccessCopyResult:
        """Copy a role's access onto a role just created, held to the escalation ceiling.

        Copies the Default Actions and the new-items settings, and, when the target is
        in the source's organization, every own rule of the source: also those on items
        the actor cannot view or in the recycle bin, which `apply` would refuse as "not
        found". Runs in one transaction; nothing is written when the copy is refused.

        Args:
            source: The role copied, built-in or custom.
            target: A custom role just created, with no access yet; its
                `permissions_set` must not be prefetched, the ceiling reads it.
            actor: The permissions, in the target's organization, of whoever copies.

        Returns:
            Whether the own rules were copied (false when the target is in another
            organization than the source; true for a built-in source, which has none),
            and the audit lines for the copy.

        Raises:
            PermissionEscalationError: The copy holds an action the actor does not:
                by default, on an item, or on items other roles create later. Of items the
                actor cannot view it only says that they exist. The caller rolls the
                target back.
        """
        copy = _RoleAccessCopy(source, target, actor)
        with transaction.atomic():
            lines = copy.write()
            self.recompute_allowed(target)
            # A copy is a creation: everything it holds is a gain, as for a role handed
            # to a person.
            self._ceiling.assert_role_within(actor=actor, org_id=target.org_id, role=target)
        return RoleAccessCopyResult(copy.copies_own_rules, lines)

    def recompute_allowed(self, role: Role) -> None:
        """Store the computed mask of each of the role's resource types.

        The mask is the type's Default Actions plus the actions of every own rule of
        the role on the type's items, rules of items in the recycle bin included: a
        restored item needs no recompute. A type without per-item rules keeps its
        Default Actions. A type the role has rules on but no row for gets a row with
        no Default Actions, to hold the mask.
        """
        rule_masks = _OwnRuleMasks(role).by_resource_type()
        stored = {
            resource_type: (default_actions, allowed)
            for resource_type, default_actions, allowed in RolePermission.objects.filter(
                role=role
            ).values_list("resource_type", "permissions", "allowed_permissions")
        }
        computed = {
            resource_type: stored.get(resource_type, _NO_ROW)[0] | rule_masks.get(resource_type, 0)
            for resource_type in {*stored, *rule_masks}
        }
        RolePermission.objects.bulk_create(
            [
                RolePermission(role=role, resource_type=resource_type, allowed_permissions=mask)
                for resource_type, mask in computed.items()
                if mask != stored.get(resource_type, _NO_ROW)[1]
            ],
            update_conflicts=True,
            unique_fields=["role", "resource_type"],
            update_fields=["allowed_permissions"],
        )

    def _apply(
        self,
        role: Role,
        changes: RoleAccessChanges,
        actor: EffectivePermissions,
        *,
        dry_run: bool,
    ) -> RoleAccessChangeSummary:
        validator = _AccessChangeValidator(role, actor)
        targets = validator.validate(changes)
        diff = _StoredAccess(role, actor).diff_to(changes, targets)
        self._ceiling.assert_save_within(
            actor=actor,
            org_id=role.org_id,
            role=role,
            before=diff.access_before,
            after=diff.access_after,
        )
        # Only a dry run counts the items it changes for each action.
        impact = _ImpactOnItems(role, diff.kinds_with_changed_access if dry_run else (), actor)
        _AccessDiffWriter(role).write(diff)
        self.recompute_allowed(role)
        return RoleAccessChangeSummary(
            lines=[*_ChangeLines(diff).lines(), *impact.lines()],
            changed=diff.changed,
        )
