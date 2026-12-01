"""A role's own rules on files and folders, resolved through the folder tree."""

from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, NamedTuple

from django.db.models import Case, F, IntegerField, OuterRef, Q, QuerySet, Subquery, Value, When
from django.db.models.expressions import Expression
from django.db.models.functions import Coalesce, Length
from django.db.models.lookups import Exact, StartsWith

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


class _OwnRule(NamedTuple):
    """One rule of the role on a stored item, narrowed to the actions the item can hold."""

    org_id: int
    path: str
    mask: int
    # A folder: the rule also decides for what lies inside, down to the next rule.
    reaches_inside: bool


class _RoleFileRules:
    """The own rules of one role on files and folders, and what they give along the folder tree.

    An item holds its own rule, else the rule of the nearest folder above it that has
    one, else the default. A rule of an item in the recycle bin gives nothing, and a
    rule only reaches items of the organization its own item belongs to.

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
            organization id, path and item type of a stored item and the rule's mask.
            Nothing is read then.
    """

    def __init__(
        self,
        kind: "StorageEntityPermissionKind",
        role: Role | None,
        *,
        rule_rows: Iterable[tuple[int, str, str, int]] | None = None,
    ):
        self._kind = kind
        self._role = role
        self._given_rule_rows = rule_rows
        self._file_actions = int(kind._rule_actions(on_folder=False))
        self._folder_actions = int(kind._rule_actions(on_folder=True))

    def mask_for_path(self, org_id: int, path: str, *, default_mask: int) -> int:
        """Return the role's actions at `path` of the organization, stored there or not.

        Args:
            path: The path as storage holds it; a folder ends with "/".
            default_mask: The actions of an item no rule decides.
        """
        own_rule = self.rule_at(org_id, path)
        if own_rule is not None:
            return own_rule.mask
        folder_rule = self.nearest_folder_rule_above(org_id, path)
        if folder_rule is not None:
            return self._mask_inside(folder_rule, onto_folder=_StoredPath(path).is_folder)
        return default_mask

    def rule_at(self, org_id: int, path: str) -> _OwnRule | None:
        """Return the role's own rule on the item stored at `path`, if it has one."""
        return self._rules.get((org_id, path))

    def nearest_folder_rule_above(self, org_id: int, path: str) -> _OwnRule | None:
        """Return the rule of the nearest folder above `path` that has one, if any.

        Raises:
            ValueError: `path` starts with "/".
        """
        for folder_path in _StoredPath(path).folders_above():
            folder_rule = self._rules.get((org_id, folder_path))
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
            for rule in self._rules.values()
            if rule.org_id == org_id
            and rule.path.startswith(folder.text)
            and rule.path != folder.text
        )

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
            for rule in self._rules.values()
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
    def _rules(self) -> dict[tuple[int, str], _OwnRule]:
        """The rules by organization and path; a path holds one live item at most."""
        rules = {}
        for org_id, path, item_type, permissions in self._rule_rows():
            is_folder = item_type == _FOLDER
            holdable = self._folder_actions if is_folder else self._file_actions
            rules[org_id, path] = _OwnRule(
                org_id=org_id,
                path=path,
                mask=permissions & holdable,
                # Only a path ending with "/" starts the paths of what the folder holds.
                reaches_inside=is_folder and path.endswith("/"),
            )
        return rules

    def _rule_rows(self) -> Iterable[tuple[int, str, str, int]]:
        if self._given_rule_rows is not None:
            return self._given_rule_rows
        if self._role is None:
            return ()
        item = self._kind.link_field
        return self._rules_of_stored_items().values_list(
            f"{item}__org_id", f"{item}__path", f"{item}__item_type", "permissions"
        )

    def _rules_of_stored_items(self) -> QuerySet:
        # A rule stays with its item in the recycle bin, to apply again after a restore.
        # Until then it must give nothing, least of all to a new item at the same path.
        return self._kind.rule_model.objects.filter(
            role=self._role, **{f"{self._kind.link_field}__active": True}
        )

    def _mask_inside(self, folder_rule: _OwnRule, *, onto_folder: bool) -> int:
        return self._mask_inside_from(folder_rule.mask, onto_folder=onto_folder)

    def _mask_inside_from(self, folder_mask: int, *, onto_folder: bool) -> int:
        holdable = self._folder_actions if onto_folder else self._file_actions
        return folder_mask & holdable

    def _mask_of_the_listed_rules(self, default_mask: int) -> Expression:
        # The first branch that matches decides, so the longest path, which is the
        # nearest rule, comes first.
        nearest_first = sorted(self._rules.values(), key=lambda rule: len(rule.path), reverse=True)
        branches = [branch for rule in nearest_first for branch in self._branches_of(rule)]
        return Case(*branches, default=Value(default_mask), output_field=IntegerField())

    def _branches_of(self, rule: _OwnRule) -> list[When]:
        if not rule.reaches_inside:
            return [When(org_id=rule.org_id, path=rule.path, then=Value(rule.mask))]
        # The folder's own row starts with its path too.
        folder_and_inside = Q(org_id=rule.org_id, path__startswith=rule.path)
        onto_files = self._mask_inside(rule, onto_folder=False)
        folders_first = (
            [When(folder_and_inside & Q(item_type=_FOLDER), then=Value(rule.mask))]
            if onto_files != rule.mask
            else []
        )
        return [*folders_first, When(folder_and_inside, then=Value(onto_files))]

    def _mask_of_the_nearest_rule(self, default_mask: int) -> Expression:
        item = self._kind.link_field
        rule_is_on_a_folder = Q(**{f"{item}__item_type": _FOLDER})
        row_is_a_folder = Q(Exact(OuterRef("item_type"), Value(_FOLDER)))
        own_rule = Q(**{f"{item}__path": OuterRef("path")})
        rule_of_a_folder_above = (
            rule_is_on_a_folder
            & Q(**{f"{item}__path__endswith": "/"})
            & Q(StartsWith(OuterRef("path"), F(f"{item}__path")))
        )
        nearest_rule = (
            self._rules_of_stored_items()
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
            .order_by(Length(f"{item}__path").desc())
            .values("given")[:1]
        )
        return Coalesce(Subquery(nearest_rule), Value(default_mask), output_field=IntegerField())
