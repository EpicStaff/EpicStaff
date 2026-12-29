from rest_framework.exceptions import APIException, PermissionDenied

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.resolver import PermissionResolver
from rbac.exceptions import OrgMembershipRequiredError, PermissionEscalationError
from rbac.models.enums import Permission

_resolver = PermissionResolver()


def assert_org_permission(
    user, org_id: int, resource_type, action: Permission
) -> EffectivePermissions:
    """Assert `user` has `action` on `resource_type` within `org_id`.

    Returns the permissions it read, so the further checks of the same step read
    them once.

    For non-ViewSet surfaces (plain APIViews) that have no DRF `action` and so
    cannot use HasOrgPermission. Resolve the active org first (e.g. via
    OrgContextService) and pass its id here. Superadmin bypasses (handled in
    PermissionResolver). When the org comes from a row fetched by a raw id,
    use `assert_row_org_permission` instead.

    Raises:
        OrgMembershipRequiredError (403): caller is not a member of the org.
        OrgDeactivatedError (403): caller is a member of the org and it is inactive.
        PermissionDenied (403): the caller's role lacks `action` on
            `resource_type`.
    """
    effective = _resolver.resolve(user=user, org_id=org_id)
    if not effective.can(resource_type, action):
        raise PermissionDenied("You do not have permission to perform this action.")
    return effective


def assert_org_member(
    user,
    org_id: int,
    *,
    not_found: APIException,
    api_key_org_id: int | None,
) -> EffectivePermissions:
    """Assert `user` is an active member of `org_id`, and return their effective permissions.

    For surfaces that need membership but no verb, or that check the verb themselves
    afterwards. A caller outside the org gets `not_found`, so a foreign org is
    indistinguishable from a missing one. Superadmin bypasses (handled in
    PermissionResolver).

    Args:
        api_key_org_id: The org of the caller's USER API key, or None for any other
            credential. Required, so no caller can forget it. A key acts only in its
            own org, so any other org is `not_found` even for a member or a superadmin.

    Raises:
        not_found: caller is not a member of `org_id` (or the org is inactive).
    """
    if api_key_org_id is not None and org_id != api_key_org_id:
        raise not_found
    try:
        return _resolver.resolve(user=user, org_id=org_id)
    except OrgMembershipRequiredError:
        raise not_found from None


def assert_row_org_permission(
    user,
    owner_org_id: int,
    resource_type,
    action: Permission,
    *,
    not_found: APIException,
    api_key_org_id: int | None,
) -> None:
    """Assert `user` has `action` on `resource_type` over a row owned by `owner_org_id`.

    For APIViews that fetch a row by a raw id and only then learn its org. A caller
    outside that org gets `not_found` -- pass the exception the view raises for a
    missing id, so a foreign id is indistinguishable from a missing one. A member of
    the owning org whose role lacks `action` still gets 403: the row is in their own
    org, so its existence is no secret. Superadmin bypasses (handled in
    PermissionResolver).

    Args:
        api_key_org_id: The org of the caller's USER API key, or None for any other
            credential. Required, so no caller can forget it. A key acts only in its
            own org, so a row of any other org is `not_found` even for a member or a
            superadmin.

    Raises:
        not_found: caller is not a member of `owner_org_id` (or the org is inactive).
        PermissionDenied (403): the caller's role lacks `action` on `resource_type`.
    """
    _assert_on_row_type(
        assert_org_member(user, owner_org_id, not_found=not_found, api_key_org_id=api_key_org_id),
        resource_type,
        action,
    )


# NOTE: private until its public name is approved; the session, run and flow assistant
# paths that load a flow by a raw id all ask it.
def _assert_row_entity_action(
    user,
    kind: EntityPermissionKind,
    entity_id: int | None,
    owner_org_id: int | None,
    action: Permission,
    *,
    not_found: APIException,
    api_key_org_id: int | None,
) -> None:
    """Assert `user` holds `action` on one item of `kind`, owned by `owner_org_id`.

    `assert_row_org_permission` for an item that takes per-item rules: the item itself
    is asked, first, so an item the caller cannot view is `not_found`, like a missing
    one or one of another org, whatever the caller holds on the resource type. No
    resource-type gate is asked apart: the item's actions already say what the role
    holds on it.

    Raises:
        not_found: The caller is not a member of `owner_org_id`, or cannot view the item.
        EntityPermissionDeniedError (403): The caller can view the item and lacks `action` on it.
    """
    effective = assert_org_member(
        user, owner_org_id, not_found=not_found, api_key_org_id=api_key_org_id
    )
    EntityPermissionResolver(effective, owner_org_id).assert_can(
        kind, [entity_id], action, not_found=not_found
    )


def _assert_on_row_type(effective: EffectivePermissions, resource_type, action: Permission) -> None:
    if not effective.can(resource_type, action):
        raise PermissionDenied("You do not have permission to perform this action.")


def assert_within_ceiling(effective, by_resource) -> None:
    """Assert every bit in `by_resource` is within `effective`'s own permissions for new items.

    The escalation ceiling on what a role gives by default: you cannot grant
    authority you do not hold. It is the first check wherever a role lands on
    a member; `assert_role_assignment_allowed` follows it with the checks on
    single items. Saving a role is held by `EntityPermissionCeiling` instead.
    Superadmin bypasses inside `EffectivePermissions.covers`.

    Raises:
        PermissionEscalationError (403): a requested bit exceeds `effective`.
    """
    if not effective.covers(by_resource):
        raise PermissionEscalationError()
