"""A role's own rules on files and folders, resolved through the folder tree."""

import uuid
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, NamedTuple

from django.contrib.postgres.aggregates import BitAnd
from django.db.models import (
    Case,
    F,
    IntegerField,
    Model,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Value,
    When,
)
from django.db.models.expressions import Expression
from django.db.models.functions import Coalesce, Length
from django.db.models.lookups import Exact, GreaterThan, StartsWith

from rbac.access.entity_permissions._inheritance import _differs_from_inherited
from rbac.models import Role
from rbac.models.enums import Permission

if TYPE_CHECKING:
    from rbac.access.entity_permissions.kinds import StorageEntityPermissionKind

_FOLDER = "folder"

# NOTE: the mask is one CASE branch per rule of the role, so the statement grows
# with the rules: 1,000 rules is the ceiling. Measured on an organization of 35,000
# stored items, listing a folder of 100 rows took 0.6 ms with 210 rules, 16 ms with
# 1,000 and 39 ms with 2,000; checking a folder of 10,000 rows took 0.3 s with 1,000
# rules and 3 s with 2,000. Past the ceiling each row finds its nearest rule in a
# correlated subquery, which goes through the role's rules for every row: 1.8 s for the
# same 100 rows with only 210 rules, so it keeps answers right and is not fast. When
# roles reach this many file rules, keep the paths of a role's rules in a table of
# their own and join it, instead of raising the ceiling further.
_CASE_RULE_CEILING = 1000


@dataclass(frozen=True)
class _StoredPath:
    """A path as `StorageFile.path` holds it: from the organization's root, a folder ends with "/".

    The one place that says what lies inside what. A folder holds an item when the
    folder's path, final "/" included, starts the item's path: whole names are
    compared, so `fin/` never holds `finance/a.csv`.

    Raises:
        ValueError: The path starts with "/", which no stored path does.
    """

    text: str

    def __post_init__(self) -> None:
        # Read as a stored path, `/finance/a.csv` would lie in no folder and be answered
        # by the default, past any rule on `finance/`.
        if self.text.startswith("/"):
            raise ValueError(f"Not a path as storage holds it, it starts with '/': {self.text!r}")

    @classmethod
    def of_folder(cls, path: str) -> "_StoredPath":
        """Return the folder at `path`, written with or without its final "/"; "" is the root."""
        name = path.rstrip("/")
        return cls(f"{name}/" if name else "")

    @property
    def is_folder(self) -> bool:
        return not self.text or self.text.endswith("/")

    @property
    def is_top_level(self) -> bool:
        """Whether the item lies directly in the root, inside no folder."""
        return next(self.folders_above(), None) is None

    def folders_above(self) -> Iterator[str]:
        """Yield the paths of the folders this path lies in, nearest first."""
        names = self.text.rstrip("/").split("/")[:-1]
        while names:
            yield "/".join(names) + "/"
            names.pop()

    def folder_inside_towards(self, deeper_path: str) -> str | None:
        """Return the folder directly inside this one that `deeper_path` lies in, if any."""
        if not deeper_path.startswith(self.text):
            return None
        name, separator, rest = deeper_path[len(self.text) :].partition("/")
        return f"{self.text}{name}/" if separator and rest else None

    def holds_q(self) -> Q:
        """Return the filter for the stored items inside this folder, the folder itself left out."""
        return Q(path__startswith=self.text) & ~Q(path=self.text)

    def holds(self, path: str) -> bool:
        """Return whether the stored item at `path` lies inside this folder, as `holds_q` decides."""
        return path.startswith(self.text) and path != self.text


def _passes_rule_inside(item_type: str, path: str) -> bool:
    """Return whether a rule on the item also decides for what lies inside it.

    The one definition, for the access check and for a role save alike: a folder whose
    stored path ends with "/", the only form that starts the paths of what it holds. A
    folder row stored without it passes nothing inside. `_passes_rule_inside_q` says the
    same in a query.
    """
    return item_type == _FOLDER and _StoredPath(path).is_folder


def _passes_rule_inside_q(prefix: str = "") -> Q:
    """Return `_passes_rule_inside` as a filter on the item at `prefix`: empty, or a
    relation ending in "__"."""
    return Q(**{f"{prefix}item_type": _FOLDER, f"{prefix}path__endswith": "/"})


