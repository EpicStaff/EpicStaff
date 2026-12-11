"""Plugin errors. Each `default_code` is a stable API code the frontend maps to a message."""

from collections.abc import Iterable
from typing import TYPE_CHECKING

from epicstaff_plugin.market_signing import MarketFileError
from epicstaff_plugin.problems import Problem
from rest_framework.exceptions import AuthenticationFailed
from tables.services.run_admission import RunAdmissionRefusedError
from utils.exceptions import CustomAPIExeption

from plugins.models.enums import GrantState, MarketFailureCode

if TYPE_CHECKING:
    from plugins.runs.owned_resource_index import BlockingOwner


class _ProblemListError(CustomAPIExeption):
    """An error with one item per problem found, its `attr` the problem's `loc`."""

    def __init__(self, problems: Iterable[Problem]):
        messages_by_loc: dict[str, list[str]] = {}
        for problem in problems:
            messages_by_loc.setdefault(problem.loc, []).append(problem.message)
        super().__init__(detail=messages_by_loc)


class InvalidPluginError(_ProblemListError):
    status_code = 400
    default_detail = "The plugin package is invalid."
    default_code = "invalid_plugin"


class InvalidSignatureError(CustomAPIExeption):
    status_code = 400
    default_detail = "The package signature is invalid."
    default_code = "invalid_signature"


class PackageTooLargeError(CustomAPIExeption):
    status_code = 413
    default_detail = "The plugin package is too large."
    default_code = "package_too_large"


class PluginUpgradeUnavailableError(_ProblemListError):
    """The package cannot upgrade the installed plugin: it drops the backend or the database,
    or changes a migration file that is already applied; each problem says which."""

    status_code = 409
    default_detail = "This package cannot upgrade the installed plugin."
    default_code = "plugin_upgrade_unavailable"


class PluginVersionNotNewerError(CustomAPIExeption):
    """The package's version is not newer than the plugin's latest approved version."""

    status_code = 409
    default_detail = "This version is not newer than the installed one."
    default_code = "plugin_version_not_newer"

    def __init__(self, version: str, installed_version: str, latest_version: str):
        if latest_version == installed_version:
            detail = f"{version} is not newer than the installed {installed_version}"
        else:
            detail = f"{version} is not newer than {latest_version}, the version being installed"
        super().__init__(detail=detail)
        self.context = {
            "installed_version": installed_version,
            "latest_version": latest_version,
        }


class PluginNotUpgradableError(CustomAPIExeption):
    status_code = 409
    default_detail = "The plugin cannot be upgraded now."
    default_code = "plugin_not_upgradable"


class ReviewOutdatedError(CustomAPIExeption):
    """The approval names another package than the one the review was computed against."""

    status_code = 409
    default_detail = "The plugin changed since this review was loaded. Review it again."
    default_code = "review_outdated"


class AccessGrowthNotAcknowledgedError(CustomAPIExeption):
    status_code = 400
    default_detail = "This version asks for new access. Approve the new access to upgrade."
    default_code = "access_growth_not_acknowledged"


class UpgradeNotCancellableError(CustomAPIExeption):
    status_code = 409
    default_detail = "This upgrade cannot be cancelled now."
    default_code = "upgrade_not_cancellable"


class UpgradeNotRetryableError(CustomAPIExeption):
    status_code = 409
    default_detail = "No failed upgrade of this plugin to retry."
    default_code = "upgrade_not_retryable"


class PluginUpgradeOpenError(CustomAPIExeption):
    status_code = 409
    default_detail = "The plugin is being upgraded. Cancel the upgrade first, or delete the plugin."
    default_code = "plugin_upgrade_open"


class BackupNotFoundError(CustomAPIExeption):
    status_code = 404
    default_detail = "Backup not found."
    default_code = "backup_not_found"


class RestoreNotAllowedError(CustomAPIExeption):
    status_code = 409
    default_detail = "This backup cannot be restored now."
    default_code = "restore_not_allowed"


