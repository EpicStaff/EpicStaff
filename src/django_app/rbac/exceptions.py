from rest_framework.exceptions import AuthenticationFailed
from utils.exceptions import CustomAPIExeption


class FormValidationError(CustomAPIExeption):
    """Raised when one or more submitted fields fail validation.

    `field_errors` maps each rejected field to its reasons; the error answer has one
    item per reason, its `attr` the field. A submitted value is never sent back.
    """

    status_code = 400
    default_detail = "Validation failed"
    default_code = "invalid"

    def __init__(self, field_errors: dict[str, list[str]]):
        self.field_errors = field_errors
        super().__init__(detail=field_errors)


class SetupAlreadyCompletedError(CustomAPIExeption):
    """Raised by FirstSetupService when setup has already been performed."""

    status_code = 409
    default_detail = "Setup has already been completed"
    default_code = "setup_already_completed"


class InvalidRefreshTokenError(CustomAPIExeption):
    """Raised by LogoutView when a refresh token is missing, malformed,
    expired, or already blacklisted."""

    status_code = 400
    default_detail = "Refresh token is invalid, expired, or already revoked."
    default_code = "invalid_or_expired_refresh"


class InvalidCredentialsError(CustomAPIExeption):
    """Raised when a sign-in attempt fails: a blank username or password, or a pair
    that matches no active account.

    Both cases share one code and message, so the response never tells which field
    was wrong or whether the account exists. Not an AuthenticationFailed: on a view
    without authentication classes DRF answers that with 403, and a failed sign-in
    is a 401.
    """

    status_code = 401
    default_detail = "Invalid credentials"
    default_code = "invalid_credentials"


class RefreshTokenMissingError(CustomAPIExeption):
    """Raised when a token refresh arrives without the refresh cookie."""

    status_code = 401
    default_detail = "No refresh token."
    default_code = "refresh_token_missing"


class RefreshTokenRejectedError(CustomAPIExeption):
    """Raised when the refresh cookie holds a token that is invalid, expired or revoked,
    or whose user has been deactivated."""

    status_code = 401
    default_detail = "Token is invalid or expired."
    default_code = "refresh_token_rejected"


class InvalidSseTicketError(CustomAPIExeption):
    """Raised when a ?ticket= query param on an SSE endpoint does not
    resolve to a live single-use ticket in cache."""

    status_code = 401
    default_detail = "Invalid or expired SSE ticket."
    default_code = "invalid_sse_ticket"


class InvalidOrExpiredTokenError(CustomAPIExeption):
    """Raised by PasswordRecoveryService.confirm_reset when the submitted
    token is unknown, already used, or past its TTL. The message is
    intentionally generic so the caller cannot distinguish between those
    cases and cannot probe token validity.
    """

    status_code = 400
    default_detail = "Reset token is invalid, expired, or already used."
    default_code = "invalid_or_expired_reset_token"


class InvalidCurrentPasswordError(CustomAPIExeption):
    """Raised by PasswordRecoveryService.change_password when the caller
    submits a wrong `current_password`. Flat 400 (not per-field) to avoid
    leaking whether the password was well-formed but wrong vs. malformed.
    """

    status_code = 400
    default_detail = "Current password is incorrect."
    default_code = "invalid_current_password"


class SuperadminRequiredError(CustomAPIExeption):
    """Raised when a non-superadmin attempts a superadmin-only action
    (admin password reset)."""

    status_code = 403
    default_detail = "Superadmin privileges are required for this action."
    default_code = "superadmin_required"


class UserNotFoundError(CustomAPIExeption):
    """Raised by admin-only flows (admin password reset, CLI reset) when
    the target user does not exist. Never used on anonymous/self-service
    flows — those always succeed silently to avoid enumeration.
    """

    status_code = 404
    default_detail = "User not found."
    default_code = "user_not_found"


class DefaultOrganizationConflictError(CustomAPIExeption):
    """
    Raised when creating the default Organization during first-setup hits a
    uniqueness conflict — e.g. a prior setup left an Organization row behind
    after all users were wiped (User delete cascades OrganizationUser but not
    Organization).
    """

    status_code = 409
    default_detail = (
        "Default organization already exists from a previous setup. "
        "Remove it manually or change DEFAULT_ORGANIZATION_NAME before retrying."
    )
    default_code = "default_organization_conflict"