# The annotation `_RoleFileRules` reads, on a binned row, the path of the top-level item
# it was binned under (`_batch_root_expression`): the row itself or a folder above it.
_BATCH_ROOT = "storage_bin_batch_root"


def _batch_root_expression(
    storage_model: type[Model], row: Callable[[str], OuterRef] = OuterRef
) -> Subquery:
    """The path of the top-level item a binned row comes back with; null for a stored row.

    The outermost row of the row's batch that is the row itself or a folder above it,
    taken per row: a restore brings the row back with that item, reusing the stored
    folders above it. In a batch that has a row for every folder it deleted, this is
    the entry `StorageRecycleBinService.top_level` lists. A legacy batch may lack a row
    for a deleted folder between the two; then the item found is the outermost folder
    row the batch has above the row, so no folder of another place is taken for it.

    Args:
        storage_model: The model of the stored items, as the storage kind resolves it.
    """
    the_row_or_a_folder_above = Q(path=row("path")) | (
        Q(path__endswith="/") & Q(StartsWith(row("path"), F("path")))
    )
    return Subquery(
        storage_model._base_manager.filter(
            the_row_or_a_folder_above,
            org_id=row("org_id"),
            soft_delete_batch=row("soft_delete_batch"),
        )
        .order_by(Length("path"))
        .values("path")[:1]
    )


def _top_level_item_strictly_below(path: str) -> Q:
    """The filter for binned rows carrying `_BATCH_ROOT` whose top-level item lies strictly
    below the folder at `path`: a restore brings them back inside it, not with it."""
    return Q(GreaterThan(Length(_BATCH_ROOT), len(path)))


def _root_of_the_outer_row(storage_model: type[Model]) -> Subquery:
    """`_batch_root_expression` of the row a rule subquery decides for, read from its own
    columns: a reference to the row's `_BATCH_ROOT` annotation is mislabelled by Django
    once that row's query is itself nested (`pk__in`, `Exists`)."""
    return _batch_root_expression(storage_model, lambda name: OuterRef(OuterRef(name)))


# A mask that takes nothing away when combined with AND.
_ALL_ACTIONS = -1


class _BinnedRow(NamedTuple):
    """Where a binned row sits: its batch, and the path of its top-level item."""

    batch: uuid.UUID
    root_path: str | None

    def takes_stored_rules_at(self, path: str) -> bool:
        """Return whether, once restored, the row takes the stored items' rule at `path`.

        It does at a folder above its top-level item: a restore brings the row back
        under the folders stored then. At or below its top-level item, only its own
        batch's rules decide.
        """
        return self.root_path is not None and len(path) < len(self.root_path)


class _OwnRule(NamedTuple):
    """One rule of the role on an item, narrowed to the actions the item can hold."""

    org_id: int
    path: str
    mask: int
    # The actions a rule on this item may hold: a folder's may hold Create.
    holdable: int
    # The rule also decides for what lies inside, down to the next rule (`_passes_rule_inside`).
    reaches_inside: bool
    # The batch of an item in the recycle bin; None for a stored item.
    batch: uuid.UUID | None = None

    @property
    def binned(self) -> bool:
        return self.batch is not None


