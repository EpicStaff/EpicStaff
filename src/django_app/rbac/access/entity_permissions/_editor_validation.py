"""The checks a role's access changes pass before anything is written."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from django.db.models import Model

from rbac.access.bitmask import actions_to_bitmask
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions._editor_lines import _listed
from rbac.access.entity_permissions.dependencies import ActionDependencies
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.registry import _has_auto_grant, kinds_of
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role, RolePermission
from rbac.validation.base import BaseRBACValidator, FieldError

if TYPE_CHECKING:
    from rbac.access.entity_permissions.editor import EntityRuleChange, RoleAccessChanges

# The fields are the keys the role endpoints take these changes under. An error about one
# entry of a list names it by its position in the request, `entity_permission_changes.3`,
# as `RoleValidationService` does. That position is the change's position here: these
# checks run only after `RoleValidationService` passed, so every entry was cleaned, in
# order, and a kind is listed once at most. `permissions` is the exception: an entry
# granting nothing is dropped when cleaned, and a removed resource type is not listed at
# all, so an error about a resource type names the whole field.
_DEFAULT_ACTIONS_FIELD = "permissions"
_AUTO_GRANT_FIELD = "auto_grant_new_entities"
_RULES_FIELD = "entity_permission_changes"
_GIVEN_EVERYWHERE_FIELD = "give_actions_everywhere"
_REMOVED_EVERYWHERE_FIELD = "remove_actions_everywhere"

_NOT_FOUND = "Not found."
_SHARED_ITEM = "A built-in item is shared by every organization and cannot have its own rule."
_LISTED_TWICE = "Listed more than once; list each item at most once."
_BUILT_IN_ROLE = "A built-in role cannot have this."
_NO_AUTO_GRANT = "This resource type has no such setting."
_NOTHING_INSIDE = "Only a folder has rules inside it to reset."
_EXISTING_ITEMS_UNDECIDED = (
    "Removing a Default Action needs keep_existing_item_actions: true keeps the action on "
    "existing items, false removes it from them too."
)


class _RuleTargets:
    """Reads the items a save's rule changes are about, as far as the actor may know of them.

    An item is found when it is stored in the role's organization (or shared with it),
    is outside the recycle bin, is not a row the model keeps internal, and the actor
    can view it. Anything else is left out, whatever the reason, so the caller answers
    it like an item that does not exist.

    Each item found carries `entity_permissions_mask`, the actor's own actions on it.
    """

    def __init__(self, role: Role, actor: EffectivePermissions):
        self._resolver = EntityPermissionResolver(actor, role.org_id)

    def read(self, rules: Sequence["EntityRuleChange"]) -> dict[tuple[str, int], Model]:
        """Return the items found, by kind code and id, in one query per kind."""
        entity_ids = defaultdict(list)
        for rule in rules:
            entity_ids[rule.kind].append(rule.entity_id)
        return {
            (kind.code, item.pk): item
            for kind, ids_of_kind in entity_ids.items()
            for item in self._items(kind, ids_of_kind)
        }

    def _items(self, kind: EntityPermissionKind, entity_ids: Sequence[int]) -> Sequence[Model]:
        viewable = self._resolver.accessible(kind).filter(pk__in=entity_ids)
        return list(viewable.only("org", kind.name_field, *kind._rule_item_fields))


class _AccessChangeValidator(BaseRBACValidator):
    """Refuses access changes a role must not hold, naming every one of them at once.

    The static shape of a request is checked before this, by `RoleValidationService`;
    here is what needs the role, the actor and the stored items.

    Args:
        role: The role being changed.
        actor: Whoever asks for the change; an item they cannot view is "not found".
    """

    def __init__(self, role: Role, actor: EffectivePermissions):
        self._role = role
        self._targets = _RuleTargets(role, actor)

    def validate(self, changes: "RoleAccessChanges") -> Mapping[tuple[str, int], Model]:
        """Return the items the rule changes are about, by kind code and id.

        Raises:
            FormValidationError: A change is refused; carries one field error per
                resource type, kind given everywhere or item, with the reason.
        """
        # A built-in role belongs to no organization, so there are no items to read for it.
        self._raise_if_any(self._built_in_role_errors(changes))
        targets = self._targets.read(changes.entity_rules)
        self._raise_if_any(
            [
                *self._default_action_errors(changes.default_actions or {}),
                *self._existing_items_undecided_errors(changes),
                *self._auto_grant_errors(changes.auto_grant_new_entities),
                *self._given_everywhere_errors(changes.give_actions_everywhere),
                *self._rule_errors(changes.entity_rules, targets),
            ]
        )
        return targets

    def _built_in_role_errors(self, changes: "RoleAccessChanges") -> list[FieldError]:
        if not self._role.is_built_in:
            return []
        refused = {
            _AUTO_GRANT_FIELD: changes.auto_grant_new_entities,
            _RULES_FIELD: changes.entity_rules,
            _GIVEN_EVERYWHERE_FIELD: changes.give_actions_everywhere,
            _REMOVED_EVERYWHERE_FIELD: changes.remove_actions_everywhere,
        }
        return [FieldError(field, _BUILT_IN_ROLE) for field, given in refused.items() if given]

    def _default_action_errors(self, default_actions: Mapping[str, int]) -> list[FieldError]:
        errors = []
        for resource_type, mask in default_actions.items():
            for dependencies in self._dependencies_of(resource_type):
                lacking = dependencies.violations(mask)
                if lacking:
                    reason = _requires(dependencies, lacking)
                    errors.append(FieldError(f"{_DEFAULT_ACTIONS_FIELD}.{resource_type}", reason))
        return errors

    def _existing_items_undecided_errors(self, changes: "RoleAccessChanges") -> list[FieldError]:
        """Refuse removing a Default Action without saying what the existing items do with it.

        A removal counts only for the actions an item of the type can hold: on a type
        without per-item rules, or of an action no item holds (Create on flows), no
        existing item is concerned. `keep_existing_item_actions` decides it, or the same
        save removing those actions everywhere from every kind of the type. A role being
        created has no Default Actions to remove; a built-in role holds no rules, so its
        items always follow its Default Actions.
        """
        if (
            changes.default_actions is None
            or changes.keep_existing_item_actions is not None
            or self._role.is_built_in
        ):
            return []
        stored = RolePermission.objects.filter(role=self._role).values_list(
            "resource_type", "permissions"
        )
        errors = []
        for resource_type, before in stored:
            lost = before & ~changes.default_actions.get(resource_type, 0)
            removed_from_items = {
                kind: lost & int(kind._actions_a_rule_may_hold) for kind in kinds_of(resource_type)
            }
            if any(
                removed & ~changes.remove_actions_everywhere.get(kind, 0)
                for kind, removed in removed_from_items.items()
            ):
                errors.append(
                    FieldError(
                        f"{_DEFAULT_ACTIONS_FIELD}.{resource_type}", _EXISTING_ITEMS_UNDECIDED
                    )
                )
        return errors

    @staticmethod
    def _dependencies_of(resource_type: str) -> list[ActionDependencies]:
        # The kinds of one type are drawn as one row, so the row answers to each of
        # them; kinds that ask the same are asked once.
        of_kinds = dict.fromkeys(kind.dependencies for kind in kinds_of(resource_type))
        return list(of_kinds) or [ActionDependencies()]

    @staticmethod
    def _auto_grant_errors(auto_grant: Mapping[str, bool]) -> list[FieldError]:
        return [
            FieldError(f"{_AUTO_GRANT_FIELD}.{resource_type}", _NO_AUTO_GRANT)
            for resource_type in auto_grant
            if not _has_auto_grant(resource_type)
        ]

    @staticmethod
    def _given_everywhere_errors(given: Mapping[EntityPermissionKind, int]) -> list[FieldError]:
        """Refuse a set given everywhere that holds an action without View.

        The set alone decides, whatever the items hold: a refusal never tells what an item,
        perhaps one the actor cannot view, holds. It is judged as on a folder, so on files
        Create alone is allowed, which reaches folders only (a drop box); a kind without
        folders exempts nothing there either.
        """
        errors = []
        for index, (kind, mask) in enumerate(given.items()):
            lacking = kind.dependencies.violations(mask, is_folder_rule=True)
            if lacking:
                reason = _requires(kind.dependencies, lacking)
                errors.append(FieldError(f"{_GIVEN_EVERYWHERE_FIELD}.{index}.actions", reason))
        return errors

    def _rule_errors(
        self, rules: Sequence["EntityRuleChange"], targets: Mapping[tuple[str, int], Model]
    ) -> list[FieldError]:
        times_listed = Counter((rule.kind.code, rule.entity_id) for rule in rules)
        # Keyed by item: an item listed twice is named once, at its first position.
        errors = {}
        for index, rule in enumerate(rules):
            item_key = (rule.kind.code, rule.entity_id)
            if item_key in errors:
                continue
            listed_twice = _LISTED_TWICE if times_listed[item_key] > 1 else None
            reason = listed_twice or self._refusal(rule, targets.get(item_key))
            if reason:
                errors[item_key] = FieldError(f"{_RULES_FIELD}.{index}", reason)
        return list(errors.values())

    def _refusal(self, rule: "EntityRuleChange", item: Model | None) -> str | None:
        """Return why the rule change is refused, or None when it may be written."""
        if item is None:
            return _NOT_FOUND
        # An item the organization does not own is one shared by all of them.
        if item.org_id != self._role.org_id:
            return _SHARED_ITEM
        if rule.include_inside and not rule.kind._is_folder(item):
            return _NOTHING_INSIDE
        if rule.mask is None:
            return None
        kind = rule.kind
        not_holdable = rule.mask & ~int(kind._rule_actions_on(item))
        if not_holdable:
            return f"{_listed(not_holdable)} cannot be held on this item."
        lacking = kind.dependencies.violations(rule.mask, is_folder_rule=kind._is_folder(item))
        return _requires(kind.dependencies, lacking) if lacking else None


def _requires(dependencies: ActionDependencies, lacking_action_codes: Sequence[str]) -> str:
    lacking = _listed(actions_to_bitmask(lacking_action_codes))
    return f"{lacking} cannot be given without {_listed(dependencies.required_by_every_action)}."