class OrganizationNameConflictError(CustomAPIExeption):
    """Raised when creating or renaming an organization to a name that
    already exists (case-insensitive)."""

    status_code = 400
    default_detail = "An organization with this name already exists."
    default_code = "organization_name_conflict"


class LastActiveOrganizationError(CustomAPIExeption):
    """Raised when deactivating an organization would leave zero active
    organizations in the system. The system requires at least one active
    organization."""

    status_code = 400
    default_detail = (
        "Cannot deactivate the last active organization. At least one "
        "organization must remain active."
    )
    default_code = "last_active_organization"


class OrganizationNotFoundError(CustomAPIExeption):
    """Raised by OrganizationManagementService when an org id does not match
    any existing row. Surfaces as 404 with the project-standard envelope."""

    status_code = 404
    default_detail = "Organization not found."
    default_code = "organization_not_found"


class EmailAlreadyExistsError(CustomAPIExeption):
    """Raised by UserManagementService.create_user / add_membership when the
    submitted email already belongs to an existing user. Admin-gated endpoint
    so enumeration is not a concern."""

    status_code = 400
    default_detail = "A user with this email already exists."
    default_code = "email_already_exists"


class MembershipAlreadyExistsError(CustomAPIExeption):
    """Raised by UserManagementService.add_membership when a (user, org)
    pair already has an OrganizationUser row. Caught from IntegrityError
    fired by the DB-level UniqueConstraint."""

    status_code = 400
    default_detail = "This user is already a member of this organization."
    default_code = "membership_already_exists"


class LastSuperadminError(CustomAPIExeption):
    """Raised by UserManagementService.revoke_superadmin when revoking
    would leave zero (is_superadmin=True, is_active=True) users in the
    system."""

    status_code = 400
    default_detail = (
        "Cannot revoke superadmin from the last active superadmin. "
        "At least one active superadmin must remain."
    )
    default_code = "last_superadmin"


class InvalidRoleAssignmentError(CustomAPIExeption):
    """Raised by UserManagementGuards.assert_role_is_assignable when the
    target role cannot be assigned via membership — either because it is
    the global Superadmin role (use grant-superadmin instead) or because
    it is a custom role belonging to a different organization."""

    status_code = 400
    default_detail = "This role cannot be assigned via membership."
    default_code = "invalid_role_assignment"


class RoleNotFoundError(CustomAPIExeption):
    """Raised by UserManagementService when a role_id does not match any
    existing Role row."""

    status_code = 404
    default_detail = "Role not found."
    default_code = "role_not_found"


class InvalidPasswordChangeTicketError(CustomAPIExeption):
    """Raised by UserProfileService.password_change_confirm when the
    submitted ticket is unknown, already used, expired, or does not belong
    to the calling user. Generic message — does not distinguish the cases
    so a third party cannot probe whether a ticket exists."""

    status_code = 400
    default_detail = "Password-change ticket is invalid, expired, or already used."
    default_code = "invalid_password_change_ticket"


class InvalidAvatarError(CustomAPIExeption):
    """Raised by UserAvatarStorageService when Pillow verification fails
    or the decoded image format is outside settings.AVATAR_ALLOWED_FORMATS.
    Generic message — does not expose Pillow's internal reason."""

    status_code = 400
    default_detail = "Uploaded file is not a valid JPEG or PNG image."
    default_code = "invalid_avatar"


class AvatarTooLargeError(CustomAPIExeption):
    """Raised by UserAvatarStorageService when an avatar upload exceeds
    settings.AVATAR_MAX_SIZE. The default_detail is overridden at
    raise-site with the actual maximum so the FE can render it without
    hardcoding the number."""

    status_code = 400
    default_detail = "Avatar file exceeds the maximum allowed size."
    default_code = "avatar_too_large"


class BuiltInRoleImmutableError(CustomAPIExeption):
    """Raised by RoleManagementService when an edit or delete targets a
    Role with is_built_in=True. The four built-in roles (Superadmin,
    Org Admin, Member, Viewer) are immutable by spec."""

    status_code = 403
    default_detail = "Built-in roles cannot be edited or deleted."
    default_code = "built_in_role_immutable"