class _RoleFileRules:
    """The own rules of one role on files and folders, and what they give along the folder tree.

    An item holds its own rule, else the rule of the nearest folder above it that has
    one, else the default. A rule only reaches items of the organization its own item
    belongs to.

    A rule of an item in the recycle bin gives nothing, unless the rules are read with
    `include_binned`: then an item in the bin is answered as if it were restored, and
    never more generously. What was deleted together (a batch) comes back together,
    under the folders stored then, so a binned row first takes what a restore gives it:
    its own batch's rules at or below its top-level item, the stored folders' rules
    above it, the nearest deciding. A new stored item at a binned one's path, or
    another batch, never reaches into it this way. That is then narrowed by every rule
    on a binned folder of another batch strictly above the row's top-level item: such a
    folder may have held the row before, and only takes actions away, never adds them.
    A binned item's rule never reaches a stored row.

    A file rule gives the kind's entity actions. A folder rule may hold Create next to
    them ("something may be put into this folder") and passes it to the folders inside,
    never to a file: whether a file may be created is asked of its folder. The default
    is passed on unchanged.

    The rules are read once, on first use, and kept for the life of this object.

    Args:
        kind: The kind of files and folders.
        role: The role whose rules apply. None for a principal that cannot have rules:
            nothing is read and everything gets the default.
        rule_rows: The rules to apply in place of the role's stored ones, each as the
            organization id, path, item type, live flag (`active`) and batch of an item
            and the rule's mask. Nothing is read then.
        include_binned: Read the rules of items in the recycle bin too. The rows given
            to `mask_expression` then carry `_BATCH_ROOT`.
    """

    def __init__(
        self,
        kind: "StorageEntityPermissionKind",
        role: Role | None,
        *,
        rule_rows: Iterable[tuple[int, str, str, bool, uuid.UUID | None, int]] | None = None,
        include_binned: bool = False,
    ):
        self._kind = kind
        self._role = role
        self._given_rule_rows = rule_rows
        self._include_binned = include_binned
        self._file_actions = int(kind._rule_actions(on_folder=False))
        self._folder_actions = int(kind._rule_actions(on_folder=True))

    def mask_for_path(
        self,
        org_id: int,
        path: str,
        *,
        default_mask: int,
        binned_row: _BinnedRow | None = None,
    ) -> int:
        """Return the role's actions at `path` of the organization, stored there or not.

        Args:
            path: The path as storage holds it; a folder ends with "/".
            default_mask: The actions of an item no rule decides.
            binned_row: Answer for the binned row at `path`, as if restored.
        """
        mask = self._restored_mask(org_id, path, default_mask=default_mask, binned_row=binned_row)
        if binned_row is None:
            return mask
        return mask & self._narrowing(org_id, path, binned_row)

    def _restored_mask(
        self, org_id: int, path: str, *, default_mask: int, binned_row: _BinnedRow | None
    ) -> int:
        """The actions at `path` along the tree a stored row, or a restored binned row, is in."""
        own_rule = self._rule_on(org_id, path, binned_row=binned_row)
        if own_rule is not None:
            return own_rule.mask
        folder_rule = self._nearest_folder_rule_above(org_id, path, binned_row=binned_row)
        if folder_rule is not None:
            return self._mask_inside(folder_rule, onto_folder=_StoredPath(path).is_folder)
        return default_mask

    def _narrowing(self, org_id: int, path: str, binned_row: _BinnedRow) -> int:
        """What the binned folders of other batches strictly above the row's top-level item
        leave: every one of their rules counts, the nearest no more than the others."""
        root_path = binned_row.root_path
        if root_path is None:
            return _ALL_ACTIONS
        onto_folder = _StoredPath(path).is_folder
        narrowing = _ALL_ACTIONS
        for folder_path in _StoredPath(path).folders_above():
            if not binned_row.takes_stored_rules_at(folder_path):
                continue
            for rule in self._binned_folder_rules.get((org_id, folder_path), ()):
                # A folder of the row's own batch lies at or below its top-level item.
                narrowing &= self._mask_inside(rule, onto_folder=onto_folder)
        return narrowing

    def rule_at(self, org_id: int, path: str) -> _OwnRule | None:
        """Return the role's own rule on the item stored at `path`, if it has one."""
        return self._rule_on(org_id, path, binned_row=None)

    def nearest_folder_rule_above(self, org_id: int, path: str) -> _OwnRule | None:
        """Return the rule of the nearest folder above `path` that has one, if any.

        Raises:
            ValueError: `path` starts with "/".
        """
        return self._nearest_folder_rule_above(org_id, path, binned_row=None)

    def _rule_on(self, org_id: int, path: str, *, binned_row: _BinnedRow | None) -> _OwnRule | None:
        """The rule on the item at `path` that decides for a stored row, or for a binned row
        as a restore would place it.

        At or below its top-level item a binned row reads only its own batch's rules;
        above it, the stored items' rules. A binned row of no batch (binned before
        batches existed) reads no rule at its own place.
        """
        if binned_row is None or binned_row.takes_stored_rules_at(path):
            return self._rules.get((org_id, path, None))
        if binned_row.batch is None:
            return None
        return self._rules.get((org_id, path, binned_row.batch))

    @cached_property
    def _binned_folder_rules(self) -> dict[tuple[int, str], list[_OwnRule]]:
        """The rules on binned folders, by organization and path; several batches may share one."""
        by_path: dict[tuple[int, str], list[_OwnRule]] = defaultdict(list)
        for rule in self._rules.values():
            if rule.binned and rule.reaches_inside:
                by_path[rule.org_id, rule.path].append(rule)
        return by_path

    def _nearest_folder_rule_above(
        self, org_id: int, path: str, *, binned_row: _BinnedRow | None
    ) -> _OwnRule | None:
        for folder_path in _StoredPath(path).folders_above():
            folder_rule = self._rule_on(org_id, folder_path, binned_row=binned_row)
            if folder_rule is not None and folder_rule.reaches_inside:
                return folder_rule
        return None

    def inherited_mask(self, org_id: int, path: str, *, default_mask: int) -> int:
        """Return what the stored item at `path` gets without a rule of its own.

        What the nearest folder rule above it passes on, else `default_mask`.
        """
        folder_rule = self.nearest_folder_rule_above(org_id, path)
        if folder_rule is None:
            return default_mask
        return self._mask_inside(folder_rule, onto_folder=_StoredPath(path).is_folder)

    def rules_of(self, org_id: int) -> list[_OwnRule]:
        """Return the role's rules on the stored items of the organization."""
        return list(self._rules_inside(org_id, _StoredPath("")))

    def rule_paths_inside(self, org_id: int, folder_path: str) -> list[str]:
        """Return the paths of the items below the folder that hold a rule of the role."""
        folder = _StoredPath.of_folder(folder_path)
        return [rule.path for rule in self._rules_inside(org_id, folder)]

    def differs_inside(
        self, org_id: int, folder_path: str, *, default_mask: int, counted_paths: Collection[str]
    ) -> bool:
        """Return whether a rule below the folder gives an item other actions than the folder has.

        Only the rules on the items at `counted_paths` count: whoever asks may know of
        those alone. What the folder passes on is compared within what each item can hold.
        """
        folder = _StoredPath.of_folder(folder_path)
        folder_mask = self.mask_for_path(org_id, folder.text, default_mask=default_mask)
        return any(
            _differs_from_inherited(rule.mask, folder_mask, holdable=rule.holdable)
            for rule in self._rules_inside(org_id, folder)
            if rule.path in counted_paths
        )

    def _rules_inside(self, org_id: int, folder: _StoredPath) -> list[_OwnRule]:
        return self._stored_rules_by_folder_above.get((org_id, folder.text), [])

    @cached_property
    def _stored_rules_by_folder_above(self) -> dict[tuple[int, str], list[_OwnRule]]:
        """The rules of stored items, by organization and by each folder path above the
        item, the root "" included: a folder row asks for its own list, never walks every rule."""
        by_folder: dict[tuple[int, str], list[_OwnRule]] = defaultdict(list)
        for rule in self._stored_item_rules():
            for folder_path in ("", *_StoredPath(rule.path).folders_above()):
                by_folder[rule.org_id, folder_path].append(rule)
        return by_folder

    def _stored_item_rules(self) -> Iterator[_OwnRule]:
        """The rules of items outside the recycle bin: what the folder tree as stored holds."""
        return (rule for rule in self._rules.values() if not rule.binned)

    def pass_through_folder_paths(
        self, org_id: int, parent_path: str, *, default_mask: int
    ) -> set[str]:
        """Return the folders directly in `parent_path` the role cannot view but must pass.

        They lie on the way to an item the role can view.
        """
        # Inside a folder the role cannot view, an item is viewable only through a rule
        # placed below that folder: whatever has no rule there inherits what hides the
        # folder. So the role's rules that give View name every such folder, and the
        # item of each rule is stored, so there is something to reach.
        parent = _StoredPath.of_folder(parent_path)
        on_the_way_to_a_viewable_item = {
            parent.folder_inside_towards(rule.path)
            for rule in self._stored_item_rules()
            if rule.org_id == org_id and rule.mask & Permission.READ
        } - {None}
        return {
            folder_path
            for folder_path in on_the_way_to_a_viewable_item
            if not self.mask_for_path(org_id, folder_path, default_mask=default_mask)
            & Permission.READ
        }

    def mask_expression(self, *, default_mask: int) -> Expression:
        """Return the expression giving a `StorageFile` row the role's actions on it.

        Args:
            default_mask: The actions of a row no rule decides.
        """
        if len(self._rules) > _CASE_RULE_CEILING:
            return self._mask_of_the_nearest_rule(default_mask)
        return self._mask_of_the_listed_rules(default_mask)

    @cached_property
    def _rules(self) -> dict[tuple[int, str, uuid.UUID | None], _OwnRule]:
        """The rules by organization, path and batch (None for a stored item).

        A path holds one stored item at most, and one item per batch. An item binned
        before batches existed can never be restored, so its rule is left out.
        """
        rules: dict[tuple[int, str, uuid.UUID | None], _OwnRule] = {}
        for org_id, path, item_type, active, batch, permissions in self._rule_rows():
            if not active and batch is None:
                continue
            holdable = self._folder_actions if item_type == _FOLDER else self._file_actions
            rule = _OwnRule(
                org_id=org_id,
                path=path,
                mask=permissions & holdable,
                holdable=holdable,
                reaches_inside=_passes_rule_inside(item_type, path),
                batch=None if active else batch,
            )
            rules[org_id, path, rule.batch] = rule
        return rules

    def _rule_rows(self) -> Iterable[tuple[int, str, str, bool, uuid.UUID | None, int]]:
        if self._given_rule_rows is not None:
            return self._given_rule_rows
        if self._role is None:
            return ()
        item = self._kind.link_field
        return self._rules_read().values_list(
            f"{item}__org_id",
            f"{item}__path",
            f"{item}__item_type",
            f"{item}__active",
            f"{item}__soft_delete_batch",
            "permissions",
        )

    def _rules_read(self) -> QuerySet:
        # A rule stays with its item in the recycle bin, to apply again after a restore.
        # Until then it gives nothing to a stored item, least of all to a new item at
        # the same path: the expressions below hold a binned item's rule to its batch.
        item = self._kind.link_field
        rules = self._kind.rule_model.objects.filter(role=self._role)
        if self._include_binned:
            return rules.exclude(
                **{f"{item}__active": False, f"{item}__soft_delete_batch__isnull": True}
            )
        return rules.filter(**{f"{item}__active": True})

    def _mask_inside(self, folder_rule: _OwnRule, *, onto_folder: bool) -> int:
        holdable = self._folder_actions if onto_folder else self._file_actions
        return folder_rule.mask & holdable

    def _mask_of_the_listed_rules(self, default_mask: int) -> Expression:
        # The first branch that matches decides, so the longest path, which is the
        # nearest rule, comes first. Rules on one path reach rows apart (`_reached_by`).
        nearest_first = sorted(self._rules.values(), key=lambda rule: len(rule.path), reverse=True)
        branches = [
            branch
            for rule in nearest_first
            for branch in self._branches_of(rule, self._reached_by(rule))
        ]
        restored = Case(*branches, default=Value(default_mask), output_field=IntegerField())
        return self._narrowed(restored)

    def _reached_by(self, rule: _OwnRule) -> Q:
        """The rows `rule` decides for where a restore puts them; the branch adds the path."""
        if rule.binned:
            return Q(active=False, soft_delete_batch=rule.batch)
        if not self._include_binned:
            return Q()
        # A stored folder holds what a restore brings back below it.
        return Q(active=True) | (Q(active=False) & _top_level_item_strictly_below(rule.path))

    def _branches_of(self, rule: _OwnRule, reached: Q) -> list[When]:
        # The organization and path come first: Postgres evaluates the conditions of a
        # branch in order and stops at the first false one, and `reached` may read the
        # row's batch root through a subquery, which then runs only for the rows the
        # rule's path reaches.
        if not rule.reaches_inside:
            on_the_item = Q(org_id=rule.org_id, path=rule.path) & reached
            return [When(on_the_item, then=Value(rule.mask))]
        # The folder's own row starts with its path too.
        folder_and_inside = Q(org_id=rule.org_id, path__startswith=rule.path) & reached
        onto_files = self._mask_inside(rule, onto_folder=False)
        folders_first = (
            [When(folder_and_inside & Q(item_type=_FOLDER), then=Value(rule.mask))]
            if onto_files != rule.mask
            else []
        )
        return [*folders_first, When(folder_and_inside, then=Value(onto_files))]

    def _mask_of_the_nearest_rule(self, default_mask: int) -> Expression:
        item = self._kind.link_field
        nearest_rule = (
            self._rules_on_the_row_or_above()
            .filter(self._reaching_where_restored())
            .order_by(Length(f"{item}__path").desc())
            .values("given")[:1]
        )
        restored = Coalesce(
            Subquery(nearest_rule), Value(default_mask), output_field=IntegerField()
        )
        return self._narrowed(restored)

    def _narrowed(self, restored: Expression) -> Expression:
        """`restored` ANDed with every rule on a binned folder of another batch strictly
        above a binned row's top-level item, read in one subquery per row.

        Each such folder only takes actions away, so all of them count, not the nearest.
        Nothing is added for a role without a rule on a binned folder.
        """
        if not self._include_binned or not self._binned_folder_rules:
            return restored
        item = self._kind.link_field
        row_is_binned = Q(Exact(OuterRef("active"), Value(False)))
        # Only the rules on binned folders can narrow, so the subquery reads those alone,
        # not every rule of the role, for each binned row.
        binned_folder_paths = sorted({path for _, path in self._binned_folder_rules})
        # A folder of the row's own batch lies at or below its top-level item, so the
        # length test below leaves it out.
        narrowing = (
            self._rules_on_the_row_or_above()
            .filter(
                row_is_binned
                & Q(**{f"{item}__path__in": binned_folder_paths})
                & Q(**{f"{item}__active": False, f"{item}__item_type": _FOLDER})
                & Q(
                    GreaterThan(
                        Length(_root_of_the_outer_row(self._kind.model)), Length(f"{item}__path")
                    )
                )
            )
            .order_by()
            .values(f"{item}__org_id")
            .annotate(narrowed=BitAnd("given"))
            .values("narrowed")
        )
        left = Coalesce(Subquery(narrowing), Value(_ALL_ACTIONS), output_field=IntegerField())
        return restored.bitand(left)

    def _rules_on_the_row_or_above(self) -> QuerySet:
        """The rules on the outer row's item or on a folder above it, each with what it
        gives the row (`given`)."""
        item = self._kind.link_field
        rule_is_on_a_folder = Q(**{f"{item}__item_type": _FOLDER})
        row_is_a_folder = Q(Exact(OuterRef("item_type"), Value(_FOLDER)))
        own_rule = Q(**{f"{item}__path": OuterRef("path")})
        rule_of_a_folder_above = _passes_rule_inside_q(f"{item}__") & Q(
            StartsWith(OuterRef("path"), F(f"{item}__path"))
        )
        return (
            self._rules_read()
            .filter(own_rule | rule_of_a_folder_above, **{f"{item}__org_id": OuterRef("org_id")})
            .annotate(
                given=Case(
                    When(
                        rule_is_on_a_folder & row_is_a_folder,
                        then=F("permissions").bitand(self._folder_actions),
                    ),
                    default=F("permissions").bitand(self._file_actions),
                    output_field=IntegerField(),
                )
            )
        )

    def _reaching_where_restored(self) -> Q:
        """`_reached_by`, for rules read in a subquery of the row they may decide for."""
        if not self._include_binned:
            return Q()
        item = self._kind.link_field
        row_is_binned = Q(Exact(OuterRef("active"), Value(False)))
        stored_rule = Q(**{f"{item}__active": True}) & (
            ~row_is_binned
            | (
                row_is_binned
                & Q(
                    GreaterThan(
                        Length(_root_of_the_outer_row(self._kind.model)), Length(f"{item}__path")
                    )
                )
            )
        )
        rule_of_the_row_batch = row_is_binned & Q(
            **{
                f"{item}__active": False,
                f"{item}__soft_delete_batch": OuterRef("soft_delete_batch"),
            }
        )
        return stored_rule | rule_of_the_row_batch