class InvalidRestorePhraseError(CustomAPIExeption):
    status_code = 400
    default_detail = "Type the phrase exactly as shown to restore the backup."
    default_code = "invalid_restore_phrase"


class UpgradeNotFoundError(CustomAPIExeption):
    status_code = 404
    default_detail = "Upgrade not found."
    default_code = "upgrade_not_found"


class UpgradeNotCurrentError(CustomAPIExeption):
    """The node asked to move an upgrade that is not open, has failed, or is in another stage."""

    status_code = 409
    default_detail = "The upgrade cannot move to this stage now."
    default_code = "upgrade_not_current"


class InvalidUpgradeAdvanceError(_ProblemListError):
    status_code = 400
    default_detail = "The upgrade request is invalid."
    default_code = "invalid_upgrade_advance"


class PluginPackageNotFoundError(CustomAPIExeption):
    status_code = 404
    default_detail = "Plugin package not found."
    default_code = "plugin_package_not_found"


class PackageNotPendingError(CustomAPIExeption):
    status_code = 409
    default_detail = "The package is not waiting for review."
    default_code = "package_not_pending"


class UntrustedNotAcknowledgedError(CustomAPIExeption):
    status_code = 400
    default_detail = "Approving an untrusted package needs untrusted_acknowledged set to true."
    default_code = "untrusted_not_acknowledged"


class PluginNotFoundError(CustomAPIExeption):
    status_code = 404
    default_detail = "Plugin not found."
    default_code = "plugin_not_found"


class PluginNotRunningError(CustomAPIExeption):
    status_code = 409
    default_detail = "The plugin is not running."
    default_code = "plugin_not_running"


class PluginAlreadyGrantedError(CustomAPIExeption):
    status_code = 409
    default_detail = "The plugin is already granted to this organization."
    default_code = "plugin_already_granted"


class OrganizationInactiveError(CustomAPIExeption):
    status_code = 409
    default_detail = "The organization is inactive."
    default_code = "organization_inactive"


class PackageFileMismatchError(CustomAPIExeption):
    """The stored package file is gone or is not the file that was reviewed."""

    status_code = 409
    default_detail = (
        "The stored package file is missing or differs from the reviewed one. "
        "Upload the package again."
    )
    default_code = "package_file_mismatch"


class InvalidPluginRolePermissionsError(_ProblemListError):
    """A Roles-matrix write names a plugin or an action the role's organization cannot have."""

    status_code = 400
    default_detail = "The role's plugin permissions are invalid."
    default_code = "invalid_plugin_role_permissions"


class PluginHasNoBackendError(CustomAPIExeption):
    status_code = 409
    default_detail = "The plugin has no backend."
    default_code = "plugin_has_no_backend"


class PluginDevelopmentModeOffError(CustomAPIExeption):
    status_code = 409
    default_detail = "Plugin development mode is off on this deployment."
    default_code = "plugin_development_mode_off"


class InvalidDevelopmentPortsError(_ProblemListError):
    """Development ports out of range, equal to the development API port, or for a part the
    plugin's package does not have; `loc` is `backend_port`, `spa_port` or `non_field_errors`."""

    status_code = 400
    default_detail = "The development ports are invalid."
    default_code = "invalid"


class InvalidPluginSettingsError(_ProblemListError):
    status_code = 400
    default_detail = "The plugin settings are invalid."
    default_code = "invalid_plugin_settings"


class InvalidPluginLimitsError(_ProblemListError):
    status_code = 400
    default_detail = "The plugin limits are invalid."
    default_code = "invalid_plugin_limits"


class NoPluginNodeError(CustomAPIExeption):
    """A package with a backend needs a plugin node to run on, and none is registered."""

    status_code = 409
    default_detail = (
        "No plugin node named PLUGINS_NODE_NAME is registered, so a plugin with a backend "
        "cannot run. EpicStaff registers it at start-up (manage.py seed_plugin_node): restart "
        "EpicStaff, and check that PLUGINS_NODE_NAME has not changed since the node was set up."
    )
    default_code = "no_plugin_node"


