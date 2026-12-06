from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import reduce
from operator import or_
from typing import ClassVar

from django.apps import apps
from django.db.models import (
    Case,
    Count,
    Expression,
    IntegerField,
    Min,
    Model,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce, Length
from django.db.models.lookups import GreaterThan
from src.shared.models.storage_scope import StorageAction

from rbac.access.entity_permissions._file_rules import (
    _BATCH_ROOT,
    _FOLDER,
    _batch_root_expression,
    _BinnedRow,
    _RoleFileRules,
    _StoredPath,
)
from rbac.access.entity_permissions.dependencies import ActionDependencies
from rbac.models import Role
from rbac.models.enums import Permission, ResourceType

# The name under which a row carries a principal's actions on it (`with_actions`).
_MASK_ANNOTATION = "entity_permissions_mask"

# How many binned rows one row of `_rows_narrowed_below` stands for.
_NARROWED_ROW_COUNT = "narrowed_row_count"

# What no organization may do on a shared built-in item: delete what every organization shares.
_WITHHELD_ON_SHARED_ITEMS = int(Permission.DELETE)


@dataclass(frozen=True, kw_only=True)
class EntityPermissionKind(ABC):
    """One kind of item a role can hold its own actions on, described as data.

    Kinds differ in values, never in code paths: the one behaviour a kind overrides is
    how a role's actions on an item are resolved (`with_actions`).

    Attributes:
        code: Name of the kind on the wire.
        resource_type: Resource type whose default actions apply to items without an
            own rule. Several kinds may share one.
        model_label: `app_label.ModelName` of the item.
        rule_model_label: `app_label.ModelName` of the model storing own rules.
        link_field: Foreign key of the rule model that points at the item.
        entity_actions: Actions an own rule may hold.
        reference_action: Action needed on an item to start referencing it elsewhere.
        dependencies: Which actions cannot be saved without another one.
        supports_auto_grant: Whether a role chooses if its default actions apply to
            items created by other roles.
        name_field: Field of the item shown to people.
    """

    code: str
    resource_type: ResourceType
    model_label: str
    rule_model_label: str
    link_field: str
    entity_actions: Permission
    reference_action: Permission
    dependencies: ActionDependencies
    supports_auto_grant: bool
    name_field: str = "name"

    # Models are resolved on use, not on import, so the registry can be imported
    # before the app registry is ready.
    @property
    def model(self) -> type[Model]:
        return apps.get_model(self.model_label)

    @property
    def rule_model(self) -> type[Model]:
        return apps.get_model(self.rule_model_label)

    def org_scope_q(self, org_id: int) -> Q:
        """Return the filter for the items of this kind an organization can reach.

        It is the visibility rule every org-scoped endpoint already applies (own rows,
        plus shared built-in rows where the model has them), minus the rows the model
        keeps internal. Access to a single item is decided afterwards, by `with_actions`.
        """
        # NOTE: imported here because rbac.scoping.fields reaches rbac.access.catalog
        # through the org context, and the catalog imports the kinds.
        from rbac.scoping.fields import org_visible_q

        visible_rows = org_visible_q(self.model, org_id)
        internal_rows = self.model.internal_rows
        return visible_rows if internal_rows is None else visible_rows & ~internal_rows

    def _on_shared_items(self, mask: Expression) -> Expression:
        """Return `mask` with Delete taken off a shared built-in item, one that belongs to no organization.

        The one place that says what a role holds on a shared item: no organization may
        delete what every organization shares. Every other action is the role's, as on
        any item without an own rule; a shared item never has one. Asked wherever a
        mask is computed for rows of a kind whose model has shared rows; files and
        folders always belong to an organization.
        """
        return Case(
            When(org__isnull=True, then=mask.bitand(~_WITHHELD_ON_SHARED_ITEMS)),
            default=mask,
            output_field=IntegerField(),
        )

    @staticmethod
    def _on_shared_item(item: Model, mask: int) -> int:
        """`_on_shared_items` for one loaded item."""
        return mask & ~_WITHHELD_ON_SHARED_ITEMS if item.org_id is None else mask

    # NOTE: the members below say what an own rule on one given item may hold and
    # what a set of rules gives. They serve the role permission editor, the
    # escalation ceiling and the "Who has access" report (`RoleAccessReport`), and
    # stay private until their public names are approved.

    # Fields of an item the methods below read; the editor loads them with the item.
    _rule_item_fields: ClassVar[tuple[str, ...]] = ()

    def _is_folder(self, item: Model) -> bool:
        """Return whether a rule on `item` is a folder rule, which also decides for what lies inside."""
        return False

    def _rule_actions_on(self, item: Model) -> Permission:
        """Return the actions an own rule on `item` may hold."""
        return self.entity_actions

    @property
    def _actions_a_rule_may_hold(self) -> Permission:
        """The actions an own rule may hold on some item of the kind: every `_rule_actions_on`."""
        return self.entity_actions

    def _rows_narrowed_below(self, points: Sequence[Model], org_id: int) -> list[Model]:
        """Return the items of `org_id`, besides the rule `points`, that the ceiling must
        compare too.

        Items the points' rules decide for in a way no point stands for; read in one
        query, in the shape of the points. Items that every rule answers alike come as
        one unsaved row, which carries how many it stands for in `_NARROWED_ROW_COUNT`.
        None for a flat kind: there a rule decides for its own item only.
        """
        return []

    def _inside_q(self, item: Model) -> Q:
        """Return the filter, on `model`, for the stored items that lie inside `item`, the
        item itself left out: none for a flat kind, whose items hold nothing."""
        return Q(pk__in=[])

    def _first_folder_holding(self, folders: Sequence[Model]) -> Callable[[Model], Model | None]:
        """Return a lookup of the first of `folders` a stored item lies inside, as
        `_inside_q` decides, or None: a flat kind's items lie inside nothing."""
        return lambda item: None

    def _rules_deciding_for(self, item: Model) -> Q:
        """Return the filter, on `rule_model`, for the rules of any role that may decide its
        actions on `item`, a stored item: a flat kind's item is decided by its own rule alone."""
        return Q(**{self.link_field: item})

    def _inherited_from(self, item: Model, rules: Mapping[Model, int]) -> str | None:
        """Return the path of the folder whose rule gives a stored `item` its actions, for a
        role with these own rules; None when its own rule or the default actions do.

        A flat kind has no folders. `rules` are as `_actions_by_rules` takes them.
        """
        return None

    def _rule_point_rows(self) -> QuerySet:
        """Return the rows whose own rules the escalation ceiling compares, of every organization.

        The rows in the recycle bin are among them: a rule stays with its item there
        and applies again once the item is restored. For files and folders that includes
        what a binned folder's rule reaches inside it. A row binned before batches
        existed is not: it can never be restored, so it could only refuse wrongly.
        """
        return self.model._base_manager.exclude(active=False, soft_delete_batch__isnull=True)

    @abstractmethod
    def _actions_by_rules(
        self, rules: Mapping[Model, int], *, default_mask: int
    ) -> Callable[[Model], int]:
        """Return the function giving an item the actions of a role that has these own rules.

        What `with_actions` answers, for rules that are already read: nothing is
        queried. An item is asked for with its `_rule_item_fields` loaded.

        Args:
            rules: The role's own rules, by the item each is on.
            default_mask: The role's default actions for `resource_type`.
        """

    @abstractmethod
    def with_actions(
        self, queryset: QuerySet, *, role: Role, default_mask: int, include_binned: bool = False
    ) -> QuerySet:
        """Annotate each row with `entity_permissions_mask`, the role's actions on it.

        Args:
            queryset: Rows of `model`.
            role: The role whose own rules apply.
            default_mask: The role's default actions for `resource_type`, used for a
                row no rule decides.
            include_binned: Answer a row in the recycle bin as if nothing were in the
                bin: the rules of binned items count for the binned rows they reach.
                Rows outside the bin are answered alike either way.
        """


class FlatEntityPermissionKind(EntityPermissionKind):
    """A kind without a hierarchy: an item's own rule, else the role's default actions."""

    def _actions_by_rules(
        self, rules: Mapping[Model, int], *, default_mask: int
    ) -> Callable[[Model], int]:
        holdable = self._holdable(default_mask)
        return lambda item: rules.get(item, default_mask) & holdable

    def with_actions(
        self, queryset: QuerySet, *, role: Role, default_mask: int, include_binned: bool = False
    ) -> QuerySet:
        # An own rule replaces the default even when it holds no actions (0). A role has
        # at most one rule per item (unique constraint), so the subquery is scalar. The
        # rule is the item's own, so a binned row is answered by it either way.
        own_rule_mask = self.rule_model.objects.filter(
            role=role, **{self.link_field: OuterRef("pk")}
        ).values("permissions")
        own_rule_else_default = Coalesce(
            Subquery(own_rule_mask), Value(default_mask), output_field=IntegerField()
        )
        mask = own_rule_else_default.bitand(self._holdable(default_mask))
        return queryset.annotate(**{_MASK_ANNOTATION: self._on_shared_items(mask)})

    def _holdable(self, default_mask: int) -> int:
        """Return the bits an item's actions can hold for a role with these default actions."""
        # Create is held for the whole resource type: a rule never adds it. Any other
        # bit outside `entity_actions` is no action of the kind and grants nothing.
        return int(self.entity_actions) | (default_mask & Permission.CREATE)


class StorageEntityPermissionKind(EntityPermissionKind):
    """Files and folders: an item's own rule, else the rule of the nearest ancestor folder
    that has one, else the role's default actions."""

    _rule_item_fields: ClassVar[tuple[str, ...]] = ("item_type", "path", "soft_delete_batch")

    def _is_folder(self, item: Model) -> bool:
        return item.item_type == _FOLDER

    def _rule_actions(self, *, on_folder: bool) -> Permission:
        """Return the actions an own rule may hold on a folder, or on a file.

        The one place that says a folder holds Create: writing a rule, reading what
        the rules give and naming a refused action all ask here.
        """
        # Create on a folder says "something may be put into it". Whether a file may be
        # created is asked of its folder, so a rule on a file never holds it.
        folder_only = Permission.CREATE if on_folder else Permission(0)
        return self.entity_actions | folder_only

    def _rule_actions_on(self, item: Model) -> Permission:
        return self._rule_actions(on_folder=self._is_folder(item))

    @property
    def _actions_a_rule_may_hold(self) -> Permission:
        return self._rule_actions(on_folder=True)

    def _inside_q(self, item: Model) -> Q:
        if not self._is_folder(item):
            return super()._inside_q(item)
        return _StoredPath.of_folder(item.path).holds_q()

    def _first_folder_holding(self, folders: Sequence[Model]) -> Callable[[Model], Model | None]:
        # Indexed by path, so a lookup walks the item's own folders, not all of `folders`.
        by_path: dict[str, tuple[int, Model]] = {}
        for index, folder in enumerate(folders):
            if self._is_folder(folder):
                by_path.setdefault(_StoredPath.of_folder(folder.path).text, (index, folder))

        def first_holding(item: Model) -> Model | None:
            holding = [
                by_path[path] for path in _StoredPath(item.path).folders_above() if path in by_path
            ]
            return min(holding, key=lambda entry: entry[0])[1] if holding else None

        return first_holding

    def _rule_point_rows(self) -> QuerySet:
        # A binned point is judged within its batch (see `_RoleFileRules`).
        return super()._rule_point_rows().annotate(**{_BATCH_ROOT: _batch_root_expression()})

    def _rows_narrowed_below(self, points: Sequence[Model], org_id: int) -> list[Model]:
        # A binned folder's rule narrows the binned rows of other batches below it, and
        # those rows are no rule points: what a restore gives them may come from stored
        # folders between the binned folder and the row. So every such row is read, in
        # one query bounded by the binned folder points, and compared like a point.
        binned_folders = [
            point
            for point in points
            if not point.active and self._is_folder(point) and point.path.endswith("/")
        ]
        if not binned_folders:
            return []
        # Only a row whose top-level item lies strictly below the folder is narrowed by
        # it; one of the folder's own batch, or of a batch binned whole at or above the
        # folder's path, takes what its own place gives, as its point already does.
        narrowed_by_a_binned_folder = reduce(
            or_,
            (
                Q(org_id=folder.org_id, path__startswith=folder.path)
                & Q(GreaterThan(Length(_BATCH_ROOT), len(folder.path)))
                for folder in binned_folders
            ),
        )
        # Such a row has no rule of its own (it is no point), so what it gets depends on
        # its folder, its batch and that batch's top-level item, and on whether it is a
        # folder: the rows alike in these are answered alike and read as one group, so
        # the cost follows the folders below the binned ones, not the rows in them.
        groups = (
            self._rule_point_rows()
            .filter(narrowed_by_a_binned_folder, active=False)
            .filter(self.org_scope_q(org_id))
            .exclude(pk__in=[point.pk for point in points])
            .values("org_id", "parent_path", "item_type", "soft_delete_batch", _BATCH_ROOT)
            .annotate(sample_path=Min("path"), row_count=Count("pk"))
            .order_by("org_id", "parent_path", "item_type", "soft_delete_batch")
        )
        return [self._narrowed_group_row(group) for group in groups]

    def _narrowed_group_row(self, group: Mapping) -> Model:
        """Return an unsaved binned row standing for one group of `_rows_narrowed_below`."""
        row = self.model(
            org_id=group["org_id"],
            path=group["sample_path"],
            item_type=group["item_type"],
            active=False,
            soft_delete_batch=group["soft_delete_batch"],
        )
        setattr(row, _BATCH_ROOT, group[_BATCH_ROOT])
        setattr(row, _NARROWED_ROW_COUNT, group["row_count"])
        return row

    def _rules_deciding_for(self, item: Model) -> Q:
        # The item's own rule and the rules of the stored folders above it.
        link = self.link_field
        return Q(
            **{
                f"{link}__org_id": item.org_id,
                f"{link}__path__in": [item.path, *_StoredPath(item.path).folders_above()],
                f"{link}__active": True,
            }
        )

    def _inherited_from(self, item: Model, rules: Mapping[Model, int]) -> str | None:
        file_rules = self._file_rules_given(rules)
        if file_rules.rule_at(item.org_id, item.path) is not None:
            return None
        folder_rule = file_rules.nearest_folder_rule_above(item.org_id, item.path)
        return None if folder_rule is None else folder_rule.path

    def _file_rules_given(self, rules: Mapping[Model, int]) -> _RoleFileRules:
        """Return the file rules of a role with these own rules, by the item each is on."""
        return _RoleFileRules(
            self,
            None,
            rule_rows=[
                (item.org_id, item.path, item.item_type, item.active, item.soft_delete_batch, mask)
                for item, mask in rules.items()
            ],
        )

    def _actions_by_rules(
        self, rules: Mapping[Model, int], *, default_mask: int
    ) -> Callable[[Model], int]:
        # A binned folder's rule reaches what was binned with it; a stored item never
        # takes it, though a new one may have its path (see `_RoleFileRules`). An item is
        # a rule point, so a binned one carries its batch's top-level path.
        file_rules = self._file_rules_given(rules)

        def actions_on(item: Model) -> int:
            # A row binned before batches existed has no batch to find a top-level item
            # in: it is its own, and so takes no stored rule at its own path.
            binned_row = (
                None
                if item.active
                else _BinnedRow(
                    item.soft_delete_batch, getattr(item, _BATCH_ROOT, None) or item.path
                )
            )
            return file_rules.mask_for_path(
                item.org_id, item.path, default_mask=default_mask, binned_row=binned_row
            )

        return actions_on

    def with_actions(
        self, queryset: QuerySet, *, role: Role, default_mask: int, include_binned: bool = False
    ) -> QuerySet:
        if include_binned:
            # The rules of binned items reach within their batch, which this row names.
            queryset = queryset.annotate(**{_BATCH_ROOT: _batch_root_expression()})
        # What a rule gives depends on the item: a folder rule may hold Create, a file
        # never takes it. So the flat formula does not apply and `_RoleFileRules` decides.
        # NOTE: the role's rules are read here on every call, one small query before the
        # rows are, because this signature cannot carry the rules the resolver has already
        # read for its path methods. Follow-up: let a kind hand out the rules of a role as
        # an object the resolver keeps for the request; that needs a new public method
        # on the kind, whose name is waiting for approval.
        rules = _RoleFileRules(self, role, include_binned=include_binned)
        return queryset.annotate(
            **{_MASK_ANNOTATION: rules.mask_expression(default_mask=default_mask)}
        )


_NO_PERMISSION = Permission(0)


@dataclass(frozen=True)
class _FileAccessFlag:
    """One flag of a machine's file access row, in the three vocabularies of files.

    Attributes:
        field_name: The flag's column on a file access row (`BaseSurfaceStorageItem`).
        action_name: The flag as people read it: what the machine may do on the file.
        storage_action: What the flag lets code do, as its storage credential grants it.
        permission: The action whoever gives the flag must hold on the file or folder.
        permission_on_folder: What giving it on a folder also needs: putting files into
            a folder is Create on it.
    """

    field_name: str
    action_name: str
    storage_action: StorageAction
    permission: Permission
    permission_on_folder: Permission = _NO_PERMISSION


# The one mapping between a machine's file access flags, storage actions and the file
# actions of a role, in the order of the flags on a row. List and View both need View.
FILE_ACCESS_FLAGS: tuple[_FileAccessFlag, ...] = (
    _FileAccessFlag("can_list", "list", StorageAction.LIST, Permission.READ),
    _FileAccessFlag("can_view", "view", StorageAction.READ, Permission.READ),
    _FileAccessFlag(
        "can_edit",
        "edit",
        StorageAction.WRITE,
        Permission.UPDATE,
        permission_on_folder=Permission.CREATE,
    ),
    _FileAccessFlag("can_delete", "delete", StorageAction.DELETE, Permission.DELETE),
)