class BuiltInModelImmutableError(CustomAPIExeption):
    """Raised when a write targets a shared built-in provider model row (org IS NULL)."""

    status_code = 403
    default_detail = "Built-in models cannot be edited or deleted."
    default_code = "built_in_model_immutable"


class BuiltInLabelImmutableError(CustomAPIExeption):
    """Raised when a write targets a built-in Tool label (org IS NULL)."""

    status_code = 403
    default_detail = "Built-in labels cannot be changed or deleted."
    default_code = "built_in_label_immutable"


class OrgContextRequiredError(CustomAPIExeption):
    """Raised by OrgContextService when an endpoint requires an
    X-Organization-Id header (or URL kwarg) and neither is present
    or parseable as an int."""

    status_code = 400
    default_detail = "X-Organization-Id header is required for this endpoint."
    default_code = "org_context_required"


class OrgMembershipRequiredError(CustomAPIExeption):
    """Raised when the caller may not act in the requested org: not a member
    and not superadmin, or (as the `OrgDeactivatedError` subclass) the org is
    deactivated."""

    status_code = 403
    default_detail = "You are not a member of this organization."
    default_code = "org_membership_required"


class OrgDeactivatedError(OrgMembershipRequiredError):
    """Raised instead of its parent when the caller is a member of the org
    (or a superadmin, or a principal pinned to it) but the org is deactivated.

    Only callers who already know the org exists get it; a non-member still
    gets `org_membership_required`. A subclass so every site that turns a
    refused membership into a 404 or into no permissions treats a deactivated
    org the same way without naming it.

    Its code differs from the 409 `organization_inactive`, which refuses a run
    or a plugin grant, not the caller's access to the org.
    """

    status_code = 403
    default_detail = "This organization has been deactivated."
    default_code = "organization_deactivated"


class ApiKeyNotFoundError(CustomAPIExeption):
    """Raised when an API key id does not exist in the caller's scope
    (own keys for self-service, active-org members' keys for management).
    404 in both cases — no cross-user/cross-org enumeration."""

    status_code = 404
    default_detail = "API key not found."
    default_code = "api_key_not_found"


class SessionPasswordChangedError(AuthenticationFailed):
    """Raised when the caller's JWT was minted under a password that has
    since changed, detected after authentication already passed (under a
    row lock, so a concurrent password set has committed in between).

    Same status, code and detail as simplejwt's own `password_changed`
    rejection, so clients handle both identically.
    """

    default_detail = "The user's password has been changed."
    default_code = "password_changed"


class ApiKeyLimitExceededError(CustomAPIExeption):
    """Raised by ApiKeyService.create_key when the caller already has the
    maximum number of active (non-revoked, non-expired) keys in that organization."""

    status_code = 400
    default_detail = (
        "Maximum number of active API keys in this organization reached (5). "
        "Revoke or delete an existing key first."
    )
    default_code = "api_key_limit_exceeded"


class TourLimitExceededError(CustomAPIExeption):
    """Raised by UserProfileService.complete_tour when the user already has
    the maximum number of completed tours and the key is a new one. The
    raise-site puts the actual maximum in the detail."""

    status_code = 400
    default_detail = "Maximum number of completed tours reached."
    default_code = "tour_limit_exceeded"


class PreferenceSectionNotFoundError(CustomAPIExeption):
    """Raised by UserPreferencesService.patch_section for a name no
    preference section is registered under."""

    status_code = 404
    default_detail = "Preference section not found."
    default_code = "preference_section_not_found"


class FirstSetupDisabledError(CustomAPIExeption):
    """Raised by FirstSetupView when settings.FIRST_SETUP_MODE is not
    `open`. The HTTP endpoint is anonymous, so on an internet-exposed
    deployment it would otherwise be claimable by whoever reaches it
    first; the superadmin comes from `manage.py create_superadmin`
    instead."""

    status_code = 403
    default_detail = (
        "HTTP first-setup is disabled on this deployment. Create the first "
        "superadmin with `python manage.py create_superadmin`."
    )
    default_code = "first_setup_disabled"