class NoPluginDatabaseServerError(CustomAPIExeption):
    """A package with a database needs a database server for it, and none is registered."""

    status_code = 409
    default_detail = (
        "No plugin database server is registered, so a plugin with a database cannot be "
        "approved. EpicStaff registers it at start-up while plugins are on (manage.py "
        "seed_plugin_node): restart EpicStaff with PLUGINS_ENABLED=true."
    )
    default_code = "no_plugin_database_server"


class PluginNodeFullError(CustomAPIExeption):
    """Every port or Unix user id of the plugin node is taken by another plugin."""

    status_code = 409
    default_detail = "The plugin node has no free port or user id left for another plugin."
    default_code = "plugin_node_full"


class NodeNotAuthenticatedError(CustomAPIExeption):
    status_code = 401
    default_detail = "The plugin node key is missing or wrong."
    default_code = "node_not_authenticated"


class PlacementNotFoundError(CustomAPIExeption):
    status_code = 404
    default_detail = "Placement not found."
    default_code = "placement_not_found"


class InvalidNodeReportError(_ProblemListError):
    status_code = 400
    default_detail = "The node report is invalid."
    default_code = "invalid_node_report"


class SigningKeyMissingError(CustomAPIExeption):
    """No context-signing key exists: `seed_plugin_node` creates the first one at start-up."""

    status_code = 503
    default_detail = (
        "EpicStaff has no plugin signing key yet. Restart EpicStaff with plugins on, or run "
        "manage.py seed_plugin_node."
    )
    default_code = "signing_key_missing"


class InvalidAuthorizeRequestError(_ProblemListError):
    """A plugin authorize request with a missing, repeated, unknown or malformed parameter.

    Answered as JSON, never as a redirect: with a broken request there is nowhere safe to send
    the browser.
    """

    status_code = 400
    default_detail = "The plugin login request is invalid."
    default_code = "invalid_authorize_request"


class InvalidTokenRequestError(_ProblemListError):
    """A token exchange whose JSON body is not exactly `{code, code_verifier}` of the right form."""

    status_code = 400
    default_detail = "The request body is invalid."
    default_code = "invalid"


class InvalidGrantError(CustomAPIExeption):
    """The code is unknown, expired or used, or the verifier or `Origin` does not match it."""

    status_code = 400
    default_detail = "The login code is invalid, expired or already used."
    default_code = "invalid_grant"


class PluginAccessDeniedError(CustomAPIExeption):
    """The person lost the right to use the plugin between the login and the code exchange."""

    status_code = 403
    default_detail = "You do not have access to this plugin in this organization."
    default_code = "plugin_access_denied"


class PluginOriginRefusedError(CustomAPIExeption):
    """A request from a plugin page to anything but the plugin token exchange (or authorize)."""

    status_code = 403
    default_detail = "Plugin pages cannot call EpicStaff's API."
    default_code = "plugin_origin_refused"


class ServiceAccountNotAuthenticatedError(CustomAPIExeption, AuthenticationFailed):
    """A `PluginKey` that is unknown, no longer valid, or sent from outside the plugins network.

    The same answer for every reason, so a caller learns nothing about a key it does not hold.
    """

    status_code = 401
    default_detail = "The plugin service-account key is missing, invalid or no longer valid."
    default_code = "service_account_not_authenticated"


class InvalidOnBehalfOfError(CustomAPIExeption):
    status_code = 400
    default_detail = "X-EpicStaff-On-Behalf-Of must be a user id: a positive whole number."
    default_code = "invalid_on_behalf_of"


class OnBehalfOfNotAllowedError(CustomAPIExeption):
    """The named person may not use the plugin in its organization, whatever the reason."""

    status_code = 403
    default_detail = "The plugin cannot act on behalf of this person."
    default_code = "on_behalf_of_not_allowed"


class PersonNotFoundError(CustomAPIExeption):
    status_code = 404
    default_detail = "Person not found."
    default_code = "person_not_found"


