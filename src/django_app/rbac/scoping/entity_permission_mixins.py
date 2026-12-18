"""Per-item permissions for a viewset: the rows it serves and the items its actions touch."""

from collections.abc import Iterable, Sequence

from django.core.exceptions import ImproperlyConfigured
from django.db.models import Exists, Model, OuterRef, Q
from rest_framework.exceptions import NotFound
from rest_framework.relations import PrimaryKeyRelatedField

from rbac.access.action_map import _gated_action
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission


class EntityPermissionQuerysetMixin:
    """Serves only the rows the caller may View, by the caller's role and its per-item rules.

    Place it BEFORE the org scoping mixin, so `super().get_queryset()` is already
    narrowed to the active organization. Pair it with `HasOrgPermission`, which then
    requires the request's action on the item behind every `get_object()`.

    A root viewset serves the items themselves and sets `entity_permission_kind` alone;
    each row carries `entity_permissions_mask`, the caller's actions on it. A child
    viewset serves rows that belong to an item (a flow's nodes) and also sets
    `entity_permission_root_path`: a row follows the item it belongs to. The first step
    of that path must be the parent field of the view's `org_filter_path` ("graph" for
    "graph__org_id"): a row created under a parent, or moved to one, is checked through
    that parent. The serializer must name that parent by primary key: the parent field
    then accepts only parents the caller may view, so a hidden parent is refused like a
    missing one, and the parent's Edit is required before saving. A child viewset
    that breaks either rule raises `ImproperlyConfigured` where it is defined. A child
    row with an organization of its own (no `org_filter_path`) is not checked on save
    by the org scoping mixin, so this mixin checks the parent it is created under, or
    moved to, itself.

    An action that reaches rows without `get_object()` asks for the action itself: with
    `check_object_permissions` on a row it has loaded, or with `assert_entity_action`
    on ids.

    Attributes:
        entity_permission_kind: Code of the kind of item (`EntityPermissionKind.code`).
        entity_permission_root_path: ORM path from a served row to its item, e.g.
            "graph" or "session__graph". None on a root viewset.
    """

    entity_permission_kind: str
    entity_permission_root_path: str | None = None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        cls._assert_child_follows_its_parent()

    @classmethod
    def _assert_child_follows_its_parent(cls) -> None:
        """Refuse a child viewset whose writes would be checked on the wrong item.

        Only what the class itself declares is read: a serializer chosen per request
        by `get_serializer_class` is not seen here.

        Raises:
            ImproperlyConfigured: The root path does not start with the parent field
                of `org_filter_path`, or `serializer_class` does not name that parent
                by primary key.
        """
        root_path = cls.entity_permission_root_path
        org_filter_path = getattr(cls, "org_filter_path", None)
        if root_path is None or not org_filter_path:
            return
        parent_field = org_filter_path.partition("__")[0]
        if root_path.split("__")[0] != parent_field:
            raise ImproperlyConfigured(
                f"{cls.__name__}.entity_permission_root_path must start with {parent_field!r}, "
                f"the parent field of its org_filter_path {org_filter_path!r}: a row created "
                "under a parent, or moved to one, is checked through that parent."
            )
        serializer_class = getattr(cls, "serializer_class", None)
        if serializer_class is not None and not cls._names_by_primary_key(
            serializer_class, parent_field
        ):
            # A hidden parent is answered in the words the field has for a primary key
            # that does not exist; a field of another type has no such words.
            raise ImproperlyConfigured(
                f"{cls.__name__} reads its parent {parent_field!r} through "
                f"{serializer_class.__name__}, which must name it by primary key "
                "(a PrimaryKeyRelatedField)."
            )

    @staticmethod
    def _names_by_primary_key(serializer_class, field_name: str) -> bool:
        declared = serializer_class._declared_fields.get(field_name)
        if declared is not None:
            return isinstance(declared, PrimaryKeyRelatedField)
        # A model serializer builds the fields it does not declare, relations as this type.
        built_as = getattr(serializer_class, "serializer_related_field", PrimaryKeyRelatedField)
        return issubclass(built_as, PrimaryKeyRelatedField)

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.entity_permission_root_path is None:
            return self._viewable_items(queryset)
        return queryset.filter(
            **{f"{self.entity_permission_root_path}__in": self._viewable_items().values("pk")}
        )

    def get_serializer(self, *args, **kwargs):
        serializer = super().get_serializer(*args, **kwargs)
        self._narrow_parent_field(serializer)
        return serializer

    def perform_create(self, serializer):
        self._assert_on_own_parent(serializer)
        super().perform_create(serializer)

    def perform_update(self, serializer):
        # The lookup already checked the current parent; a parent moved to is checked here.
        self._assert_on_own_parent(serializer)
        super().perform_update(serializer)

    def _assert_on_own_parent(self, serializer) -> None:
        """Require the request's action through the parent a child row names, when the org
        scoping mixin does not: a child with an organization of its own."""
        if self.entity_permission_root_path is None or getattr(self, "org_filter_path", None):
            return
        parent_field = self.entity_permission_root_path.split("__")[0]
        if parent_field in serializer.validated_data:
            self._assert_entity_action_through_parent(serializer, parent_field)

    def _narrow_parent_field(self, serializer) -> None:
        """Let the parent field of a child view accept only parents of items the caller may View.

        A parent the caller cannot view is then refused by the field itself, before any
        validator or write check runs, in the field's own words for an id that does not
        exist: the same key and message as a missing or foreign parent. Only narrows a
        writable parent field; one subquery, run by the field's own lookup.
        """
        # The OpenAPI schema is built without a request, so there is no caller to narrow for.
        if self.entity_permission_root_path is None or getattr(self, "swagger_fake_view", False):
            return
        # The parent is the first step of the root path; the item is at the path's end.
        parent_field, *further_steps = self.entity_permission_root_path.split("__")
        fields = getattr(serializer, "child", serializer).fields
        field = fields.get(parent_field)
        if field is None or field.read_only or getattr(field, "queryset", None) is None:
            return
        item_lookup = "__".join([*further_steps, "in"]) if further_steps else "pk__in"
        field.queryset = field.queryset.filter(**{item_lookup: self._viewable_items().values("pk")})

    def get_entity_permission_resolver(self) -> EntityPermissionResolver:
        """Return what the caller may do on single items of the active organization."""
        return EntityPermissionResolver.for_request(self.request)

    def assert_entity_action(self, entity_ids: Iterable[int | str], action: Permission) -> None:
        """Require `action` on every one of the view's items, all or nothing.

        For an action that takes item ids and never calls `get_object()`.

        Args:
            entity_ids: Primary keys of items of the view's kind, as a request carries them.

        Raises:
            NotFound: An id is missing, in another organization or not viewable by the
                caller; one answer for all three.
            EntityPermissionDeniedError: Every item is viewable and some lack `action`.
        """
        self.get_entity_permission_resolver().assert_can(
            kind_for(self.entity_permission_kind), entity_ids, action, not_found=NotFound()
        )

    def _viewable_items(self, queryset=None):
        """The items the caller may View, each carrying the caller's actions on it."""
        return self.get_entity_permission_resolver().accessible(
            kind_for(self.entity_permission_kind), queryset=queryset
        )

    def _entity_permission_item_of(self, row: Model) -> Model | None:
        """Return the item that decides access to `row`; None when the caller cannot view it.

        Asked by `HasOrgPermission`. An item of the view's kind decides for itself and
        is returned as it is, with whatever actions it carries. Any other row is one
        this view serves: its item is at the end of `entity_permission_root_path`.
        """
        if isinstance(row, kind_for(self.entity_permission_kind).model):
            return row
        return self._viewable_item_reached_from(row, self.entity_permission_root_path.split("__"))

    def _viewable_item_reached_from(self, start: Model, steps: Sequence[str]) -> Model | None:
        """Read the item `steps` away from `start`, with the caller's actions on it.

        The one place that walks the root path. None when a link on the way is empty,
        or when the item is not one the caller may View: both answer as a missing item.
        """
        holder = start
        for link in steps[:-1]:
            holder = getattr(holder, link)
            if holder is None:
                return None
        # With no step left `start` is the item. Else its id is read off the last link,
        # so the item is loaded once, together with the caller's actions.
        item_id = getattr(holder, holder._meta.get_field(steps[-1]).attname) if steps else holder.pk
        return self._viewable_items().filter(pk=item_id).first()

    def _assert_entity_action_through_parent(self, serializer, parent_field: str) -> None:
        parent = serializer.validated_data[parent_field]
        # The parent is the first step of the root path; the item is at the path's end.
        _, *further_steps = self.entity_permission_root_path.split("__")
        item = self._viewable_item_reached_from(parent, further_steps)
        if item is None:
            # The parent field accepts only parents of viewable items
            # (`_narrow_parent_field`), so this is a rule changed since validation.
            raise NotFound()
        self.check_object_permissions(self.request, item)


