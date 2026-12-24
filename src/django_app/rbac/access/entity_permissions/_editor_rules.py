"""The one formula that decides each item's actions after a role save, and where a rule holds them."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, NamedTuple

from django.db.models import Exists, Model, OuterRef, Subquery

from rbac.access.bitmask import actions_to_bitmask
from rbac.access.entity_permissions._inheritance import _differs_from_inherited
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role

if TYPE_CHECKING:
    from rbac.access.entity_permissions.editor import EntityRuleChange

# The annotations each item is read with: the role's stored rule on it (None for no
# rule), whether the saver can view it, and, when the save resets a folder with what is
# inside it, whether the saver can view it as if restored from the recycle bin.
_STORED_RULE = "stored_rule_mask"
_SAVER_CAN_VIEW = "saver_can_view"
_SAVER_CAN_VIEW_RESTORED = "saver_can_view_restored"


class _ResetFolder(NamedTuple):
    """A folder whose removed rule takes along the rules inside it that the saver can view
    (`include_inside`)."""

    entity_id: int
    name: str


@dataclass(frozen=True)
class _ItemChange:
    """One item a save changes: its own rule, its actions, or both.

    `rule_before` and `rule_after` are the item's own rule, None standing for "no rule";
    only a change where they differ is written and held to the ceiling (`changes_rule`).
    An item whose actions change while its rule stays as stored follows what it
    inherits: the role's permissions for new items after the save, or a folder above it.
    It is told only where the save asks something of it: it names it, or gives or removes
    actions everywhere.

    Attributes:
        name: The item's name; empty for an item the save does not name.
        named: The change the save lists for the item; None for an item it does not name.
        inside_folder: The folder whose removal takes this rule along; None for any other
            item. Such a rule is told in its folder's line, never on its own.
        hidden: The saver cannot view the item, or it is in the recycle bin: it is
            counted, never named.
        removed_everywhere: `remove_actions_everywhere` reached the item.
        given_everywhere: `give_actions_everywhere` reached the item.
        kept_from_default: The item keeps the actions it had while the permissions for new items it
            inherits change; only whether a rule holds them changes. The three flags
            above are counted in one line per kind, never named.
        actions_before: The item's actions before the save, whatever held them: its
            rule, a folder rule above it or the permissions for new items.
        actions_after: The item's actions after the save, held the same way.
    """

    kind: EntityPermissionKind
    entity_id: int
    name: str
    rule_before: int | None
    rule_after: int | None
    actions_before: int
    actions_after: int
    named: "EntityRuleChange | None" = None
    inside_folder: _ResetFolder | None = None
    hidden: bool = False
    removed_everywhere: bool = False
    given_everywhere: bool = False
    kept_from_default: bool = False

    @property
    def changes_rule(self) -> bool:
        return self.rule_before != self.rule_after

    @property
    def changes_actions(self) -> bool:
        return self.actions_before != self.actions_after

    @property
    def lost_by_removing(self) -> int:
        """The actions the item lost, when `remove_actions_everywhere` reached it; else none."""
        return self.actions_before & ~self.actions_after if self.removed_everywhere else 0

    @property
    def gained_by_giving(self) -> int:
        """The actions the item gained, when `give_actions_everywhere` reached it; else none."""
        return self.actions_after & ~self.actions_before if self.given_everywhere else 0


@dataclass(frozen=True)
class _KindSave:
    """What one save asks of the stored items of one kind.

    Attributes:
        default_actions_before: The permissions for new items of the kind's resource type,
            as stored.
        default_actions_after: The same, as the save leaves them.
        named: The rule changes the save lists for items of the kind, by item id.
        given: The actions `give_actions_everywhere` gives every item of the kind.
        removed: The actions taken from every item of the kind: those of
            `remove_actions_everywhere`, and those the permissions for new items lose when
            `keep_existing_item_actions` is false.
    """

    kind: EntityPermissionKind
    default_actions_before: int
    default_actions_after: int
    named: Mapping[int, "EntityRuleChange"]
    given: int = 0
    removed: int = 0

    @property
    def decides_every_item(self) -> bool:
        """Whether the save decides every stored item of the kind again.

        It does when the permissions for new items change or actions are given or removed
        everywhere. Otherwise it decides only the items it names and those whose
        inherited actions it changes (inside a folder it names); any other item keeps
        its rule, or its lack of one, as stored.
        """
        changes_default = self.default_actions_before != self.default_actions_after
        return changes_default or bool(self.given or self.removed)


class _ItemOutcome(NamedTuple):
    """What the formula decides for one item."""

    actions_before: int
    actions_after: int
    # The rule that holds `actions_after`; None when the item inherits them.
    rule_after: int | None
    given_everywhere: bool = False
    removed_everywhere: bool = False


class _KindRuleChanges:
    """Applies the one formula of a role save to the stored items of one kind.

    After the save every stored item of the kind has

        the named change, else ((old actions + given everywhere) - removed everywhere)

    where the old actions are the item's own rule, else what it inherits: the role's
    permissions for new items as stored, for an item of a flat kind and a top-level file
    or folder; what the folder above it passes on after the save, for a file or folder
    inside one (a folder rule covers what is inside it). So a change of the permissions
    for new items alone changes no existing item, unless `keep_existing_item_actions` is
    false: the actions it removes then count as removed everywhere (`_KindSave.removed`).
    A named reset gives the item what it inherits after the save. So does a folder named
    with `include_inside` to every item inside it that the saver can view, with a rule or
    without, stored or in the recycle bin with its restore place inside the folder (judged
    as if restored): such an item follows the folder whatever else the save asks. An item
    inside that the saver cannot view is decided by the formula as if the folder were
    named alone, so the reset does not remove its rule; like any rule, it is dropped once
    it holds exactly what the item then inherits (below), which changes no permission.
    Removing View removes every action the kind does not allow without it (a folder keeps
    Create).

    A rule is then stored only where the item's actions differ from what it inherits
    after the save, compared within the actions the item can hold: a rule that stops
    differing goes, and an item that would otherwise change gets one. A folder is
    decided before what lies inside it, so a folder rule and a rule inside it that both
    stop differing both go.

    The items are those the escalation ceiling compares (`_rule_point_rows`), items in
    the recycle bin included: a restored item comes back as the save left it, and a
    binned file or folder inherits from where a restore puts it. A shared built-in item
    belongs to no organization and cannot hold a rule: it follows the permissions for new
    items. Use once.

    Args:
        saver: Whoever saves, in the role's organization: an item they cannot view is
            only counted.
        targets: The items the save names, by kind code and id, with their name and
            `_rule_item_fields` loaded.
    """

    def __init__(
        self,
        role: Role,
        saver: EntityPermissionResolver,
        save: _KindSave,
        targets: Mapping[tuple[str, int], Model],
    ):
        self._role = role
        self._saver = saver
        self._save = save
        self._targets = targets
        kind = save.kind
        reset_folders = [
            targets[kind.code, entity_id]
            for entity_id, change in save.named.items()
            if change.include_inside
        ]
        self._resets_folders = bool(reset_folders)
        # An item inside two folders reset with what is inside goes with the first listed.
        self._reset_folder_holding = kind._first_folder_holding(reset_folders)
        self._outcomes: dict[int, _ItemOutcome] = {}

    def evaluate(self) -> list[_ItemChange]:
        """Return the changes of the kind's items, read in one query."""
        return [change for item in self._items if (change := self._change_of(item)) is not None]

    @cached_property
    def _items(self) -> list[Model]:
        """The kind's items the save may change, of the role's organization or shared with it."""
        # ponytail: every item of the kind is read and decided in memory (one query), and
        # the kept rules go in one bulk write. Two ceilings follow. Files: past about 1,000
        # rules of one role (`_CASE_RULE_CEILING`) every file check of the role's members
        # takes the slow correlated path, and one change of the permissions for new items
        # writes a rule on every top-level file and folder. Flat kinds: the kept rules are
        # loaded by the ceiling (`_RulePoints`) on every later save and role assignment.
        # Upgrade: keep rule paths in a table, and write the kept rules with one
        # INSERT ... SELECT.
        kind, role = self._save.kind, self._role
        rules = kind.rule_model.objects.filter(role=role)
        stored_rule = rules.filter(**{kind.link_field: OuterRef("pk")}).values("permissions")
        items = kind._rule_point_rows().filter(kind.org_scope_q(role.org_id))
        if not self._save.decides_every_item:
            # Only an item with a rule can then change without being named: an item
            # without one inherits what it did before. One id list in one subquery, as
            # the ceiling reads its points: an OR of the two would keep Postgres from a
            # semi-join.
            ruled = rules.values(f"{kind.link_field}_id")
            named = kind.model._base_manager.filter(pk__in=list(self._save.named)).values("pk")
            items = items.filter(pk__in=ruled.union(named, all=True))
        viewable = self._saver.accessible(kind).filter(pk=OuterRef("pk"))
        annotations = {_STORED_RULE: Subquery(stored_rule), _SAVER_CAN_VIEW: Exists(viewable)}
        if self._resets_folders:
            # A folder reset reaches only the items inside that the saver can view, an item
            # in the recycle bin as if restored, as the recycle bin shows it.
            restorable = self._saver.accessible(kind, include_binned=True).filter(pk=OuterRef("pk"))
            annotations[_SAVER_CAN_VIEW_RESTORED] = Exists(restorable)
        return list(
            items.annotate(**annotations)
            .only(kind.model._meta.pk.name, "org", "active", *kind._rule_item_fields)
            .order_by("pk")
        )

    @cached_property
    def _parent_of(self) -> Callable[[Model], Model | None]:
        """The lookup of the folder, among the items read, whose outcome an item inherits."""
        kind = self._save.kind
        folders = [item for item in self._items if kind._is_folder(item)]
        # Nearest first: the first folder holding an item is then its parent.
        return kind._first_folder_holding(
            sorted(folders, key=lambda folder: len(folder.path), reverse=True)
        )

    def _change_of(self, item: Model) -> _ItemChange | None:
        stored_rule = getattr(item, _STORED_RULE)
        outcome = self._outcome(item)
        kind = self._save.kind
        named = self._save.named.get(item.pk)
        actions_after = outcome.actions_after & int(kind._rule_actions_on(item))
        if outcome.rule_after == stored_rule and actions_after == outcome.actions_before:
            return None
        name, reset_folder = "", None
        if named is None:
            reset_folder = self._reset_folder_of(item)
        else:
            name = getattr(self._targets[kind.code, item.pk], kind.name_field)
        asked_of_item = (
            named is not None
            or reset_folder is not None
            or outcome.given_everywhere
            or outcome.removed_everywhere
        )
        return _ItemChange(
            kind=kind,
            entity_id=item.pk,
            name=name,
            rule_before=stored_rule,
            rule_after=outcome.rule_after,
            actions_before=outcome.actions_before,
            actions_after=actions_after,
            named=named,
            # Only a rule is taken along; an item without one just follows the folder.
            inside_folder=None if stored_rule is None else reset_folder,
            hidden=not getattr(item, _SAVER_CAN_VIEW),
            removed_everywhere=outcome.removed_everywhere,
            given_everywhere=outcome.given_everywhere,
            kept_from_default=(
                not asked_of_item
                and outcome.rule_after != stored_rule
                and self._inherits_changed_default_actions(item)
            ),
        )

    def _outcome(self, item: Model) -> _ItemOutcome:
        """The item's outcome, its parent folder's decided first."""
        outcome = self._outcomes.get(item.pk)
        if outcome is None:
            outcome = self._outcomes[item.pk] = self._decide(item)
        return outcome

    def _decide(self, item: Model) -> _ItemOutcome:
        kind = self._save.kind
        holdable = int(kind._rule_actions_on(item))
        parent = self._parent_of(item)
        if parent is None:
            inherited_before = self._save.default_actions_before & holdable
            inherited_after = self._save.default_actions_after & holdable
        else:
            parent_outcome = self._outcome(parent)
            inherited_before = parent_outcome.actions_before & holdable
            inherited_after = parent_outcome.actions_after & holdable
        stored_rule = getattr(item, _STORED_RULE)
        actions_before = inherited_before if stored_rule is None else stored_rule & holdable
        named = self._save.named.get(item.pk)
        if item.org_id is None:
            # A shared built-in item cannot hold a rule: it follows the permissions for new items.
            return _ItemOutcome(actions_before, inherited_after, None)
        if named is not None and named.mask is not None:
            actions_after = named.mask
        elif named is not None or self._reset_folder_of(item) is not None:
            actions_after = inherited_after
        elif not self._save.decides_every_item and inherited_after == inherited_before:
            # Nothing the save does reaches the item: its rule stays as stored.
            kept_actions = inherited_after if stored_rule is None else stored_rule
            return _ItemOutcome(actions_before, kept_actions, stored_rule)
        else:
            # Without a rule an item keeps what the permissions for new items gave it, but follows
            # the folder above it.
            if stored_rule is not None:
                old_actions = stored_rule
            else:
                old_actions = inherited_before if parent is None else inherited_after
            with_given = old_actions | (self._save.given & holdable)
            actions_after = self._without_removed(item, with_given)
            differs = _differs_from_inherited(actions_after, inherited_after, holdable=holdable)
            return _ItemOutcome(
                actions_before,
                actions_after,
                actions_after if differs else None,
                given_everywhere=with_given != old_actions,
                removed_everywhere=actions_after != with_given,
            )
        differs = _differs_from_inherited(actions_after, inherited_after, holdable=holdable)
        return _ItemOutcome(actions_before, actions_after, actions_after if differs else None)

    def _reset_folder_of(self, item: Model) -> _ResetFolder | None:
        """The folder named with `include_inside` that the item lies inside, stored or once
        restored from the recycle bin, and so follows.

        None when the save names the item itself, or when the saver cannot view it (an item
        in the recycle bin judged as if restored): the saver changes only what they can view.
        """
        if item.pk in self._save.named:
            return None
        folder = self._reset_folder_holding(item)
        if folder is None or not getattr(item, _SAVER_CAN_VIEW_RESTORED):
            return None
        return _ResetFolder(folder.pk, getattr(folder, self._save.kind.name_field))

    def _inherits_changed_default_actions(self, item: Model) -> bool:
        """Whether the item inherits the permissions for new items, and the save changes them within
        what it can hold."""
        holdable = int(self._save.kind._rule_actions_on(item))
        changed = self._save.default_actions_before ^ self._save.default_actions_after
        return self._parent_of(item) is None and bool(changed & holdable)

    def _without_removed(self, item: Model, actions: int) -> int:
        remaining = actions & ~self._save.removed
        if not self._save.removed:
            return remaining
        # Once View is gone the item keeps only what the kind allows without it.
        kind = self._save.kind
        lacking_view = kind.dependencies.violations(remaining, is_folder_rule=kind._is_folder(item))
        return remaining & ~actions_to_bitmask(lacking_view)
