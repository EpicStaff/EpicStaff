from django.core.exceptions import ImproperlyConfigured
from rest_framework.exceptions import NotFound
from rest_framework.permissions import SAFE_METHODS, BasePermission

from rbac.access.action_map import DEFAULT_ACTION_MAP
from rbac.access.cross_org_resolver import (
    CrossOrgPermissionResolver,
)
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.errors import EntityPermissionDeniedError, _denied_entities
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.org_context import OrgContextService, cache_active_org_id
from rbac.access.principals import is_plugin_credential
from rbac.access.resolver import PermissionResolver
from rbac.authorship import resolve_author
from rbac.models import ApiKey
from rbac.models.enums import Permission
from rbac.scoping.entity_permission_mixins import EntityPermissionQuerysetMixin


class IsSuperadmin(BasePermission):
    """Allows access only to authenticated users with `is_superadmin=True`.

    Pair with `IsAuthenticated` so anonymous callers get 401. Used on
    endpoints that are architecturally superadmin-only (org CRUD,
    grant/revoke superadmin, reset-user) — these stay separate from
    HasOrgPermission.
    """

    message = "Superadmin privileges are required for this action."

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        return bool(user and user.is_authenticated and getattr(user, "is_superadmin", False))


class BaseRbacPermission(BasePermission):
    """Shared skeleton for RBAC verb gates (Template Method).

    Handles the parts every gate does the same way — the
    `rbac_resource_type` config guard, the superadmin bypass, and
    resolving the required action from the view's action map
    (`rbac_action_map` first, `DEFAULT_ACTION_MAP` second). Subclasses
    implement the single varying step, `_authorize`: a single-org check
    (`HasOrgPermission`) vs a cross-org "anywhere" check
    (`HasResourcePermissionAnywhere`).

    Missing `rbac_resource_type` raises ImproperlyConfigured so
    integration mistakes surface immediately.

    Order: must run AFTER `IsAuthenticated` in `permission_classes` —
    assumes `request.user.is_authenticated` and reads
    `request.user.is_superadmin`.
    """

    def has_permission(self, request, view):
        resource_type = getattr(view, "rbac_resource_type", None)
        if resource_type is None:
            raise ImproperlyConfigured(
                f"{view.__class__.__name__} uses {self.__class__.__name__} but did "
                "not declare rbac_resource_type."
            )

        # Superadmin bypass — short-circuit before doing any DB work.
        if getattr(request.user, "is_superadmin", False):
            return True

        # An action neither map names is denied.
        required = self._required_action(view)
        if required is None:
            return False

        return self._authorize(
            request=request, view=view, resource_type=resource_type, required=required
        )

    @staticmethod
    def _required_action(view) -> Permission | None:
        """The action the view's current DRF action needs: per-view map > default map > None."""
        action_map = getattr(view, "rbac_action_map", None) or DEFAULT_ACTION_MAP
        action_name = getattr(view, "action", None)
        return action_map.get(action_name) if action_name else None

    def _authorize(self, request, view, resource_type, required) -> bool:
        """Return True iff the caller is authorized for `required` on
        `resource_type`. The one step that differs per gate."""
        raise NotImplementedError