# NOTE: private until its public name is approved; the surface and voice channel
# viewsets use it.
class _OptionalOwnerEntityPermissionMixin:
    """Serves rows of their own resource type that may belong to an item: such a row follows
    its item, one without an item is decided by the resource-type check alone.

    Reading a row of an item needs View on that item, any write Edit; a row of an item the
    caller cannot view answers like a missing one, in the recycle bin too, whether the item
    is binned or not. Restoring a row writes it back, so it needs Edit on its item.

    Place it before the org scoping mixin and `RecycleBinActionsMixin`. Not a view of
    `EntityPermissionQuerysetMixin`: those always have an item, these rows may have none.

    Attributes:
        owner_kind: Code of the kind of the item (`EntityPermissionKind.code`).
        owner_path: ORM path from a served row to its item, e.g. "owner_agent".
    """

    owner_kind: str
    owner_path: str

    def get_queryset(self):
        return super().get_queryset().filter(self._unowned_or_of_viewable_owner())

    def check_object_permissions(self, request, obj):
        super().check_object_permissions(request, obj)
        owner_id = _item_id_of(obj, self.owner_path)
        if owner_id is not None:
            reads = _gated_action(self) == Permission.READ
            self._assert_on_owners([owner_id], Permission.READ if reads else Permission.UPDATE)

    def _binned(self):
        return super()._binned().filter(self._unowned_or_of_viewable_owner(include_binned=True))

    def _assert_may_restore(self, roots) -> None:
        super()._assert_may_restore(roots)
        owner_ids = {_item_id_of(row, self.owner_path) for row in roots} - {None}
        if owner_ids:
            # An owner in the bin is judged as if it were restored, as the bin list judges
            # View: the row comes back without it (shared), still only by its Edit.
            self._assert_on_owners(owner_ids, Permission.UPDATE, include_binned=True)

    def _owner_resolver(self) -> EntityPermissionResolver:
        return EntityPermissionResolver.for_request(self.request)

    def _unowned_or_of_viewable_owner(self, *, include_binned: bool = False) -> Q:
        return _unowned_or_of_viewable_owner(
            self._owner_resolver(), self.owner_kind, self.owner_path, include_binned=include_binned
        )

    def _assert_on_owners(
        self, owner_ids: Iterable[int], action: Permission, *, include_binned: bool = False
    ) -> None:
        """Require `action` on every one of the items, all or nothing; a hidden one is a 404."""
        self._owner_resolver().assert_can(
            kind_for(self.owner_kind),
            owner_ids,
            action,
            not_found=NotFound(),
            include_binned=include_binned,
        )


def _item_id_of(row: Model, path: str) -> int | None:
    """The id of the item `row` follows along `path`, without loading what it points at.

    Read off the row's first link: every step of `path` after the first must be a link
    whose primary key is the next row's (a realtime part's primary key is its agent).
    None for a row without an item.
    """
    link = row._meta.get_field(path.split("__")[0])
    return getattr(row, link.attname)


def _unowned_or_of_viewable_owner(
    resolver: EntityPermissionResolver,
    owner_kind: str,
    owner_path: str,
    *,
    include_binned: bool = False,
) -> Q:
    """The filter for rows without an item, or of an item the principal may View.

    `owner_path` leads from a row to its item ("owner_agent"); an empty first link is a
    row without an item. Every step after the first is a link whose primary key is the
    next row's, so the first link holds the item's id.

    One subquery, asked about the row's own item: a lookup by id computes that item's
    actions alone. `owner__in=<the viewable items>` would not: next to the OR it is no
    semi-join, so it computed the actions on every item of the organization.
    """
    viewable = resolver.accessible(kind_for(owner_kind), include_binned=include_binned)
    link = owner_path.split("__")[0]
    return Q(**{f"{link}__isnull": True}) | Exists(viewable.filter(pk=OuterRef(link)))
