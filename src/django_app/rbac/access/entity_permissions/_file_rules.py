"""A role's own rules on files and folders, resolved through the folder tree."""

import uuid
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass
from functools import cached_property, reduce
from operator import and_
from typing import TYPE_CHECKING, NamedTuple

from django.contrib.postgres.aggregates import BitAnd
from django.db.models import Case, F, IntegerField, OuterRef, Q, QuerySet, Subquery, Value, When
from django.db.models.expressions import Expression
from django.db.models.functions import Coalesce, Length
from django.db.models.lookups import Exact, GreaterThan, StartsWith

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


# The annotation `_RoleFileRules` reads, on a binned row, the path of the top-level item
# it was binned under (`_batch_root_expression`): the row itself or a folder above it.
_BATCH_ROOT = "storage_bin_batch_root"


def _batch_root_expression() -> Subquery:
    """The path of the top-level item a binned row comes back with; null for a stored row.

    The outermost row of the row's batch that is the row itself or a folder above it:
    what `StorageRecycleBinService.top_level` lists and a restore brings back as one,
    reusing the stored folders above it. Taken per row, not per batch, so a batch
    without a row for its deleted folder (data from before folder rows) gives each row
    its own top-level item, never one beside it.
    """
    # Imported here: the tables models import the rbac app, which imports this module.
    from tables.models import StorageFile

    the_row_or_a_folder_above = Q(path=OuterRef("path")) | (
        Q(path__endswith="/") & Q(StartsWith(OuterRef("path"), F("path")))
    )
    return Subquery(
        StorageFile._base_manager.filter(
            the_row_or_a_folder_above,
            org_id=OuterRef("org_id"),
            soft_delete_batch=OuterRef("soft_delete_batch"),
        )
        .order_by(Length("path"))
        .values("path")[:1]
    )


class _BinnedRow(NamedTuple):
    """Where a binned row sits: its batch, and the path of its top-level item."""

    batch: uuid.UUID
    root_path: str | None