class HasOrgPermission(BaseRbacPermission):
    """Single-org RBAC gate.

    Authorizes `required` against the caller's permissions in the
    request's **active org**, resolved from the URL kwarg `org_id` or the
    `X-Organization-Id` header (via OrgContextService).

    A view that names an `entity_permission_kind` (see `EntityPermissionQuerysetMixin`)
    is authorized twice: here for the resource type, then per item in
    `has_object_permission`, for every object the view looks up.
    """

    _org_context = OrgContextService()
    _resolver = PermissionResolver()

    def _authorize(self, request, view, resource_type, required) -> bool:
        # Cached under the key the scoping mixins and serializer fields read, so the
        # view does not run the membership query a second time.
        if not hasattr(request, "_rbac_active_org_id"):
            cache_active_org_id(
                request, self._org_context.resolve(request=request, view_kwargs=view.kwargs)
            )
        org_id = request._rbac_active_org_id
        effective = self._resolver.resolve(user=request.user, org_id=org_id)
        # Same key `resolve_request_permissions` reads, for serializers behind this gate.
        request._rbac_effective_permissions = effective

        if not self._holds_on_type(effective, view, resource_type, required):
            resource_str = resource_type if isinstance(resource_type, str) else resource_type.value
            # Name the missing permission, not the DRF action (`usage`, `partial_update`).
            # `can` passes on any bit of `required`, so a combined requirement reads as alternatives.
            verbs = " or ".join(permission.name.lower() for permission in required)
            self.message = f"You do not have permission to {verbs} {resource_str}."
            return False
        return True

    def _holds_on_type(
        self, effective: EffectivePermissions, view, resource_type, required: Permission
    ) -> bool:
        """Whether the resource-type gate passes; like `can`, on any bit of `required`."""
        kind = self._entity_permission_kind_of(view)
        if kind is None:
            return effective.can(resource_type, required)
        # An action that is not the kind's own (Create) is held for the whole type. No
        # rule on an item gives it, so the computed mask is not trusted to hold it.
        held_per_item = required & kind.entity_actions
        held_for_the_type = required & ~kind.entity_actions
        return bool(
            (held_per_item and effective.can(resource_type, held_per_item))
            or (held_for_the_type and effective.can_by_default(resource_type, held_for_the_type))
        )

    def has_object_permission(self, request, view, obj) -> bool:
        """Require the request's action on the item `obj` is, or belongs to.

        Only for a view that names an `entity_permission_kind`, which is a view of
        `EntityPermissionQuerysetMixin`; any other view passes, as it always did. An
        item that mixin served carries the caller's actions, so checking it costs no
        query; any other object costs one.

        Raises:
            NotFound: The caller cannot view the item.
            EntityPermissionDeniedError: The caller can view the item and lacks the action.
        """
        kind = self._entity_permission_kind_of(view)
        required = self._required_action(view)
        # No required action: only a superadmin gets here, on an action the map leaves out.
        if kind is None or required is None:
            return True
        resolver = EntityPermissionResolver.for_request(request)
        # The view knows which item an object it serves belongs to.
        item = view._entity_permission_item_of(obj)
        held = resolver.mask_of(kind, item) if item is not None else 0
        if not held & Permission.READ:
            raise NotFound()
        # An action that is not the kind's own (Create) is not asked of a single item.
        missing = int(required & kind.entity_actions) & ~held
        # Decided by the masks alone: an action without a code is refused all the same.
        if missing:
            name = getattr(item, kind.name_field)
            raise EntityPermissionDeniedError(denied=_denied_entities(kind, item.pk, name, missing))
        return True

    @staticmethod
    def _entity_permission_kind_of(view) -> EntityPermissionKind | None:
        """Return the kind of item the view checks access on; None for a view that names none.

        Raises:
            ImproperlyConfigured: The view names a kind without being a view of
                `EntityPermissionQuerysetMixin`, which serves its items and says which
                item a row belongs to.
        """
        kind_code = getattr(view, "entity_permission_kind", None)
        if kind_code is None:
            return None
        if not isinstance(view, EntityPermissionQuerysetMixin):
            raise ImproperlyConfigured(
                f"{view.__class__.__name__} sets entity_permission_kind {kind_code!r} but is "
                "not a view of EntityPermissionQuerysetMixin."
            )
        return kind_for(kind_code)


class IsSystemApiKeyAuthenticated(BasePermission):
    """Allows only requests authenticated via a `key_type=SYSTEM` ApiKey.

    For internal-service lookup endpoints that intentionally bypass
    org-context scoping, where the token itself is the only authorization
    check performed (e.g. `RealtimeChannelViewSet.lookup_by_token`, restricted
    to the trusted `realtime` service). Pair it alone in
    `permission_classes` (no `IsAuthenticated`/`HasOrgPermission`), so a
    regular JWT session cannot use these org-bypass paths.

    A `key_type=USER` key is rejected on purpose. Any org member can
    self-issue one via `POST /api/profile/api-keys/`, and this class runs
    before, and instead of, any org check — admitting "any API key" here would
    let a low-privilege user in one org read another org's data. There is
    deliberately no "any API key" variant of this gate.
    """

    message = "This endpoint requires system API key authentication."

    def has_permission(self, request, view) -> bool:
        return isinstance(request.auth, ApiKey) and request.auth.key_type == ApiKey.KeyType.SYSTEM


