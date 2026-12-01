"""Per-item permissions for a viewset: the rows it serves and the items its actions touch."""

from collections.abc import Iterable, Sequence

from django.db.models import Model
from rest_framework.exceptions import NotFound, ValidationError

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
    that parent.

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

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.entity_permission_root_path is None:
            return self._viewable_items(queryset)
        return queryset.filter(
            **{f"{self.entity_permission_root_path}__in": self._viewable_items().values("pk")}
        )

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
            # A parent the caller cannot view is refused in the words the parent field
            # itself uses for an id that does not exist, so the two cannot be told apart.
            does_not_exist = serializer.fields[parent_field].error_messages["does_not_exist"]
            raise ValidationError({parent_field: [does_not_exist.format(pk_value=parent.pk)]})
        self.check_object_permissions(self.request, item)
