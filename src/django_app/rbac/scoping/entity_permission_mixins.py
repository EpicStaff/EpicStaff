"""Per-item permissions for a viewset: the rows it serves and the items its actions touch."""

from collections.abc import Iterable
from functools import reduce

from rest_framework.exceptions import NotFound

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
    `entity_permission_root_path`: a row follows the item it belongs to.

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
        resolver = self.get_entity_permission_resolver()
        kind = kind_for(self.entity_permission_kind)
        if self.entity_permission_root_path is None:
            return resolver.accessible(kind, queryset=queryset)
        viewable_items = resolver.accessible(kind).values("pk")
        return queryset.filter(**{f"{self.entity_permission_root_path}__in": viewable_items})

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

    def _assert_entity_action_through_parent(self, parent) -> None:
        # The parent is the first step of the root path; the item is at the path's end.
        _, *further_steps = self.entity_permission_root_path.split("__")
        self.check_object_permissions(self.request, reduce(getattr, further_steps, parent))
