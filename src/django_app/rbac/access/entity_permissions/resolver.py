"""What one principal may do on single items of an organization."""

from collections.abc import Callable, Collection, Iterable, Mapping
from functools import cached_property, reduce
from itertools import starmap
from operator import or_
from typing import NamedTuple

from django.contrib.postgres.aggregates import BitOr, BoolOr
from django.db import connection
from django.db.models import Count, F, IntegerField, Model, Q, QuerySet, Value
from django.db.models.lookups import Exact
from rest_framework.exceptions import APIException

from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import applicable_actions_for
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions._file_rules import _FOLDER, _RoleFileRules, _StoredPath
from rbac.access.entity_permissions.errors import (
    NAMED_DENIED_LIMIT,
    DeniedEntity,
    EntityPermissionDeniedError,
    _denied_entities,
)
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, EntityPermissionKind
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE, kind_for
from rbac.access.resolver import PermissionResolver, resolve_request_permissions
from rbac.models.enums import Permission
from rbac.scoping.fields import resolve_active_org_id


class RefusedItems(NamedTuple):
    """What a refusal over many items tells about them: `EntityPermissionDeniedError`'s keys.

    Attributes:
        denied: The refused items the caller can view, at most `NAMED_DENIED_LIMIT`,
            ordered by name.
        more_denied_count: The other refused items the caller can view.
        has_hidden_denied_entities: Whether some refused items are ones the caller cannot
            view or cannot reach; never how many.
    """

    denied: list[DeniedEntity]
    more_denied_count: int
    has_hidden_denied_entities: bool


_NOTHING_REFUSED = RefusedItems(denied=[], more_denied_count=0, has_hidden_denied_entities=False)


class _ViewableItem(NamedTuple):
    id: int
    name: str
    mask: int


class _PrimaryKeys:
    """Reads the ids a request names as primary keys of one model, or refuses them.

    Validates and never converts: an id is a whole number that is not negative, or text
    made of the digits 0-9 alone, within the range of the primary key column. Read
    leniently, `5.5`, `True` or `" 5"` would become the id of another item and be
    answered for it; an id beyond the column would reach the database as a wrong type.
    """

    def __init__(self, model: type[Model]):
        # The column's range as Django knows it for the primary key's field type.
        _, self._highest = connection.ops.integer_field_range(model._meta.pk.get_internal_type())

    def read(self, entity_ids: Iterable[int | str], *, not_found: APIException) -> list[int]:
        """Return the ids as integers, each once, in the order given.

        Raises:
            not_found: An id is not written as a primary key of the model.
        """
        primary_keys = [self._read_one(entity_id) for entity_id in entity_ids]
        if None in primary_keys:
            raise not_found
        return list(dict.fromkeys(primary_keys))

    def _read_one(self, entity_id: object) -> int | None:
        if isinstance(entity_id, str):
            # The length is checked first: Python refuses to read very long digit strings.
            is_number = entity_id.isascii() and entity_id.isdigit()
            if not is_number or len(entity_id) > len(str(self._highest)):
                return None
            entity_id = int(entity_id)
        # `True` is an `int` to Python and would otherwise be read as the id 1.
        is_whole_number = isinstance(entity_id, int) and not isinstance(entity_id, bool)
        return entity_id if is_whole_number and 0 <= entity_id <= self._highest else None


