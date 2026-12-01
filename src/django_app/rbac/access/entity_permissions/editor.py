"""The one place a role's access is written: Default Actions, the new-items setting, own rules."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import reduce
from operator import or_

from django.db import transaction
from django.db.models import Model

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions._editor_diff import _AccessDiffWriter, _StoredAccess
from rbac.access.entity_permissions._editor_lines import _ChangeLines, _ImpactOnItems
from rbac.access.entity_permissions._editor_validation import _AccessChangeValidator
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
        mask: The actions the rule holds from now on; 0 is a rule with no actions,
            which hides the item. None removes the rule: the item follows the role's
            Default Actions again (a file or folder: the nearest folder rule first).
    """

    kind: EntityPermissionKind
    entity_id: int
    mask: int | None


@dataclass(frozen=True)
class RoleAccessChanges:
    """What one save changes in a role's access.

    Attributes:
        default_actions: The Default Actions of every resource type, as a bit mask per
            type; a type left out gets none. None leaves all Default Actions as they are.
        auto_grant_new_entities: Per resource type, whether the Default Actions apply to
            items other roles create. Only the types being changed.
        entity_rules: The own rules to set or remove; an item is listed once at most.
    """

    default_actions: Mapping[str, int] | None
    auto_grant_new_entities: Mapping[str, bool]
    entity_rules: Sequence[EntityRuleChange]


@dataclass(frozen=True)
class RoleAccessChangeSummary:
    """What a save changed, or would change.

    Attributes:
        lines: Plain text, one line per change: a resource type's Default Actions, its
            new-items setting, an own rule added, changed or removed. A dry run adds
            how many items gain or lose each action.
        changed: Whether anything stored differs from before.
    """

    lines: list[str]
    changed: bool


class _AccessCeiling:
    """Holds what an actor hands out through a role against the actor's own access.

    Allows everything for now. Until it checks, `RoleManagementService` holds the
    Default Actions of a save against the actor's own before it calls the editor.
    """

    def __init__(self, actor: EffectivePermissions):
        self._actor = actor

    def assert_within(
        self, changes: RoleAccessChanges, targets: Mapping[tuple[str, int], Model]
    ) -> None:
        """Refuse changes that give more than the actor holds.

        Args:
            targets: The items the rule changes are about, by kind code and id, each
                with the actor's own actions on it in `entity_permissions_mask`.
        """
        # TODO: refuse Default Actions and own rules beyond the actor's own access.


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
                resource type and item with its reason. An item of another
                organization, in the recycle bin, missing or hidden from the actor is
                "Not found." alike.
        """
        with transaction.atomic():
            summary = self._apply(role, changes, actor, with_impact=dry_run)
            if dry_run:
                # Rolls back this block alone: the caller's transaction stays usable.
                transaction.set_rollback(True)
        return summary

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
        with_impact: bool,
    ) -> RoleAccessChangeSummary:
        targets = _AccessChangeValidator(role, actor).validate(changes)
        _AccessCeiling(actor).assert_within(changes, targets)
        diff = _StoredAccess(role).diff_to(changes, targets)
        impact = _ImpactOnItems(role, diff.kinds_with_changed_access if with_impact else ())
        _AccessDiffWriter(role).write(diff)
        self.recompute_allowed(role)
        return RoleAccessChangeSummary(
            lines=[*_ChangeLines(diff).lines(), *impact.lines()], changed=diff.changed
        )