class GrantNotFoundError(CustomAPIExeption):
    status_code = 404
    default_detail = "Grant not found."
    default_code = "grant_not_found"


class HookNotRetryableError(CustomAPIExeption):
    status_code = 409
    default_detail = "Only a grant whose install hook failed can retry it."
    default_code = "hook_not_retryable"


class GrantNotSuspendableError(CustomAPIExeption):
    status_code = 409
    default_detail = "The grant cannot be suspended in its current state."
    default_code = "grant_not_suspendable"


class GrantNotSuspendedError(CustomAPIExeption):
    status_code = 409
    default_detail = "The grant is not suspended."
    default_code = "grant_not_suspended"


class GrantSuspendedBySuperadminError(CustomAPIExeption):
    """Someone acting in the organization tried to resume a grant a Superadmin suspended."""

    status_code = 409
    default_detail = (
        "A Superadmin suspended this plugin in your organization, so only a Superadmin can turn "
        "it back on."
    )
    default_code = "grant_suspended_by_superadmin"


class PluginRequestNotNeededError(CustomAPIExeption):
    """A request to add a plugin from someone who can add it to the organization."""

    status_code = 409
    default_detail = (
        "You can add this plugin to your organization yourself, so there is no need to request it."
    )
    default_code = "plugin_request_not_needed"


class PluginRequestTooSoonError(CustomAPIExeption):
    """A request to add a plugin sooner than the request limits allow; `next_request_at` says
    when the next one may be made, and `Retry-After` how many seconds that is from now."""

    status_code = 429
    default_detail = "You asked for this plugin recently."
    default_code = "plugin_request_too_soon"

    def __init__(self, detail: str, next_request_at: str, retry_after_seconds: int):
        super().__init__(detail=detail)
        self.context = {"next_request_at": next_request_at}
        self.headers = {"Retry-After": str(max(retry_after_seconds, 1))}


class PluginRequestNoRecipientError(CustomAPIExeption):
    """A request to add a plugin when nobody in the organization who can add it has an address."""

    status_code = 409
    default_detail = (
        "Nobody in your organization who can add plugins has an email address, so the request "
        "cannot be sent. Ask your Superadmin."
    )
    default_code = "plugin_request_no_recipient"


class PluginRequestEmailUnavailableError(CustomAPIExeption):
    """A request to add a plugin on a deployment that sends no email (no SMTP relay)."""

    status_code = 503
    default_detail = (
        "Email is not set up on this EpicStaff, so requests cannot be sent. Ask your Superadmin."
    )
    default_code = "plugin_request_email_unavailable"


class PluginRequestNotDeliveredError(CustomAPIExeption):
    """A request to add a plugin whose every email failed; nothing was recorded."""

    status_code = 502
    default_detail = (
        "The request email could not be delivered to any of your organization's admins. "
        "Nothing was recorded; try again later."
    )
    default_code = "plugin_request_not_delivered"


# How a refused run names the state of the grant that blocks it; every other state is "not active".
_GRANT_STATE_WORDS = {
    GrantState.SUSPENDED: "suspended",
    GrantState.UPGRADING: "being upgraded",
}


class PluginSuspendedError(RunAdmissionRefusedError):
    """A run would use something a plugin owns, and the plugin is not active in the organization.

    Names the plugin and the organization, never the resource: the caller may not be allowed to
    see which of the plugin's rows the run reaches.
    """

    status_code = 409
    default_detail = "This run uses resources of a plugin that is not active in this organization."
    default_code = "plugin_suspended"

    def __init__(self, owner: "BlockingOwner", organization_id: int):
        state = _GRANT_STATE_WORDS.get(owner.grant_state, "not active")
        super().__init__(
            detail=(
                f'This run uses resources of the plugin "{owner.plugin_name}", which is {state} '
                "in this organization."
            )
        )
        self.context = {
            "plugin": {"identifier": owner.plugin_identifier, "name": owner.plugin_name},
            "organization": {"id": organization_id},
        }
        since = int(owner.since.timestamp()) if owner.since is not None else 0
        # Equal for every refusal of one episode, so a trigger logs it once; a new suspension
        # of the same grant (a new `since`) logs again.
        self.log_key = (
            f"{owner.plugin_identifier}:{owner.grant_id or 'none'}:"
            f"{owner.grant_state or 'removed'}:{since}"
        )


