"""The rows of the role editor: per item, the actions of the role being edited and what the editor may give."""

from dataclasses import dataclass

from django.db.models import Case, IntegerField, Model, OuterRef, QuerySet, Subquery, Value, When
from django.db.models.expressions import Expression
from django.db.models.functions import Lower

from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import applicable_actions_for
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions._file_rules import _FOLDER, _RoleFileRules, _StoredPath
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, EntityPermissionKind
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE, kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role

# The stored own rule of the edited role on a row; None is "no own rule".
_ROLE_RULE = "role_rule_mask"

_OWN = "own"
_INHERITED = "inherited"
_DEFAULT_ACTIONS = "default_actions"

_FOLDERS_FIRST = Case(
    When(item_type=_FOLDER, then=Value(0)), default=Value(1), output_field=IntegerField()
)


@dataclass(frozen=True, kw_only=True)
class _RoleItemRow:
    """One item as the role editor lists it.

    Attributes:
        actions: What the edited role holds on the item.
        source: Where `actions` come from: "own", "inherited" or "default_actions".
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
        inherited_from: The path of the folder whose rule gives `actions`, if one does.
        items_inside_differ: A folder holds something the role has other actions on.
        own_rules_inside: How many own rules the role has on the items inside a folder,
            those the caller cannot view included; 0 for a file.
    """

    path: str
    item_type: str
    inherited_from: str | None
    items_inside_differ: bool
    own_rules_inside: int


class _RoleAccessRows:
    """Lists the items of an organization with one role's actions on each, as one caller sees them.

    What is listed is the caller's: the items the caller can view, outside the recycle
    bin and owned by the organization. A shared built-in item belongs to none, and no
    role can hold a rule on it. What each row says is the role's: its own rule, a folder
    rule above a file or folder, else its Default Actions.

    `editable_actions` is what the escalation ceiling lets the caller give on the item:
    the caller's own actions there, within what a rule on that item may hold. A role
    that cannot have own rules, a built-in one, has none.

    Args:
        role: The role being edited.
        org_id: The organization whose items are listed: the role's own, or for a
            built-in role the one the caller names.
        caller: The caller's permissions in that organization.
    """

    def __init__(self, role: Role, org_id: int, caller: EffectivePermissions):
        self._org_id = org_id
        self._role_access = EffectivePermissions.from_role(role)
        self._caller = EntityPermissionResolver(caller, org_id)

    def items(self, kind: EntityPermissionKind, search: str = "") -> QuerySet:
        """Return the rows of the kind to list, by name, for a page to be cut from.

        Each row carries the caller's actions and the role's own rule: a page is one query.
        """
        rows = self._listed(kind, kind.model._default_manager.filter(org_id=self._org_id))
        if search:
            rows = rows.filter(**{f"{kind.name_field}__icontains": search})
        return rows.annotate(**{_ROLE_RULE: self._own_rule_of_role(kind)}).order_by(
            Lower(kind.name_field), "pk"
        )

    def item_rows(self, kind: EntityPermissionKind, items: list[Model]) -> list[_RoleItemRow]:
        """Return the rows of a page cut from `items(kind)`."""
        default_mask = self._role_access.default_mask(kind.resource_type)
        rows = []
        for item in items:
            own_rule = getattr(item, _ROLE_RULE)
            rows.append(
                _RoleItemRow(
                    entity_id=item.pk,
                    name=getattr(item, kind.name_field),
                    actions=_action_codes(
                        kind, item, default_mask if own_rule is None else own_rule
                    ),
                    source=_DEFAULT_ACTIONS if own_rule is None else _OWN,
                    editable_actions=self._editable(kind, item),
                )
            )
        return rows

    def file_rows(self, parent_path: str) -> list[_RoleFileRow]:
        """Return the files and folders directly in `parent_path`, folders first, then by name.

        Four queries at most: the caller's file rules, the role's, the rows, and which
        items holding a rule of the role inside the folder the caller can view: a rule on
        an item hidden from the caller changes no `items_inside_differ`.

        Args:
            parent_path: A folder as storage holds it; "" is the root.

        Raises:
            ValueError: `parent_path` starts with "/".
        """
        kind = kind_for(_FILE_KIND_CODE)
        folder = _StoredPath.of_folder(parent_path)
        items = self._listed(
            kind,
            kind.model._default_manager.filter(org_id=self._org_id, parent_path=folder.text),
        ).order_by(_FOLDERS_FIRST, Lower("name"), "pk")
        role_rules = _RoleFileRules(kind, self._role_with_rules)
        default_mask = self._role_access.default_mask(kind.resource_type)
        viewable_rule_paths = self._viewable_paths(
            kind, role_rules.rule_paths_inside(self._org_id, folder.text)
        )
        return [
            self._file_row(kind, item, role_rules, default_mask, viewable_rule_paths)
            for item in items
        ]

    def _viewable_paths(self, kind: EntityPermissionKind, paths: list[str]) -> set[str]:
        """Return the paths among `paths` whose items the caller can view; no query for none."""
        if not paths:
            return set()
        stored = kind.model._default_manager.filter(org_id=self._org_id, path__in=paths)
        return set(self._caller.accessible(kind, queryset=stored).values_list("path", flat=True))

    def _file_row(
        self,
        kind: EntityPermissionKind,
        item: Model,
        role_rules: _RoleFileRules,
        default_mask: int,
        viewable_rule_paths: set[str],
    ) -> _RoleFileRow:
        own_rule = role_rules.rule_at(self._org_id, item.path)
        folder_rule = (
            role_rules.nearest_folder_rule_above(self._org_id, item.path)
            if own_rule is None
            else None
        )
        mask = role_rules.mask_for_path(self._org_id, item.path, default_mask=default_mask)
        is_folder = kind._is_folder(item)
        return _RoleFileRow(
            entity_id=item.pk,
            name=item.name,
            path=item.path,
            item_type=item.item_type,
            actions=_action_codes(kind, item, mask),
            source=_rule_source(own_rule, folder_rule),
            inherited_from=None if folder_rule is None else folder_rule.path,
            items_inside_differ=is_folder
            and role_rules.differs_inside(
                self._org_id,
                item.path,
                default_mask=default_mask,
                counted_paths=viewable_rule_paths,
            ),
            own_rules_inside=(
                len(role_rules.rule_paths_inside(self._org_id, item.path)) if is_folder else 0
            ),
            editable_actions=self._editable(kind, item),
        )

    @property
    def _role_with_rules(self) -> Role | None:
        """The edited role when it can hold own rules; a built-in role cannot."""
        return self._role_access.role if self._role_access.has_entity_rules else None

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

    def _editable(self, kind: EntityPermissionKind, item: Model) -> list[str]:
        if self._role_with_rules is None:
            return []
        # The caller's own actions on the row, as the caller's resolver put them there.
        return _action_codes(kind, item, getattr(item, _MASK_ANNOTATION))


def _action_codes(kind: EntityPermissionKind, item: Model, mask: int) -> list[str]:
    """Return the codes of the actions in `mask` a rule on `item` may hold, in catalog order."""
    holdable = mask & int(kind._rule_actions_on(item))
    return bitmask_to_actions(holdable, applicable=applicable_actions_for(kind.resource_type))


def _rule_source(own_rule: object | None, folder_rule: object | None) -> str:
    if own_rule is not None:
        return _OWN
    return _DEFAULT_ACTIONS if folder_rule is None else _INHERITED