class DenyPluginCredential(BasePermission):
    """Blocks plugin credentials on person-only surfaces.

    For endpoints that act for a person and that no resource type governs,
    so a plugin's declared access could not cap them (personal presets,
    favorites, the flow assistant, realtime sessions, outgoing mail). People
    and API keys pass untouched. Pair AFTER IsAuthenticated.
    """

    message = "Plugin service accounts cannot use this endpoint."

    def has_permission(self, request, view):
        return not is_plugin_credential(request)


class IsPerson(BasePermission):
    """Allows only a persisted `User`: a person, or a USER API key acting as its owner.

    For a request that must act as a persisted person, such as one that writes a row
    keyed to `request.user`. The system API key's principal is not a `User`, yet it
    passes `IsAuthenticated`, the superadmin bypass of `HasOrgPermission` and
    `DenyPluginCredential`; without this gate such a request fails on the write
    instead of being refused. A plugin principal, even one acting for a person, is
    refused too. Pair AFTER IsAuthenticated, and after `DenyPluginCredential` so a
    plugin keeps that gate's message.
    """

    message = "Only a person can use this endpoint. Authenticate as a user or with a user API key."

    def has_permission(self, request, view):
        return resolve_author(request.user) is not None


class DenyPersonalAndSystemApiKeys(BasePermission):
    """Blocks USER and SYSTEM API keys; people and plugin credentials pass.

    For an endpoint a plugin's declared access may open while personal and
    system keys stay out (Secrets). Pair AFTER IsAuthenticated.
    """

    message = "API keys cannot be used on this endpoint. Authenticate with a user session (JWT)."

    def has_permission(self, request, view):
        return not isinstance(request.auth, ApiKey)


class DenyApiKeyAuth(BasePermission):
    """Blocks every credential but a user session: API keys and plugin credentials.

    For JWT-only endpoints: key management (a possibly leaked credential
    must not mint or destroy credentials) and destructive account
    operations (reset-user, admin password reset, purges). Pair AFTER IsAuthenticated.
    """

    message = DenyPersonalAndSystemApiKeys.message

    def has_permission(self, request, view):
        if is_plugin_credential(request):
            self.message = DenyPluginCredential.message
            return False
        return not isinstance(request.auth, ApiKey)


class RestrictApiKeyToUserKeyReads(BasePermission):
    """Admin-surface gate: an API key may only read, and only as a USER key.

    JWT callers pass untouched. An API-key caller passes only on a safe
    method with a `key_type=USER` key, so an MCP-style tool can still list
    roles with its owner's permissions. Every write is JWT-only: a leaked
    credential must not be able to rewrite governance. The SYSTEM key is
    rejected on reads too — its principal is superadmin-equivalent, so
    letting it in would hand every cross-org row to whoever holds
    `DJANGO_API_KEY`. Any key type other than USER is rejected, so a new
    type is denied until someone decides otherwise. A plugin credential is
    rejected outright. Safe in any position: a user session (or an
    anonymous request) always passes.
    """

    write_message = (
        "API keys cannot be used to change organizations, users, roles, memberships or API keys. "
        "Authenticate with a user session (JWT)."
    )
    non_user_key_message = (
        "The system API key cannot be used on the admin surface. "
        "Authenticate with a user session (JWT)."
    )
    plugin_credential_message = "Plugin service accounts cannot use the admin surface."

    def has_permission(self, request, view):
        if is_plugin_credential(request):
            self.message = self.plugin_credential_message
            return False
        key = request.auth
        if not isinstance(key, ApiKey):
            return True
        if key.key_type != ApiKey.KeyType.USER:
            self.message = self.non_user_key_message
            return False
        if request.method not in SAFE_METHODS:
            self.message = self.write_message
            return False
        return True


class HasResourcePermissionAnywhere(BaseRbacPermission):
    """Cross-org door gate.

    Passes if the caller holds the required action on
    `view.rbac_resource_type` in AT LEAST ONE org. This is a coarse
    pre-filter — precise per-org authorization (specific target org +
    ceiling) is enforced in the service layer.
    """

    _resolver = CrossOrgPermissionResolver()

    def _authorize(self, request, view, resource_type, required) -> bool:
        scopes = self._resolver.resolve_all_cached(request)
        return any(scope.effective.can(resource_type, required) for scope in scopes)