class EntityPermissionResolver:
    """Answers what a principal may do on an item, and which items an action reaches.

    An item's actions are its own rule for the principal's role, else the role's
    permissions for new items of the item's resource type; a file or folder without a rule
    first takes the rule of the nearest folder above it that has one. Access never
    comes from who created the item. Every answer stays inside one organization: an
    item of another organization, an item in the recycle bin and a row the model keeps
    internal have no actions, exactly like an item that does not exist. The recycle bin
    alone asks about its items (`include_binned`).

    The `file_*` methods, `refused_files` and `pass_through_folder_paths` speak about
    storage paths. A path is written as `StorageFile.path` holds it: from the
    organization's root, no leading "/", a folder ending with "/". They read the
    role's file rules once for this resolver.

    Args:
        effective: The principal's resolved permissions in the organization.
        org_id: The organization the answers are about.
    """

    def __init__(self, effective: EffectivePermissions, org_id: int):
        self._effective = effective
        self._org_id = org_id

    @classmethod
    def for_request(cls, request) -> "EntityPermissionResolver":
        """Return the resolver of the caller in the request's active org, built once per request."""
        resolver = getattr(request, "_entity_permission_resolver", None)
        if resolver is None:
            resolver = cls(resolve_request_permissions(request), resolve_active_org_id(request))
            request._entity_permission_resolver = resolver
        return resolver

    @classmethod
    def for_user(cls, user, org_id: int) -> "EntityPermissionResolver":
        """Return the resolver of `user` in `org_id`, for code that has no request.

        Raises:
            OrgMembershipRequiredError: `user` may not act in the organization.
        """
        return cls(PermissionResolver().resolve(user=user, org_id=org_id), org_id)

    def with_actions(
        self,
        kind: EntityPermissionKind,
        queryset: QuerySet | None = None,
        *,
        include_binned: bool = False,
    ) -> QuerySet:
        """Return the organization's rows of the kind, each with `entity_permissions_mask`.

        The mask holds the principal's actions on the row. No rule table is read for a
        principal that cannot have rules.

        Args:
            queryset: Rows of `kind.model` to narrow. Defaults to the rows outside the
                recycle bin, or to every row with `include_binned`.
            include_binned: Answer for the rows in the recycle bin as if nothing were in
                the bin: what the principal could do on each were it restored. Only the
                recycle bin asks this; every other check leaves binned rows out.
        """
        rows = self._rows_in_scope(kind, queryset, include_binned=include_binned)
        default_mask = self._default_mask(kind)
        if not self._effective.has_entity_rules:
            default = Value(default_mask, output_field=IntegerField())
            return rows.annotate(**{_MASK_ANNOTATION: kind._on_shared_items(default)})
        return kind.with_actions(
            rows,
            role=self._effective.role,
            default_mask=default_mask,
            include_binned=include_binned,
        )

    def accessible(
        self,
        kind: EntityPermissionKind,
        action: Permission = Permission.READ,
        queryset: QuerySet | None = None,
        *,
        include_binned: bool = False,
    ) -> QuerySet:
        """Return `with_actions(kind, queryset, include_binned=...)` narrowed to the rows the action reaches."""
        # NOTE: the mask is computed in WHERE and again in SELECT, so a flat kind costs
        # two probes of the rule table's unique index per row. Joining the rule table
        # instead would make it one, should a list ever get large enough to matter.
        rows = self.with_actions(kind, queryset, include_binned=include_binned)
        return rows.filter(self.holding(action))

    def _viewable_ids(
        self,
        kind: EntityPermissionKind,
        entity_ids: Iterable[int | None],
        *,
        include_binned: bool = False,
    ) -> set[int]:
        """Return the ids among `entity_ids` of the items the principal may View, in one query.

        The one place that decides which related items a response shows with their id
        (`_shown_reference`). None and ids out of reach are left out; no ids, no query.

        Args:
            include_binned: Judge items in the recycle bin too, as if they were restored.
        """
        wanted = {entity_id for entity_id in entity_ids if entity_id is not None}
        if not wanted:
            return set()
        return set(
            self.accessible(kind, include_binned=include_binned)
            .filter(pk__in=wanted)
            .values_list("pk", flat=True)
        )

    def mask_of(self, kind: EntityPermissionKind, entity: Model) -> int:
        """Return the principal's actions on `entity`; 0 for an item out of reach.

        Reads the mask a row from `with_actions` already carries, else asks the
        database once. The `entity_permissions_mask` on `entity` is trusted, so it must
        come from this resolver's `with_actions`, never from another principal's.
        """
        annotated_mask = getattr(entity, _MASK_ANNOTATION, None)
        if annotated_mask is not None:
            return annotated_mask
        mask = (
            self.with_actions(kind)
            .filter(pk=entity.pk)
            .values_list(_MASK_ANNOTATION, flat=True)
            .first()
        )
        return mask or 0

    def can(self, kind: EntityPermissionKind, entity: Model, action: Permission) -> bool:
        """Return whether the principal holds `action` on `entity`."""
        return self._holds(self.mask_of(kind, entity), action)

    def passes_resource_type_gate(self, resource_type: str, action: Permission) -> bool:
        """Return whether the principal's role gate for the resource type passes (`EffectivePermissions.can`).

        No query. It does not grant the action on any particular item.
        """
        return self._effective.can(resource_type, action)

    def assert_can(
        self,
        kind: EntityPermissionKind,
        entity_ids: Iterable[int],
        action: Permission,
        *,
        not_found: APIException,
        include_binned: bool = False,
    ) -> None:
        """Require `action` on every one of the items, all or nothing, in one query.

        An id the principal cannot view is answered like one that does not exist, and
        before anything else: then nothing is told about the other items either.

        Args:
            entity_ids: Primary keys as whole numbers or as the digits a request
                carries; a repeated id counts once.
            not_found: What the caller raises for an id that does not exist.
            include_binned: Judge items in the recycle bin too, as if they were restored.

        Raises:
            not_found: An id is missing, out of reach, not viewable by the principal
                or not written as a primary key; the last is refused without a query.
            EntityPermissionDeniedError: Every item is viewable and some lack `action`;
                names the first `NAMED_DENIED_LIMIT` of them, in the order they were
                asked for, and counts the rest.
        """
        requested_ids = _PrimaryKeys(kind.model).read(entity_ids, not_found=not_found)
        viewable_rows = (
            self.accessible(kind, include_binned=include_binned)
            .filter(pk__in=requested_ids)
            .values_list("pk", kind.name_field, _MASK_ANNOTATION)
        )
        viewable = {item.id: item for item in starmap(_ViewableItem, viewable_rows)}
        if len(viewable) != len(requested_ids):
            raise not_found
        lacking = [
            viewable[entity_id]
            for entity_id in requested_ids
            if not self._holds(viewable[entity_id].mask, action)
        ]
        # Decided by the masks alone: an action without a code is refused all the same.
        if lacking:
            raise EntityPermissionDeniedError(
                denied=[
                    entry
                    for item in lacking
                    for entry in _denied_entities(
                        kind, item.id, item.name, int(action) & ~item.mask
                    )
                ]
            )

    # NOTE: public name provisional, waiting for approval.
    def assert_can_on_every(
        self,
        kind: EntityPermissionKind,
        items: QuerySet | Iterable[int],
        action: Permission,
        *,
        refusal: type[EntityPermissionDeniedError] = EntityPermissionDeniedError,
    ) -> None:
        """Require `action` on every one of the items, all or nothing, naming the items the
        caller can view and saying only that others exist.

        Unlike `assert_can`, an item the caller cannot view is told as hidden, not
        answered as missing: the caller reached the items through something else (the
        flows using a trigger or a secret, the collections sharing a document's file,
        what lies inside a folder), not by asking for them. Given ids, it fails closed:
        an id out of reach (of another organization, in the recycle bin, or that does not
        exist) is an item lacking `action`, hidden. Given rows, those of another
        organization are left out: they are not the caller's items.

        One query when every item holds `action`. A refusal names at most
        `NAMED_DENIED_LIMIT` viewable items, by name, and counts the viewable rest in the
        database: one more query, however many items there are. It reads no more names
        than the refusal shows.

        Args:
            items: Rows of `kind.model` without `entity_permissions_mask`, or their
                primary keys.
            refusal: The error raised: `EntityPermissionDeniedError` or a subclass.

        Raises:
            refusal: An item lacks `action`.
        """
        expected = None
        if not isinstance(items, QuerySet):
            wanted = set(items)
            if not wanted:
                return
            items = kind.model._default_manager.filter(pk__in=wanted)
            expected = (None, len(wanted))
        refused = self._refused_items(
            kind,
            self.with_actions(kind, items),
            lacking=~Q(self.holding(action)),
            missing_of=lambda row: int(action) & ~getattr(row, _MASK_ANNOTATION),
            expected=expected,
        )
        if refused is not None:
            raise refusal(
                denied=refused.denied,
                has_hidden_denied_entities=refused.has_hidden_denied_entities,
                more_denied_count=refused.more_denied_count,
            )

    def _refused_items(
        self,
        kind: EntityPermissionKind,
        rows: QuerySet,
        *,
        lacking: Q,
        missing_of: Callable[[Model], int],
        expected: tuple[Q | None, int] | None = None,
        named_elsewhere: Collection[int] = (),
    ) -> RefusedItems | None:
        """Return what a refusal tells about the `lacking` among `rows`, or None when none lacks.

        Read in one query; the named items, if any, are read in a second. The hidden
        refused rows are never counted: the query only says whether there are any.

        Args:
            rows: Rows of `kind.model`, each with `entity_permissions_mask`.
            lacking: The filter for the refused rows.
            missing_of: The refused actions on one named row, as a bit mask.
            expected: (the filter for the rows asked for, None for all of `rows`; how many
                were asked for): those not found among `rows` are refused, as hidden.
            named_elsewhere: Ids of rows the refusal names by other means: never counted
                in `more_denied_count`.
        """
        viewable = Q(self.holding(Permission.READ))
        viewable_lacking = lacking & viewable
        counts = rows.aggregate(
            has_hidden=BoolOr(Value(True), filter=lacking & ~viewable, default=False),
            viewable=Count("pk", filter=viewable_lacking),
            **({"found": Count("pk", filter=expected[0])} if expected else {}),
            **(
                {
                    "named_elsewhere": Count(
                        "pk", filter=viewable_lacking & Q(pk__in=list(named_elsewhere))
                    )
                }
                if named_elsewhere
                else {}
            ),
        )
        any_not_found = expected is not None and counts["found"] != expected[1]
        has_hidden = counts["has_hidden"] or any_not_found
        if not counts["viewable"] and not has_hidden:
            return None
        named = []
        if counts["viewable"]:
            named = list(
                rows.filter(viewable_lacking)
                .order_by(kind.name_field, "pk")
                .only("pk", kind.name_field, *kind._rule_item_fields)[:NAMED_DENIED_LIMIT]
            )
        unnamed_here_but_elsewhere = counts.get("named_elsewhere", 0) - sum(
            row.pk in named_elsewhere for row in named
        )
        return RefusedItems(
            denied=[
                entry
                for row in named
                for entry in _denied_entities(
                    kind, row.pk, getattr(row, kind.name_field), missing_of(row), item=row
                )
            ],
            more_denied_count=counts["viewable"] - len(named) - unnamed_here_but_elsewhere,
            has_hidden_denied_entities=has_hidden,
        )

    def actions_allowed(self, kind: EntityPermissionKind, mask: int) -> list[str]:
        """Return the codes of the kind's own actions held in `mask`, in catalog order."""
        applicable = applicable_actions_for(kind.resource_type)
        return bitmask_to_actions(mask & int(kind.entity_actions), applicable=applicable)

    def file_mask_for_path(self, path: str) -> int:
        """Return the principal's actions at one storage path; see `file_masks_for_paths`."""
        return self.file_masks_for_paths([path])[path]

    def file_masks_for_paths(self, paths: Iterable[str]) -> dict[str, int]:
        """Return the principal's actions at each storage path, stored there or not.

        The rule of the item stored at the path, else the rule of the nearest folder
        above it that has one, else the permissions for new items. A path nothing is stored at,
        such as an upload target, is decided by the folders above it.

        Create is held by folders: whether a file may be created is asked of the
        folder it goes into, and a file path gets Create from the permissions for new items only.

        Raises:
            ValueError: A path starts with "/".
        """
        default_mask = self._default_mask(self._file_kind)
        return {
            path: self._file_rules.mask_for_path(self._org_id, path, default_mask=default_mask)
            for path in paths
        }

    def pass_through_folder_paths(self, parent_path: str) -> set[str]:
        """Return the folders directly in `parent_path` the principal cannot view but must pass.

        Each lies on the way to an item the principal can view, and is to be shown by
        name only. "" is the root; the final "/" of `parent_path` may be left out.
        """
        return self._file_rules.pass_through_folder_paths(
            self._org_id, parent_path, default_mask=self._default_mask(self._file_kind)
        )

    def is_drop_box(self, mask: int) -> bool:
        """Return whether `mask` is Create without View: a folder to upload into, unseen inside.

        Only a folder's mask can say this through a rule; a file never takes a rule's Create.
        """
        return self._holds(mask, Permission.CREATE) and not self._holds(mask, Permission.READ)

    # NOTE: public name provisional, waiting for approval.
    def file_actions_lacking_inside(
        self, needed_by_folder: Mapping[str, tuple[int, int]]
    ) -> dict[str, int]:
        """Return, for each folder, the actions some stored item inside it lacks, as a bit mask.

        Each folder maps to (the actions every file inside it must hold, the actions every
        folder inside it must hold); a folder whose items all hold them maps to 0. Hidden
        items count; a folder is not inside itself. One query, which returns a row only
        when something lacks an action: a large folder whose items all hold them reads
        no row. No folders, no query.

        Raises:
            ValueError: A folder path starts with "/".
        """
        folders = self._folders_needing(needed_by_folder)
        if not folders:
            return {}
        is_folder = Q(item_type=_FOLDER)

        def lacking_of(needed: int) -> F:
            return Value(needed) - F(_MASK_ANNOTATION).bitand(needed)

        aggregates = {}
        for index, (folder, by_files, by_folders) in enumerate(folders.values()):
            inside = folder.holds_q()
            aggregates[f"files_{index}"] = BitOr(
                lacking_of(int(by_files)), filter=inside & ~is_folder, default=0
            )
            aggregates[f"folders_{index}"] = BitOr(
                lacking_of(int(by_folders)), filter=inside & is_folder, default=0
            )
        # Grouped by the organization, which every row shares: one group when something
        # lacks an action, and no row at all when nothing does.
        groups = (
            self._file_rows()
            .filter(self._lacking_inside_q(folders))
            .order_by()
            .values("org_id")
            .annotate(**aggregates)
        )
        lacking = next(iter(groups), None)
        if lacking is None:
            return dict.fromkeys(folders, 0)
        return {
            path: lacking[f"files_{index}"] | lacking[f"folders_{index}"]
            for index, path in enumerate(folders)
        }

    # NOTE: public name provisional, waiting for approval.
    def refused_files(
        self,
        *,
        missing_at: Mapping[str, int],
        needed_inside: Mapping[str, tuple[int, int]],
        named_elsewhere: Collection[int] = (),
    ) -> RefusedItems:
        """Return what a refusal tells about stored files and folders that lack actions.

        The item stored at a path of `missing_at` lacks the actions it maps to; an item
        inside a folder of `needed_inside` lacks what it does not hold of (the actions
        every file inside must hold, the actions every folder inside must hold). Each
        item is told once, however many of the paths reach it; a path of `missing_at`
        with nothing stored at it is told as hidden. Names at most
        `NAMED_DENIED_LIMIT` viewable items, by name; two queries at most.

        Args:
            named_elsewhere: Ids of items the same refusal names by other means. One of
                them left unnamed here is not counted in `more_denied_count` either.

        Raises:
            ValueError: A folder path starts with "/".
        """
        kind = self._file_kind
        folders = self._folders_needing(needed_inside)
        at_paths = Q(path__in=list(missing_at))
        lacking = ([at_paths] if missing_at else []) + (
            [self._lacking_inside_q(folders)] if folders else []
        )
        if not lacking:
            return _NOTHING_REFUSED

        def missing_of(row: Model) -> int:
            missing = missing_at.get(row.path, 0)
            for folder, by_files, by_folders in folders.values():
                needed = by_folders if kind._is_folder(row) else by_files
                if folder.holds(row.path):
                    missing |= int(needed) & ~getattr(row, _MASK_ANNOTATION)
            return missing

        lacking = reduce(or_, lacking)
        # Narrowed in WHERE, not only in the counts' FILTER, so a refusal does not compute
        # the actions of every stored item of the organization. `at_paths` is one of the
        # `lacking` terms, so every row the `found` count looks for is kept.
        refused = self._refused_items(
            kind,
            self._file_rows().filter(lacking),
            lacking=lacking,
            missing_of=missing_of,
            expected=(at_paths, len(missing_at)) if missing_at else None,
            named_elsewhere=named_elsewhere,
        )
        return refused or _NOTHING_REFUSED

    @staticmethod
    def _folders_needing(
        needed_by_folder: Mapping[str, tuple[int, int]],
    ) -> dict[str, tuple[_StoredPath, Permission, Permission]]:
        return {
            path: (_StoredPath.of_folder(path), Permission(by_files), Permission(by_folders))
            for path, (by_files, by_folders) in needed_by_folder.items()
        }

    def _lacking_inside_q(
        self, folders: Mapping[str, tuple[_StoredPath, Permission, Permission]]
    ) -> Q:
        """The filter for the items inside the folders that lack what the folder needs of them."""
        is_folder = Q(item_type=_FOLDER)
        return reduce(
            or_,
            (
                folder.holds_q()
                & (
                    (~is_folder & ~Q(self.holding(by_files)))
                    | (is_folder & ~Q(self.holding(by_folders)))
                )
                for folder, by_files, by_folders in folders.values()
            ),
        )

    def _file_rows(self) -> QuerySet:
        """The organization's stored files and folders, each with the principal's actions,
        from the rules this resolver already read."""
        kind = self._file_kind
        return self._rows_in_scope(kind).annotate(
            **{
                _MASK_ANNOTATION: self._file_rules.mask_expression(
                    default_mask=self._default_mask(kind)
                )
            }
        )

    @cached_property
    def _file_kind(self) -> EntityPermissionKind:
        return kind_for(_FILE_KIND_CODE)

    @cached_property
    def _file_rules(self) -> _RoleFileRules:
        """The principal's own rules on files and folders, read once for this resolver."""
        role = self._effective.role if self._effective.has_entity_rules else None
        return _RoleFileRules(self._file_kind, role)

    def _rows_in_scope(
        self,
        kind: EntityPermissionKind,
        queryset: QuerySet | None = None,
        *,
        include_binned: bool = False,
    ) -> QuerySet:
        if queryset is None:
            manager = kind.model._base_manager if include_binned else kind.model._default_manager
            queryset = manager.all()
        return queryset.filter(kind.org_scope_q(self._org_id))

    def _default_mask(self, kind: EntityPermissionKind) -> int:
        """The principal's actions on an item of the kind that no rule decides."""
        # Create is held for the whole resource type, so it stays next to the kind's
        # own actions. Any other bit is no action of the kind and grants nothing.
        holdable = int(kind.entity_actions | Permission.CREATE)
        if self._effective.is_superadmin:
            return holdable
        return self._effective.default_mask(kind.resource_type) & holdable

    def _viewable_or_among(self, entity_ids: Iterable[int]) -> Q:
        """The filter, on rows from `with_actions`, for the rows the principal can view
        and the rows among `entity_ids` whatever their actions.

        View is read off each row's own mask, so a lookup by id computes the masks of
        the rows it asks for alone. `pk__in=accessible(...)` next to the ids would not:
        an OR keeps Postgres from turning that subquery into a semi-join, and it would
        compute the mask of every item of the organization.
        """
        return Q(self.holding(Permission.READ)) | Q(pk__in=entity_ids)

    @staticmethod
    def _holds(mask: int, action: Permission) -> bool:
        return mask & int(action) == int(action)

    # NOTE: public name provisional, waiting for approval.
    @staticmethod
    def holding(action: Permission) -> Exact:
        """The filter, on rows from `with_actions`, for the rows whose actions hold `action`."""
        return Exact(F(_MASK_ANNOTATION).bitand(int(action)), int(action))


def _shown_reference(entity_id: int | None, name: str | None, *, viewable: bool) -> dict:
    """Render a reference to a related item: its name always, its id only when viewable.

    The one shape of a related item in a response (names of related items are always
    shown); whether it is viewable comes from `EntityPermissionResolver._viewable_ids`
    or from the item's own mask. A site adds its own keys next to these two.
    """
    return {"id": entity_id if viewable else None, "name": name}