class HookJobNotFoundError(CustomAPIExeption):
    status_code = 404
    default_detail = "Hook job not found."
    default_code = "hook_job_not_found"


class HookJobNotClaimableError(CustomAPIExeption):
    """The job is not waiting, its plugin is not running, or its grant is gone or moved on."""

    status_code = 409
    default_detail = "The hook job cannot be claimed now."
    default_code = "hook_job_not_claimable"


class HookJobNotRunningError(CustomAPIExeption):
    """A result for a job that is not running, or for another attempt than the running one."""

    status_code = 409
    default_detail = "The hook job is not running this attempt."
    default_code = "hook_job_not_running"


class InvalidHookResultError(_ProblemListError):
    status_code = 400
    default_detail = "The hook result is invalid."
    default_code = "invalid_hook_result"


class InvalidPurgePhraseError(CustomAPIExeption):
    """The confirmation phrase of a permanent delete is missing or not the expected one."""

    status_code = 400
    default_detail = "The confirmation text does not match."
    default_code = "invalid_purge_phrase"


class GrantNotPurgeableError(CustomAPIExeption):
    status_code = 409
    default_detail = "The grant's data is already being deleted."
    default_code = "grant_not_purgeable"


class PluginNotUninstallableError(CustomAPIExeption):
    status_code = 409
    default_detail = "Only a provisioning, running or failed plugin can be uninstalled."
    default_code = "plugin_not_uninstallable"


class PluginNotUninstallingError(CustomAPIExeption):
    status_code = 409
    default_detail = "Only an uninstalled plugin can be reinstalled."
    default_code = "plugin_not_uninstalling"


class PluginNotPurgeableError(CustomAPIExeption):
    status_code = 409
    default_detail = "The plugin cannot be deleted in its current state."
    default_code = "plugin_not_purgeable"


class PluginUninstallingError(CustomAPIExeption):
    """A change refused because the plugin is uninstalled or being deleted."""

    status_code = 409
    default_detail = "The plugin is uninstalled or being deleted."
    default_code = "plugin_uninstalling"


class RemovalNotRetryableError(CustomAPIExeption):
    status_code = 409
    default_detail = "Only a removal the plugin node reported as failed can be retried."
    default_code = "removal_not_retryable"


class OrgRemovedHookNotRetryableError(CustomAPIExeption):
    status_code = 409
    default_detail = "The data removal cannot be retried in its current state."
    default_code = "org_removed_hook_not_retryable"


class OrgRemovedHookNotSkippableError(CustomAPIExeption):
    status_code = 409
    default_detail = "Only a waiting or failed data removal can be skipped."
    default_code = "org_removed_hook_not_skippable"


class MarketListingNotFoundError(CustomAPIExeption):
    """The source's stored listing does not offer the plugin: not listed, unlisted, or no
    stable version."""

    status_code = 404
    default_detail = "The market source does not offer this plugin. Load the Store again."
    default_code = "market_listing_not_found"


class MarketListingChangedError(CustomAPIExeption):
    """The version asked for is not a stable version of the plugin in the stored listing."""

    status_code = 409
    default_detail = "The market's listing of this plugin has changed. Load the Store again."
    default_code = "market_listing_changed"


class MarketPackageMismatchError(CustomAPIExeption):
    """The downloaded package is not the one the source's index describes; the message names
    the field: its size, its sha256, or its manifest's id or version."""

    status_code = 502
    default_detail = "The downloaded package is not the one the market's index lists."
    default_code = "market_package_mismatch"


class MarketPackageUntrustedError(CustomAPIExeption):
    """A market package that is not signed with a key its source pins."""

    status_code = 502
    default_detail = "The package is not signed with a key pinned for its market source."
    default_code = "market_package_untrusted"