class _OwnRule(NamedTuple):
    """One rule of the role on an item, narrowed to the actions the item can hold."""

    org_id: int
    path: str
    mask: int
    # A folder: the rule also decides for what lies inside, down to the next rule.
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
    never more generously. What was deleted together (a batch) comes back together, so
    at or below its top-level item a binned row takes only its own batch's rules: a new
    stored item at a binned one's path, or another batch, never reaches into it. Above
    that item every folder rule on a path counts, the stored folder's and those of
    binned folders of any batch, merged strictly (only the actions all of them give):
    a folder binned after the row may come back around it. A binned item's rule never
    reaches a stored row.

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
        own_rule = self._rule_on(org_id, path, binned_row=binned_row)
        if own_rule is not None:
            return own_rule.mask
        folder_rule = self._nearest_folder_rule_above(org_id, path, binned_row=binned_row)
        if folder_rule is not None:
            return self._mask_inside(folder_rule, onto_folder=_StoredPath(path).is_folder)
        return default_mask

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
        """The rule on the item at `path` that decides for a stored row, or for a binned row.

        At or below its top-level item a binned row reads only its own batch's rules.
        Strictly above it, every rule on a folder at that path counts, the stored one
        and those of binned folders of any batch, merged strictly: the row gets only
        the actions all of them give. With no top-level item known it reads its batch's
        rules only.
        """
        if binned_row is None:
            return self._rules.get((org_id, path, None))
        root_path = binned_row.root_path
        if root_path is not None and len(path) < len(root_path):
            return self._merged(self._rules_by_path.get((org_id, path), []))
        return self._rules.get((org_id, path, binned_row.batch))

    @cached_property
    def _rules_by_path(self) -> dict[tuple[int, str], list[_OwnRule]]:
        """Every rule by organization and path, the stored item's and the binned ones'."""
        by_path: dict[tuple[int, str], list[_OwnRule]] = defaultdict(list)
        for rule in self._rules.values():
            by_path[rule.org_id, rule.path].append(rule)
        return by_path

    @staticmethod
    def _merged(rules: list[_OwnRule]) -> _OwnRule | None:
        """One rule giving only the actions every one of `rules`, all on one path, gives."""
        if not rules:
            return None
        first = rules[0]
        mask = reduce(and_, (rule.mask for rule in rules))
        return first._replace(mask=mask, batch=None)

    def _nearest_folder_rule_above(
        self, org_id: int, path: str, *, binned_row: _BinnedRow | None
    ) -> _OwnRule | None:
        for folder_path in _StoredPath(path).folders_above():
            folder_rule = self._rule_on(org_id, folder_path, binned_row=binned_row)
            if folder_rule is not None and folder_rule.reaches_inside:
                return folder_rule
        return None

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
            rule.mask != self._mask_inside_from(folder_mask, onto_folder=rule.reaches_inside)
            for rule in self._rules_inside(org_id, folder)
            if rule.path in counted_paths
        )

    def _rules_inside(self, org_id: int, folder: _StoredPath) -> Iterator[_OwnRule]:
        return (
            rule
            for rule in self._stored_item_rules()
            if rule.org_id == org_id
            and rule.path.startswith(folder.text)
            and rule.path != folder.text
        )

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
            is_folder = item_type == _FOLDER
            holdable = self._folder_actions if is_folder else self._file_actions
            rule = _OwnRule(
                org_id=org_id,
                path=path,
                mask=permissions & holdable,
                # Only a path ending with "/" starts the paths of what the folder holds.
                reaches_inside=is_folder and path.endswith("/"),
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
        return self._mask_inside_from(folder_rule.mask, onto_folder=onto_folder)

    def _mask_inside_from(self, folder_mask: int, *, onto_folder: bool) -> int:
        holdable = self._folder_actions if onto_folder else self._file_actions
        return folder_mask & holdable

    def _mask_of_the_listed_rules(self, default_mask: int) -> Expression:
        # The first branch that matches decides, so the longest path, which is the
        # nearest rule, comes first. The branches of one path reach rows apart.
        nearest_first = sorted(
            self._rules_by_path.values(), key=lambda rules: len(rules[0].path), reverse=True
        )
        branches = [branch for rules in nearest_first for branch in self._branches_at(rules)]
        return Case(*branches, default=Value(default_mask), output_field=IntegerField())

    def _branches_at(self, rules: list[_OwnRule]) -> list[When]:
        """The branches of the rules on one path, each over the rows it alone decides for.

        A rule decides for the rows of its own item's place: a stored item's for stored
        rows, a binned item's for its batch. A binned row whose top-level item lies
        strictly below the path takes all of them merged (`_rule_on`).
        """
        branches = [
            branch for rule in rules for branch in self._branches_of(rule, self._reached_by(rule))
        ]
        merged = self._merged(rules)
        if self._include_binned and merged.reaches_inside:
            below_the_path = Q(active=False) & Q(GreaterThan(Length(_BATCH_ROOT), len(merged.path)))
            branches += self._branches_of(merged, below_the_path)
        return branches

    def _reached_by(self, rule: _OwnRule) -> Q:
        """The rows of its own item's place `rule` decides for; the branch adds the path."""
        if rule.binned:
            return Q(active=False, soft_delete_batch=rule.batch)
        return Q(active=True) if self._include_binned else Q()

    def _branches_of(self, rule: _OwnRule, reached: Q) -> list[When]:
        if not rule.reaches_inside:
            return [When(reached, org_id=rule.org_id, path=rule.path, then=Value(rule.mask))]
        # The folder's own row starts with its path too.
        folder_and_inside = reached & Q(org_id=rule.org_id, path__startswith=rule.path)
        onto_files = self._mask_inside(rule, onto_folder=False)
        folders_first = (
            [When(folder_and_inside & Q(item_type=_FOLDER), then=Value(rule.mask))]
            if onto_files != rule.mask
            else []
        )
        return [*folders_first, When(folder_and_inside, then=Value(onto_files))]

    def _mask_of_the_nearest_rule(self, default_mask: int) -> Expression:
        # The rules on the nearest path that reach the row decide, merged strictly: on a
        # path at most one reaches a stored row, or a binned row at or below its
        # top-level item; above that item several may (`_rule_on`).
        item = self._kind.link_field
        nearest_depth = (
            self._rules_reaching(lambda name: OuterRef(OuterRef(name)))
            .order_by(Length(f"{item}__path").desc())
            .values("depth")[:1]
        )
        merged = (
            self._rules_reaching(OuterRef)
            .filter(depth=Subquery(nearest_depth))
            .order_by()
            .values(f"{item}__org_id")
            .annotate(merged=BitAnd("given"))
            .values("merged")
        )
        return Coalesce(Subquery(merged), Value(default_mask), output_field=IntegerField())

    def _rules_reaching(self, row: Callable[[str], OuterRef]) -> QuerySet:
        """The rules that may decide for the row `row` names a field of, each with what it
        gives there (`given`) and the length of its path (`depth`)."""
        item = self._kind.link_field
        rule_is_on_a_folder = Q(**{f"{item}__item_type": _FOLDER})
        row_is_a_folder = Q(Exact(row("item_type"), Value(_FOLDER)))
        own_rule = Q(**{f"{item}__path": row("path")})
        rule_of_a_folder_above = (
            rule_is_on_a_folder
            & Q(**{f"{item}__path__endswith": "/"})
            & Q(StartsWith(row("path"), F(f"{item}__path")))
        )
        return (
            self._rules_read()
            .filter(
                (own_rule | rule_of_a_folder_above) & self._reaching_the_row(row),
                **{f"{item}__org_id": row("org_id")},
            )
            .annotate(
                given=Case(
                    When(
                        rule_is_on_a_folder & row_is_a_folder,
                        then=F("permissions").bitand(self._folder_actions),
                    ),
                    default=F("permissions").bitand(self._file_actions),
                    output_field=IntegerField(),
                ),
                depth=Length(f"{item}__path"),
            )
        )

    def _reaching_the_row(self, row: Callable[[str], OuterRef]) -> Q:
        """`_branches_at`, for rules read in a subquery of the row they may decide for."""
        if not self._include_binned:
            return Q()
        item = self._kind.link_field
        row_is_binned = Q(Exact(row("active"), Value(False)))
        stored_rule_on_a_stored_row = Q(**{f"{item}__active": True}) & ~row_is_binned
        rule_of_the_row_batch = row_is_binned & Q(
            **{f"{item}__active": False, f"{item}__soft_delete_batch": row("soft_delete_batch")}
        )
        # Strictly above the row's top-level item: any rule, stored or binned, of any batch.
        rule_above_the_top_level_item = row_is_binned & Q(
            GreaterThan(Length(row(_BATCH_ROOT)), Length(f"{item}__path"))
        )
        return stored_rule_on_a_stored_row | rule_of_the_row_batch | rule_above_the_top_level_item
