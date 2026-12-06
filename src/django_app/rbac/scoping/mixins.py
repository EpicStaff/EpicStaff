from django.core.exceptions import ImproperlyConfigured
from django.db.models import F, Model, Q
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated

from rbac.access.asserts import assert_org_permission
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.gates import DenyApiKeyAuth, IsSuperadmin
from rbac.access.org_context import OrgContextService, cache_active_org_id
from rbac.authorship import resolve_author
from rbac.exceptions import BuiltInModelImmutableError
from rbac.models.enums import Permission

# The id of the item that decides access to a row, read with the row in one query.
_ITEM_ID_ANNOTATION = "entity_permission_item_id"


def _kind_at(model: type[Model], path: str) -> EntityPermissionKind:
    """Return the kind of the item `path` leads to from `model`; "" is a row of `model` itself.

    Raises:
        ImproperlyConfigured: The item is not of a kind with per-item rules.
    """
    for step in filter(None, path.split("__")):
        model = model._meta.get_field(step).related_model
    kind = kind_for_model(model)
    if kind is None:
        raise ImproperlyConfigured(
            f"{model.__name__} takes no per-item rules, so no entity_action can be asked of it."
        )
    return kind


class OrgScopedResolverMixin:
    """Resolves and caches the active org id for the request.

    The shared base for every org-aware viewset mixin below, and the public
    primitive to inherit directly when a viewset scopes its queryset in a way
    the standard mixins don't cover (see OrgScopedQuerysetMixin).

    Relies on IsAuthenticated running first (request.user is authenticated).
    Pairs with HasOrgPermission, which uses the same OrgContextService.
    """

    _org_context = OrgContextService()
    # Read by the OpenAPI schema. Declared here so an action that never reads the active
    # org can opt out with `@action(uses_organization_context=False)`: DRF accepts only
    # action kwargs naming an existing class attribute. This True shadows a False on any
    # base listed after this mixin, so a view opts out on itself, not through such a base.
    uses_organization_context = True

    def get_active_org_id(self) -> int:
        if not hasattr(self.request, "_rbac_active_org_id"):
            cache_active_org_id(
                self.request,
                self._org_context.resolve(request=self.request, view_kwargs=self.kwargs),
            )
        return self.request._rbac_active_org_id


class OrgScopedViewSetMixin(OrgScopedResolverMixin):
    """For top-level resources that own an `org` FK directly.

    Place FIRST in the ViewSet's base list so get_queryset/perform_create
    wrap the concrete ViewSet base.
    """

    def get_queryset(self):
        return super().get_queryset().filter(org_id=self.get_active_org_id())

    def perform_create(self, serializer):
        serializer.save(
            org_id=self.get_active_org_id(), created_by=resolve_author(self.request.user)
        )


class OrgScopedChildViewSetMixin(OrgScopedResolverMixin):
    """For child resources scoped transitively through a parent FK.

    Set `org_filter_path` to the ORM lookup that reaches the owning org,
    e.g. "graph__org_id", "crew__org_id", "agent__org_id". Does not stamp
    org on create (children have no org column; the parent FK carries it).
    """

    org_filter_path: str = None

    def get_queryset(self):
        if not self.org_filter_path:
            raise NotImplementedError(f"{self.__class__.__name__} must set org_filter_path.")
        return super().get_queryset().filter(**{self.org_filter_path: self.get_active_org_id()})

    def perform_create(self, serializer):
        # A child may only be created under a parent that lives in the active
        # org — otherwise a caller could attach a child to another org's parent.
        self._assert_parent_in_active_org(serializer)
        serializer.save()

    def perform_update(self, serializer):
        # Same rule on update: a PATCH/PUT that rewrites the parent FK must not
        # re-attach the child to another org's parent. Runs here, so a viewset
        # does not depend on its serializer field being org-scoped.
        self._assert_parent_in_active_org(serializer)
        super().perform_update(serializer)

    def _assert_parent_in_active_org(self, serializer):
        if not self.org_filter_path:
            return
        parent_field, _, org_lookup = self.org_filter_path.partition("__")
        parent = serializer.validated_data.get(parent_field)
        if parent is None:
            return
        org_id = parent
        for attr in org_lookup.split("__"):
            org_id = getattr(org_id, attr, None)
            if org_id is None:
                break
        if org_id != self.get_active_org_id():
            raise NotFound()
        self._assert_entity_action_through_parent(serializer, parent_field)

    def _assert_entity_action_through_parent(self, serializer, parent_field: str) -> None:
        """Hook for per-item permissions; nothing is required of the parent here.

        `EntityPermissionQuerysetMixin` requires the request's action on the item the
        validated parent is, or belongs to: no `get_object()` runs for a row that does
        not exist yet, or for the parent a row is moved to.
        """


class OrgScopedHybridViewSetMixin(OrgScopedResolverMixin):
    """For top-level resources that are EITHER shared built-ins (org IS NULL,
    visible to every org) OR an org's own custom rows.

    Declare `global_visibility_q` — a Q matching the built-in subset
    (e.g. Q(is_custom=False) for models, Q(built_in=True) for tools) — and
    `custom_create_values` — the field values that force a newly-created row
    OUT of that built-in subset (e.g. {"is_custom": True} for models,
    {"built_in": False} for tools). Without the latter, a created row could
    default into the global subset and leak across orgs. Place FIRST in the
    ViewSet's base list. `org` stays nullable (no NOT NULL flip): built-ins
    keep org=NULL.
    """

    global_visibility_q: Q = None
    custom_create_values: dict = None

    def get_queryset(self):
        if self.global_visibility_q is None:
            raise NotImplementedError(f"{self.__class__.__name__} must set global_visibility_q.")
        return (
            super()
            .get_queryset()
            .filter(self.global_visibility_q | Q(org_id=self.get_active_org_id()))
        )

    def perform_create(self, serializer):
        # A row created via the org API is, by definition, that org's custom row:
        # stamp the org and force it out of the shared/built-in subset.
        if self.custom_create_values is None:
            raise NotImplementedError(f"{self.__class__.__name__} must set custom_create_values.")
        serializer.save(
            org_id=self.get_active_org_id(),
            created_by=resolve_author(self.request.user),
            **self.custom_create_values,
        )