class PermissionEscalationError(CustomAPIExeption):
    """Raised by RoleManagementService when a create/update would grant a
    permission bit the caller does not itself hold in that org (ceiling /
    no-escalation rule). Superadmin bypasses the rule.

    Every error of this code carries `denied_entities`, `has_hidden_denied_entities`
    and `more_denied_count` in its `context`: a refusal that is about no single
    item has them empty, the ceiling on single items fills them in."""

    status_code = 403
    default_detail = "You cannot grant permissions you do not have in this organization."
    default_code = "permission_escalation_denied"
    # Shared by every instance, so never changed in place: a refusal about items sets
    # its own on the instance.
    context = {"denied_entities": [], "has_hidden_denied_entities": False, "more_denied_count": 0}


class RoleNameConflictError(CustomAPIExeption):
    """Raised by RoleManagementService when a role name already exists in
    the target org (case-insensitive). The caller renames — names are
    never silently overwritten."""

    status_code = 400
    default_detail = "A role with this name already exists in this organization."
    default_code = "role_name_conflict"


class MembershipNotFoundError(CustomAPIExeption):
    """Raised by MembershipManagementService when a membership id does not
    exist, or exists in an org the caller cannot access. Cross-org rows are
    indistinguishable from missing ones (404 — no existence leak)."""

    status_code = 404
    default_detail = "Membership not found."
    default_code = "membership_not_found"


class SelfMembershipModificationError(CustomAPIExeption):
    """Raised when a non-superadmin attempts to change or remove their own
    membership (role up/down, or removal). Self-service membership changes are
    not allowed — another admin or a superadmin manages you. Superadmin
    bypasses."""

    status_code = 403
    default_detail = "You cannot modify your own membership."
    default_code = "cannot_modify_self_membership"


class SelfRoleDeletionError(CustomAPIExeption):
    """Raised when a caller deletes the role they themselves hold. The delete
    reassigns every holder to Viewer, so it would silently demote the caller
    and can leave an organization with nobody able to manage roles. Another
    admin or a superadmin does it instead."""

    status_code = 403
    default_detail = "You cannot delete the role you currently hold."
    default_code = "cannot_delete_own_role"


class SuperadminNotAssignableError(CustomAPIExeption):
    """Raised when a membership write targets a superadmin. A superadmin holds
    every permission in every organization, so a membership row grants nothing
    and a role on it means nothing. Covers both adding one as a member and
    changing the role on a membership they already hold."""

    status_code = 400
    default_detail = (
        "Superadmins have access to every organization and cannot be added "
        "as members or given an organization role."
    )
    default_code = "superadmin_not_assignable"


class InactiveUserError(CustomAPIExeption):
    """Raised when a membership write targets a deactivated account. The
    account cannot sign in, so a membership would be inert."""

    status_code = 400
    default_detail = "This account is deactivated and cannot be added to an organization."
    default_code = "user_not_active"


class DefaultOrganizationNotDeletableError(CustomAPIExeption):
    """Raised when deleting an organization flagged as the platform default."""

    status_code = 400
    default_detail = (
        "Cannot delete the default organization. Promote another organization to default first."
    )
    default_code = "default_organization_not_deletable"


class LastOrganizationError(CustomAPIExeption):
    """Raised when deleting an organization would leave the platform with none."""

    status_code = 400
    default_detail = "Cannot delete the last organization. At least one organization must remain."
    default_code = "last_organization"


class SelfAccountDeletionError(CustomAPIExeption):
    """Raised when a superadmin targets their own account for deletion."""

    status_code = 400
    default_detail = "You cannot delete your own account."
    default_code = "cannot_delete_self"


class InvalidVerificationPhraseError(CustomAPIExeption):
    """Raised when a hard delete's typed verification phrase is missing or does not match its target."""

    status_code = 400
    default_detail = "The verification phrase does not match the deletion target."
    default_code = "invalid_verification_phrase"


class AuthorChangeForbiddenError(Exception):
    """Raised when a save would replace a resource's set author with another
    user. Clients cannot write the author, so this signals a server-side bug
    and is deliberately not an API exception."""

    def __init__(self, message: str = "The author of a resource cannot be changed."):
        super().__init__(message)