class MarketReleaseRevokedError(CustomAPIExeption):
    """A version of a plugin that its market source's revocations withdrew."""

    status_code = 409
    default_detail = "The market withdrew this version."
    default_code = "market_release_revoked"

    def __init__(
        self,
        market_name: str,
        plugin_identifier: str,
        version: str,
        reason: str,
        replacement_version: str | None,
    ):
        replacement = (
            f" It names {replacement_version} as the version to use instead."
            if replacement_version
            else ""
        )
        super().__init__(
            detail=(
                f"The market {market_name} withdrew {plugin_identifier} {version}: {reason}"
                f"{'' if reason.endswith('.') else '.'}{replacement}"
            )
        )


class MarketIndexExpiredError(CustomAPIExeption):
    """An install from a source whose last accepted index.json has expired."""

    status_code = 409
    default_detail = (
        "The market's index has expired. Sync the source again once the market has published a "
        "fresh index."
    )
    default_code = "market_index_expired"


class PluginIdentifierTakenError(CustomAPIExeption):
    """An install from the Store of a plugin whose identifier another install or review holds."""

    status_code = 409
    default_detail = "A plugin with this identifier is already installed or waiting for review."
    default_code = "plugin_identifier_taken"


class MarketSourceRemovedError(CustomAPIExeption):
    """Approving a market package whose source was removed after the download."""

    status_code = 409
    default_detail = (
        "The market source this package was downloaded from has been removed, so the keys it "
        "was trusted through are gone. Reject the package."
    )
    default_code = "market_source_removed"


class PluginBoundToMarketError(CustomAPIExeption):
    """Uploading a package of a plugin installed from a market source."""

    status_code = 409
    default_detail = (
        "This plugin was installed from a market source and cannot be changed by upload."
    )
    default_code = "plugin_bound_to_market"


_MARKET_FAILURE_STATUS = {
    MarketFailureCode.URL_REFUSED: 400,
    MarketFailureCode.UNREACHABLE: 502,
    MarketFailureCode.FILE_TOO_LARGE: 502,
    MarketFailureCode.INVALID: 502,
    MarketFailureCode.SIGNATURE_INVALID: 502,
    MarketFailureCode.KEY_CHANGED: 409,
    # Recorded on a source by a sync only; no endpoint answers it.
    MarketFailureCode.KEY_UNCONFIRMED: 502,
    # 502, not 401 or 403: the SPA would read those as its own session ending.
    MarketFailureCode.ACCESS_DENIED: 502,
    MarketFailureCode.SOURCE_EXISTS: 409,
    MarketFailureCode.SOURCE_NOT_FOUND: 404,
    MarketFailureCode.ROLLED_BACK: 502,
    MarketFailureCode.PROTOCOL_UNSUPPORTED: 502,
    MarketFailureCode.OVER_LIMIT: 502,
    # A sync records it with a reference to the logged error; adding a source answers it when
    # the check's child process ended unexpectedly, which a market's file may have caused.
    MarketFailureCode.SYNC_ERROR: 502,
    # The source is, or is asked to be, on the internal network while the server's switch
    # (PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED) is off: only the server administrator can help.
    MarketFailureCode.INTERNAL_NETWORK_DISABLED: 400,
    # CA certificates for a source that is not on the internal network, or that are not a
    # bundle of valid CA certificates; both name the field in `errors`.
    MarketFailureCode.INTERNAL_CA_REFUSED: 400,
    MarketFailureCode.INTERNAL_CA_INVALID: 400,
}
# The failures whose `problems` the API answers as items, one per problem, `attr` its `loc`.
_FAILURES_WITH_ERRORS = (
    MarketFailureCode.INVALID,
    MarketFailureCode.INTERNAL_CA_REFUSED,
    MarketFailureCode.INTERNAL_CA_INVALID,
)
# How many of an invalid file's problems a stored sync failure names.
_DESCRIBED_PROBLEMS = 5