class BuiltInWriteProtectedMixin:
    """Blocks updates and deletes on shared built-in rows (org IS NULL) of a hybrid registry."""

    def _assert_not_built_in(self, instance) -> None:
        if instance.org_id is None:
            raise BuiltInModelImmutableError()

    def perform_update(self, serializer):
        self._assert_not_built_in(serializer.instance)
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        self._assert_not_built_in(instance)
        super().perform_destroy(instance)


class OrgScopedQuerysetMixin(OrgScopedResolverMixin):
    """For resources whose org scope does not fit the standard mixins above.

    Implement `get_org_scope_q(org_id) -> Q` to return the filter expression.
    Use this when a resource is reachable through several different parents, or
    when its visibility is inherited from a hybrid (built-in/custom) parent.

    Set `scope_distinct = True` when the scope Q spans reverse or multi-valued
    joins that can duplicate rows. Does not stamp org on create (override
    perform_create if the resource owns an org column).
    """

    scope_distinct: bool = False

    def get_org_scope_q(self, org_id: int) -> Q:
        raise NotImplementedError(f"{self.__class__.__name__} must implement get_org_scope_q().")

    def get_queryset(self):
        queryset = super().get_queryset().filter(self.get_org_scope_q(self.get_active_org_id()))
        return queryset.distinct() if self.scope_distinct else queryset


class OrgScopedServiceViewSetMixin(OrgScopedResolverMixin):
    """For views that delegate to services using raw ids and so cannot rely on
    get_object()/get_queryset scoping (common in the knowledge endpoints).

    Provides one helper to fetch a target row scoped to the active org, raising
    404 on a missing or cross-org id (no existence leak, D1). The `org_path` is
    the ORM lookup from `model` to the org id — the same vocabulary as
    OrgScopedChildViewSetMixin.org_filter_path (default "org_id" for an
    org-owning model; e.g. "base_rag_type__source_collection__org_id" for a
    knowledge child).

    Works on both ViewSets and plain APIViews (only needs request + kwargs).
    A lookup with `entity_action` checks the verb itself, for the resource type and
    then on the item. A lookup without one needs a verb gate beside it:
    HasOrgPermission (ViewSets) or assert_org_permission (APIViews).
    """

    def get_in_active_org_or_404(
        self,
        model,
        pk,
        org_path: str = "org_id",
        *,
        entity_action: Permission | None = None,
        **filters,
    ):
        """Return the row of the active org, or raise 404.

        Args:
            org_path: ORM lookup from `model` to the org id. Its steps before the org
                id lead to the item that decides access to the row ("org_id": the row
                itself; "base_rag_type__source_collection__org_id": the collection).
            entity_action: When given, the caller must first hold this action on the
                item's resource type, before any row is read; then the item must be
                one the caller may View and holds this action on. The item must be of
                a kind with per-item rules.

        Raises:
            PermissionDenied: The caller holds `entity_action` on no item of the
                resource type; the same answer for every id.
            NotFound: The row is missing, of another org, or its item is one the
                caller cannot View; one answer for all three.
            EntityPermissionDeniedError: The caller may View the item but lacks
                `entity_action` on it.
        """
        org_id = self.get_active_org_id()
        rows = model.objects.filter(pk=pk, **{org_path: org_id}, **filters)
        if entity_action is None:
            obj = rows.first()
            if obj is None:
                raise NotFound()
            return obj
        item_path = org_path.removesuffix("org_id").removesuffix("__")
        kind = _kind_at(model, item_path)
        # The type gate comes first, as HasOrgPermission's does for a viewset: a caller
        # without the action anywhere is told so for every id, existing or not.
        assert_org_permission(self.request.user, org_id, kind.resource_type, entity_action)
        obj = rows.annotate(**{_ITEM_ID_ANNOTATION: F(item_path or "pk")}).first()
        if obj is None:
            raise NotFound()
        EntityPermissionResolver.for_request(self.request).assert_can(
            kind, [getattr(obj, _ITEM_ID_ANNOTATION)], entity_action, not_found=NotFound()
        )
        return obj


class SuperadminWriteMixin:
    """Global-readable resources writable only from a superadmin session
    (registry / catalog).

    Reads (safe actions) require only IsAuthenticated, so API keys and plugin
    service accounts may read. Writes (create/update/partial_update/destroy +
    any custom action listed in `superadmin_write_actions`) are session-only
    (JWT) and require IsSuperadmin: a global row reaches every organization,
    so neither the system key nor a superadmin's own org-bound key may change
    it. DenyApiKeyAuth runs before IsSuperadmin so a key gets the "use a
    session" message rather than a superadmin 403. Does NOT org-scope — these
    rows are global.
    """

    superadmin_write_actions = frozenset({"create", "update", "partial_update", "destroy"})

    def get_permissions(self):
        if getattr(self, "action", None) in self.superadmin_write_actions:
            return [IsAuthenticated(), DenyApiKeyAuth(), IsSuperadmin()]
        return [IsAuthenticated()]
