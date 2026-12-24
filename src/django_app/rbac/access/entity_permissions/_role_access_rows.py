"""The rows of the role editor: per item, the actions of the role being edited and what the editor may give."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cached_property
from typing import NamedTuple

from django.contrib.postgres.aggregates import ArrayAgg
from django.db.models import (
    Case,
    Count,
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
from django.db.models.functions import Lower

from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import applicable_actions_for
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions._file_rules import (
    _FOLDER,
    _OwnRule,
    _passes_rule_inside,
    _RoleFileRules,
    _StoredPath,
)
from rbac.access.entity_permissions._inheritance import _differs_from_inherited
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, EntityPermissionKind
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE, kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role

# The stored own rule of the edited role on a row; None is "no own rule".
_ROLE_RULE = "role_rule_mask"

_OWN = "own"
_INHERITED = "inherited"
_DEFAULT_ACTIONS = "default_actions"

# How many matches a search of the file tree returns at most.
_FILE_SEARCH_LIMIT = 50

_FOLDERS_FIRST = Case(
    When(item_type=_FOLDER, then=Value(0)), default=Value(1), output_field=IntegerField()
)


@dataclass(frozen=True, kw_only=True)
class _RoleItemRow:
    """One item as the role editor lists it.

    Attributes:
        actions: What the edited role holds on the item.
        source: Where `actions` come from: "own" when they differ from what the item
            inherits, else "inherited" (from a folder above) or "default_actions".
        editable_actions: The actions the caller may turn on in an own rule of the item.
    """

    entity_id: int
    name: str
    actions: list[str]
    source: str
    editable_actions: list[str]


@dataclass(frozen=True, kw_only=True)
class _RoleFileRow(_RoleItemRow):
    """One file or folder as the role editor's tree lists it.

    Attributes:
        inherited_from: The path of the folder whose rule gives `actions`, when `source`
            is "inherited".
        items_inside_differ: A folder holds something the role has other actions on.
        own_rules_inside: How many own rules the role has on the stored items inside a
            folder that the caller can view, whether or not they differ: what a reset with
            `include_inside` removes there, besides rules on items in the recycle bin that
            the caller could view once restored. 0 for a file.
    """

    path: str
    item_type: str
    inherited_from: str | None
    items_inside_differ: bool
    own_rules_inside: int


@dataclass(frozen=True, kw_only=True)
class _FileSearchRows:
    """The rows a search of the file tree finds.

    Attributes:
        rows: Each match and every folder above it the caller can view, once, by path.
        more_matches: More items matched than the search returns.
    """

    rows: list[_RoleFileRow]
    more_matches: bool


class _DifferingRules(NamedTuple):
    """Rules of the role, alike in their actions, that differ from what their items inherit."""

    mask: int
    # The actions a rule on these items may hold.
    holdable: int
    rule_count: int


@dataclass(frozen=True, kw_only=True)
class _OwnRuleSummary:
    """How the role's own rules on one kind's items differ, over every item the caller can view.

    Attributes:
        rules: How many items differ from what they inherit.
        rules_with_action: Per action code, how many of them hold it; 0 left out.
        rules_without_action: Per action code, how many of them can hold it and do not;
            0 left out.
        has_items_without_rule: Some item does not differ (files: a top-level one).
    """

    rules: int
    rules_with_action: dict[str, int]
    rules_without_action: dict[str, int]
    has_items_without_rule: bool

    @classmethod
    def of(
        cls,
        kind: EntityPermissionKind,
        differing: Iterable[_DifferingRules],
        *,
        has_items_without_rule: bool,
    ) -> "_OwnRuleSummary":
        applicable = applicable_actions_for(kind.resource_type)
        rules = 0
        with_action: Counter[str] = Counter()
        without_action: Counter[str] = Counter()
        for mask, holdable, rule_count in differing:
            rules += rule_count
            for code in bitmask_to_actions(mask & holdable, applicable=applicable):
                with_action[code] += rule_count
            for code in bitmask_to_actions(holdable & ~mask, applicable=applicable):
                without_action[code] += rule_count
        return cls(
            rules=rules,
            rules_with_action=dict(with_action),
            rules_without_action=dict(without_action),
            has_items_without_rule=has_items_without_rule,
        )


class _FilesInView(NamedTuple):
    """What of the file tree the caller can view, as far as a summary needs it."""

    # The paths of the items holding a rule of the role.
    rule_paths: frozenset[str]
    top_level_items: int


class _RoleAccessRows:
    """Lists the items of an organization with one role's actions on each, as one caller sees them.

    What is listed is the caller's: the items the caller can view, outside the recycle
    bin and owned by the organization. A shared built-in item belongs to none, and no
    role can hold a rule on it. What each row says is the role's: its own rule, a folder
    rule above a file or folder, else its permissions for new items. A rule is "own" only where it
    differs from what the item inherits (`_differs_from_inherited`), as a save stores it.

    `editable_actions` is what the escalation ceiling lets the caller give on the item:
    the caller's own actions there, within what a rule on that item may hold. A role
    that cannot have own rules, a built-in one, has none.

    A role being created holds nothing yet: no rules and no permissions for new items, so every row
    lists no permissions, and the caller may give what they hold.

    Args:
        role: The role being edited; None for a role being created.
        org_id: The organization whose items are listed: the role's own, or for a
            built-in role or a role being created the one the caller names.
        caller: The caller's permissions in that organization.
    """

    def __init__(self, role: Role | None, org_id: int, caller: EffectivePermissions):
        self._org_id = org_id
        self._role_access = (
            EffectivePermissions(is_superadmin=False, role=None)
            if role is None
            else EffectivePermissions.from_role(role)
        )
        self._is_built_in_role = role is not None and role.is_built_in
        self._caller = EntityPermissionResolver(caller, org_id)

    def items(self, kind: EntityPermissionKind, search: str = "") -> QuerySet:
        """Return the rows of the kind to list, newest first, for a page to be cut from.

        Each row carries the caller's actions and the role's own rule: a page is one query.
        """
        rows = self._listed(kind, self._organization_items(kind))
        if search:
            rows = rows.filter(**{f"{kind.name_field}__icontains": search})
        # Agents created before creation times were recorded have none: they count as oldest.
        return rows.annotate(**{_ROLE_RULE: self._own_rule_of_role(kind)}).order_by(
            F("created_at").desc(nulls_last=True), "-pk"
        )

    def item_rows(self, kind: EntityPermissionKind, items: list[Model]) -> list[_RoleItemRow]:
        """Return the rows of a page cut from `items(kind)`."""
        default_mask = self._default_mask(kind)
        rows = []
        for item in items:
            own_rule = getattr(item, _ROLE_RULE)
            is_own = self._is_own(kind, item, own_rule, default_mask)
            rows.append(
                _RoleItemRow(
                    entity_id=item.pk,
                    name=getattr(item, kind.name_field),
                    actions=self._codes(kind, item, default_mask if own_rule is None else own_rule),
                    source=_OWN if is_own else _DEFAULT_ACTIONS,
                    editable_actions=self._editable(kind, item),
                )
            )
        return rows

    def own_rule_summary(self, kind: EntityPermissionKind) -> _OwnRuleSummary:
        """Return how the role's rules on the kind's items the caller can view differ from its
        permissions for new items, whatever page or search is listed.

        One query: those items counted per rule mask of the role. A mask is a handful of
        bits, so the groups are few however many items there are.
        """
        default_mask = self._default_mask(kind)
        # A rule on any item of a flat kind may hold the same actions.
        holdable = int(kind._actions_a_rule_may_hold)
        groups = (
            self._listed(kind, self._organization_items(kind))
            .annotate(**{_ROLE_RULE: self._own_rule_of_role(kind)})
            .values(_ROLE_RULE)
            .annotate(item_count=Count("pk"))
            .order_by()
        )
        differing = []
        has_items_without_rule = False
        for group in groups:
            own_rule = group[_ROLE_RULE]
            if own_rule is not None and _differs_from_inherited(
                own_rule, default_mask, holdable=holdable
            ):
                differing.append(_DifferingRules(own_rule, holdable, group["item_count"]))
            elif group["item_count"]:
                # A role without rules counts every item in one group, which may be empty.
                has_items_without_rule = True
        return _OwnRuleSummary.of(kind, differing, has_items_without_rule=has_items_without_rule)

    def file_rows(self, parent_path: str) -> list[_RoleFileRow]:
        """Return the files and folders directly in `parent_path`, folders first, then by name.

        A few queries whatever the folder holds: the caller's file rules, the role's, the
        rows, and what of the tree the caller can view (`_files_in_view`): a rule on an
        item hidden from the caller changes no `items_inside_differ` and no
        `own_rules_inside`.

        Args:
            parent_path: A folder as storage holds it; "" is the root.

        Raises:
            ValueError: `parent_path` starts with "/".
        """
        kind = self._file_kind
        folder = _StoredPath.of_folder(parent_path)
        items = self._listed(
            kind, self._organization_items(kind).filter(parent_path=folder.text)
        ).order_by(_FOLDERS_FIRST, Lower("name"), "pk")
        return [self._file_row(kind, item) for item in items]

    def file_search_rows(self, search: str) -> _FileSearchRows:
        """Return the files and folders whose name holds `search`, ignoring case, anywhere in
        the tree, each with every folder above it.

        The first `_FILE_SEARCH_LIMIT` matches by path among the items the caller can
        view. A folder above a match comes as the folder listing shows it: as a row when
        the caller can view it, else not at all. Two queries besides those of
        `file_rows`: the matches, and then the folders above them by path.
        """
        kind = self._file_kind
        organization_items = self._organization_items(kind)
        named = self._listed(kind, organization_items.filter(name__icontains=search))
        # One more than the limit tells whether the limit cut the matches.
        found = list(named.order_by("path")[: _FILE_SEARCH_LIMIT + 1])
        matches = found[:_FILE_SEARCH_LIMIT]
        matched_paths = {match.path for match in matches}
        folder_paths = {
            folder_path
            for match in matches
            for folder_path in _StoredPath(match.path).folders_above()
        } - matched_paths
        # No folder paths ask nothing of the database.
        folders = self._listed(kind, organization_items.filter(path__in=folder_paths))
        items = sorted([*matches, *folders], key=lambda item: item.path)
        return _FileSearchRows(
            rows=[self._file_row(kind, item) for item in items],
            more_matches=len(found) > _FILE_SEARCH_LIMIT,
        )

    def file_own_rule_summary(self) -> _OwnRuleSummary:
        """Return how the role's rules on the files and folders the caller can view differ
        from what each inherits, over the whole tree.

        `has_items_without_rule` speaks of top-level items: those alone inherit the
        permissions for new items. Counted from the role's rules and `_files_in_view`.
        """
        kind = self._file_kind
        role_rules = self._role_file_rules
        org_id, default_mask = self._org_id, self._default_mask(kind)
        viewable_rule_paths = self._files_in_view.rule_paths
        differing = []
        differing_top_level_items = 0
        for rule in role_rules.rules_of(org_id):
            if rule.path not in viewable_rule_paths:
                continue
            inherited = role_rules.inherited_mask(org_id, rule.path, default_mask=default_mask)
            if _differs_from_inherited(rule.mask, inherited, holdable=rule.holdable):
                differing.append(_DifferingRules(rule.mask, rule.holdable, 1))
                differing_top_level_items += _StoredPath(rule.path).is_top_level
        return _OwnRuleSummary.of(
            kind,
            differing,
            has_items_without_rule=self._files_in_view.top_level_items > differing_top_level_items,
        )

    def _file_row(self, kind: EntityPermissionKind, item: Model) -> _RoleFileRow:
        role_rules = self._role_file_rules
        default_mask = self._default_mask(kind)
        own_rule = role_rules.rule_at(self._org_id, item.path)
        folder_rule = role_rules.nearest_folder_rule_above(self._org_id, item.path)
        inherited = role_rules.inherited_mask(self._org_id, item.path, default_mask=default_mask)
        is_own = self._is_own(kind, item, None if own_rule is None else own_rule.mask, inherited)
        # What lies inside counts only for a folder whose rule reaches it.
        holds_what_follows_it = _passes_rule_inside(item.item_type, item.path)
        rule_paths_inside = (
            role_rules.rule_paths_inside(self._org_id, item.path) if holds_what_follows_it else []
        )
        return _RoleFileRow(
            entity_id=item.pk,
            name=item.name,
            path=item.path,
            item_type=item.item_type,
            actions=self._codes(
                kind,
                item,
                role_rules.mask_for_path(self._org_id, item.path, default_mask=default_mask),
            ),
            source=_file_source(is_own=is_own, folder_rule=folder_rule),
            inherited_from=None if is_own or folder_rule is None else folder_rule.path,
            items_inside_differ=holds_what_follows_it
            and role_rules.differs_inside(
                self._org_id,
                item.path,
                default_mask=default_mask,
                counted_paths=self._files_in_view.rule_paths,
            ),
            # Only the rules the caller can view are counted: never a number of hidden items.
            own_rules_inside=sum(
                path in self._files_in_view.rule_paths for path in rule_paths_inside
            ),
            editable_actions=self._editable(kind, item),
        )

    @cached_property
    def _files_in_view(self) -> _FilesInView:
        """Which items holding a rule of the role, and how many top-level items, the caller
        can view, in one query."""
        kind = self._file_kind
        rule_paths = [rule.path for rule in self._role_file_rules.rules_of(self._org_id)]
        holds_a_rule = Q(path__in=rule_paths)
        top_level = Q(parent_path="")
        candidates = self._organization_items(kind).filter(holds_a_rule | top_level)
        in_view = self._caller.accessible(kind, queryset=candidates).aggregate(
            rule_paths=ArrayAgg("path", filter=holds_a_rule),
            top_level_items=Count("pk", filter=top_level),
        )
        # No rules make the array aggregate NULL.
        return _FilesInView(frozenset(in_view["rule_paths"] or ()), in_view["top_level_items"])

    @cached_property
    def _role_file_rules(self) -> _RoleFileRules:
        """The edited role's rules on files and folders, read once on first use."""
        return _RoleFileRules(self._file_kind, self._role_with_rules)

    @cached_property
    def _file_kind(self) -> EntityPermissionKind:
        return kind_for(_FILE_KIND_CODE)

    @property
    def _role_with_rules(self) -> Role | None:
        """The edited role when it can hold own rules; a built-in role cannot, a role being
        created holds none yet."""
        return self._role_access.role if self._role_access.has_entity_rules else None

    def _default_mask(self, kind: EntityPermissionKind) -> int:
        return self._role_access.default_mask(kind.resource_type)

    def _organization_items(self, kind: EntityPermissionKind) -> QuerySet:
        return kind.model._default_manager.filter(org_id=self._org_id)

    def _listed(self, kind: EntityPermissionKind, rows: QuerySet) -> QuerySet:
        """Narrow `rows` to the ones the caller can view, each with the caller's actions."""
        return self._caller.accessible(kind, queryset=rows).only(
            kind.name_field, *kind._rule_item_fields
        )

    def _own_rule_of_role(self, kind: EntityPermissionKind) -> Expression:
        role = self._role_with_rules
        if role is None:
            return Value(None, output_field=IntegerField())
        own_rule = kind.rule_model.objects.filter(role=role, **{kind.link_field: OuterRef("pk")})
        return Subquery(own_rule.values("permissions"))

    @staticmethod
    def _is_own(
        kind: EntityPermissionKind, item: Model, own_rule: int | None, inherited: int
    ) -> bool:
        """Whether the role's rule on `item` differs from what the item inherits."""
        if own_rule is None:
            return False
        holdable = int(kind._rule_actions_on(item))
        return _differs_from_inherited(own_rule, inherited, holdable=holdable)

    def _editable(self, kind: EntityPermissionKind, item: Model) -> list[str]:
        if self._is_built_in_role:
            return []
        # The caller's own actions on the row, as the caller's resolver put them there.
        return self._codes(kind, item, getattr(item, _MASK_ANNOTATION))

    @staticmethod
    def _codes(kind: EntityPermissionKind, item: Model, mask: int) -> list[str]:
        """Return the codes of the actions in `mask` a rule on `item` may hold, in catalog order."""
        holdable = mask & int(kind._rule_actions_on(item))
        return bitmask_to_actions(holdable, applicable=applicable_actions_for(kind.resource_type))


def _file_source(*, is_own: bool, folder_rule: _OwnRule | None) -> str:
    if is_own:
        return _OWN
    return _DEFAULT_ACTIONS if folder_rule is None else _INHERITED