class MarketError(CustomAPIExeption):
    """A market source request or sync that failed; `failure_code` says why.

    One type for every market failure, so a sync can record any of them under the same code
    the API answers with. `market_invalid` answers one item per problem, its `attr` the
    problem's `loc`, starting with the file's kind (`index.plugins[0].summary`); the internal CA
    failures answer one, `attr` `internal_ca_certificates`.
    """

    def __init__(
        self, failure_code: MarketFailureCode, message: str, problems: Iterable[Problem] = ()
    ):
        self.failure_code = failure_code
        self.status_code = _MARKET_FAILURE_STATUS[failure_code]
        self.default_code = failure_code.value
        self.message = message
        self.problems = tuple(problems)
        super().__init__(detail=self._detail())

    def _detail(self) -> str | dict[str, list[str]]:
        """One item per problem, its `attr` the problem's `loc`, for a failure that lists them;
        else the message."""
        if self.failure_code not in _FAILURES_WITH_ERRORS or not self.problems:
            return self.message
        messages_by_loc: dict[str, list[str]] = {}
        for problem in self.problems:
            messages_by_loc.setdefault(problem.loc, []).append(problem.message)
        return messages_by_loc

    @classmethod
    def from_market_file_error(cls, error: MarketFileError) -> "MarketError":
        """Translate the SDK's refusal of a market file: `invalid` is `market_invalid`, a file of
        another market protocol `market_protocol_unsupported`, and a bad signature or a key that
        is not trusted `market_signature_invalid`.

        The protocol refusal keeps no problems: its one problem (`<kind>.protocol`) repeats the
        message, which `describe` would then say twice.
        """
        if error.code == "unsupported_protocol":
            return cls(
                MarketFailureCode.PROTOCOL_UNSUPPORTED,
                f"{_sentence(error.message)} Update EpicStaff to read this market.",
            )
        code = (
            MarketFailureCode.INVALID
            if error.code == "invalid"
            else MarketFailureCode.SIGNATURE_INVALID
        )
        return cls(code, _sentence(error.message), error.problems)

    def describe(self) -> str:
        """The message with the first problems spelled out, for a sync failure's stored message."""
        if not self.problems:
            return self.message
        described = "; ".join(
            f"{problem.loc}: {problem.message}" for problem in self.problems[:_DESCRIBED_PROBLEMS]
        )
        more = len(self.problems) - _DESCRIBED_PROBLEMS
        return f"{self.message} {described}" + (f"; and {more} more." if more > 0 else ".")


def source_not_found() -> MarketError:
    return MarketError(MarketFailureCode.SOURCE_NOT_FOUND, "Market source not found.")


def _sentence(text: str) -> str:
    """`text` as a sentence, for the admin page that shows the message as it stands.

    The SDK words some messages as clauses (`the signature of index.json does not verify`).
    A first word that is a file name (`index.json is signed with ...`) keeps its case.
    """
    first_word = text.split(" ", 1)[0]
    if "." not in first_word:
        text = text[:1].upper() + text[1:]
    return text if text.endswith(".") else f"{text}."


class AutomaticUpdateSkippedError(Exception):
    """An automatic update that must not go ahead because a person or the plugin's lifecycle
    took over: the plugin is no longer installed, or a package of it waits for review.

    Internal: only the market sync's automatic update meets it, and it records nothing (never
    an API answer, so it has no code).
    """


class PackageAwaitingReviewError(AutomaticUpdateSkippedError):
    """A package of the plugin is waiting for a Superadmin's review: an automatic update never
    replaces it."""


class PluginHostNotServedHereError(CustomAPIExeption):
    """The plugin's host does not reach this deployment (`PluginHostVerifier`)."""

    status_code = 503
    default_detail = "The plugin's host is served by another server, not this EpicStaff."
    default_code = "plugin_host_not_served_here"

    def __init__(self, host: str):
        super().__init__(
            detail=(
                f"{host} is served by another server, not this EpicStaff: check DNS for that name."
            )
        )
