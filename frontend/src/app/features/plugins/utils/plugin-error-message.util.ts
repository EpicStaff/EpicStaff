import { HttpErrorResponse, HttpStatusCode } from '@angular/common/http';
import { extractApiErrors, extractErrorCode, extractServerMessage } from '@shared/utils';

import { PluginErrorCode, PluginErrorView } from '../models/plugin-error.model';

/** What the UI says for each error code of the plugin endpoints. */
export const PLUGIN_ERROR_MESSAGES: Readonly<Record<PluginErrorCode, string>> = {
    not_authenticated: 'Your session has ended. Log in again.',
    permission_denied: 'You do not have permission to manage plugins.',
    org_context_required: 'Choose an organization first.',
    org_membership_required: 'You are not a member of this organization.',
    organization_not_found: 'That organization no longer exists.',
    organization_inactive: 'That organization is deactivated. Reactivate it before granting plugins to it.',
    invalid: 'The request was not valid.',
    unsupported_media_type: 'Upload the package as a file.',
    invalid_plugin: 'This is not a valid plugin package. Fix the problems listed and upload it again.',
    invalid_signature:
        'The package signature does not match its contents. The package may have been changed after it was signed.',
    package_too_large: 'The package is larger than this deployment accepts.',
    plugin_upgrade_unavailable:
        'This package cannot upgrade the installed plugin. Fix the problems listed and upload a newer version.',
    plugin_package_not_found: 'This package no longer exists. It may have been rejected or replaced.',
    package_not_pending: 'This package was already approved or rejected.',
    package_file_mismatch:
        'The stored package is missing or no longer matches the version you reviewed, so it may have been changed or ' +
        'damaged. Reject it and upload it again.',
    untrusted_not_acknowledged: 'Confirm that you accept the risk of installing an untrusted package.',
    plugin_not_found: 'This plugin no longer exists.',
    invalid_authorize_request: 'This sign-in link is not valid. Open the plugin again from EpicStaff.',
    // Granting and development both answer it.
    plugin_not_running: 'The plugin is not running yet. Try again once it runs.',
    plugin_already_granted: 'This organization already has the plugin.',
    plugin_has_no_backend:
        'This plugin has no backend, so it has no settings, limits, runtime or development runtime file.',
    invalid_plugin_settings: 'Some settings are not valid. Fix the fields marked below and save again.',
    invalid_plugin_limits: 'Some limits are not valid. Fix the fields marked below and save again.',
    no_plugin_node:
        'No plugin node is registered, so a plugin with a backend cannot run. Set PLUGINS_NODE_KEY, restart ' +
        'EpicStaff and approve the package again.',
    no_plugin_database_server:
        'EpicStaff has no plugin database server registered. Check that plugins are enabled, then restart django_app.',
    grant_not_found: 'This grant no longer exists.',
    hook_not_retryable: 'The install or upgrade has not failed, so there is nothing to retry.',
    grant_not_suspendable: "This organization's grant cannot be suspended in its current state. Reload the list.",
    grant_not_suspended: 'This grant is not suspended. Reload the list.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    plugin_suspended: 'This run uses resources of a plugin that is not active in this organization.',
    invalid_purge_phrase: 'The confirmation text does not match. The name may have changed; reload and try again.',
    grant_not_purgeable:
        "This organization's data is already being deleted, or the whole plugin is being deleted. Reload the list.",
    plugin_not_uninstallable: 'This plugin cannot be uninstalled in its current state. Reload the page.',
    plugin_not_uninstalling: 'This plugin is not uninstalled, so there is nothing to reinstall. Reload the page.',
    plugin_not_purgeable: 'This plugin cannot be deleted in its current state. Reload the page.',
    plugin_uninstalling: 'This plugin is uninstalled or being deleted, so this cannot be done now.',
    removal_not_retryable: 'The plugin node has not reported a failed removal, so there is nothing to retry.',
    hook_job_not_found: 'This data removal no longer exists. Reload the list.',
    org_removed_hook_not_retryable: 'This data removal cannot be retried now. Reload the list.',
    org_removed_hook_not_skippable:
        'This data removal is running or has finished, so it cannot be skipped. Reload the list.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    plugin_version_not_newer:
        'This version is not newer than the one installed or being upgraded to. Upload a newer one.',
    plugin_not_upgradable:
        'The plugin cannot be upgraded right now. Wait until its open upgrade finishes or fails, then try again.',
    review_outdated:
        'The installed version or the upgrade under way changed since this review was loaded. Check the review again.',
    access_growth_not_acknowledged: 'Approve the new access this version asks for before you upgrade.',
    upgrade_not_cancellable: 'This upgrade cannot be cancelled in its current state. Reload the page.',
    upgrade_not_retryable: 'The upgrade has not failed, so there is nothing to retry. Reload the page.',
    plugin_upgrade_open: 'An upgrade of this plugin is under way. Cancel it or let it finish first.',
    backup_not_found: 'This backup no longer exists. Reload the list.',
    restore_not_allowed:
        'This backup cannot be restored now: only a backup of the failed upgrade under way can. Reload the list.',
    invalid_restore_phrase: 'The confirmation text does not match. Type it exactly as shown.',
    plugin_development_mode_off: 'Plugin development mode is off on this deployment.',
    throttled: 'Too many requests. Wait a moment and try again.',
    market_listing_not_found:
        'The market source no longer lists this plugin, or no longer offers a stable version of it.',
    market_listing_changed:
        'The market no longer offers this version since the Store was loaded. Install the version the Store lists now.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    market_package_mismatch:
        "The package the market sent does not match the market's listing of it, so EpicStaff refused it. Nothing was " +
        'stored.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    market_package_untrusted:
        'The package is not signed by a key its market source pins now, so EpicStaff will not install it.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    plugin_identifier_taken:
        'A plugin with this identifier is already installed, or waiting for review, from an upload or another source.',
    market_source_removed:
        'The market source this package came from was removed, so its keys can no longer be checked. Reject the ' +
        'package.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES), which says which case applies.
    plugin_bound_to_market:
        'This plugin was installed from a market source, so an upload cannot replace it. Update it from its market ' +
        'source on the plugin\'s page. If its source was removed, it cannot be updated: use "Delete permanently" on ' +
        'the plugin, which deletes its data, and install it again.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    market_release_revoked: 'The market revoked this version, so EpicStaff will not install it.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    market_index_expired:
        "This market source's list of plugins has expired. Sync the source again once the market publishes a fresh " +
        'one.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    market_url_refused:
        'This address cannot be used for a market. Use an https address of a public host, without a query or fragment.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    market_unreachable: "EpicStaff couldn't reach the market. Check the address and try again.",
    market_file_too_large: 'A market file is larger than EpicStaff accepts.',
    market_invalid: "The market's files do not follow the market protocol.",
    market_signature_invalid:
        "A market file's signature does not verify with the market's key. The file may have been changed after it " +
        'was signed.',
    market_key_changed:
        "The market's signing key changed since you checked its fingerprint. Check the market again and compare the " +
        'new fingerprint.',
    market_source_exists: 'This market is already added.',
    market_source_not_found: 'This market source no longer exists. Reload the list.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES), which says whether a token was
    // missing, refused, or can no longer be decrypted.
    market_access_denied:
        "The market refused EpicStaff's request: it is private and needs a valid read token. Enter the market's read " +
        'token, or replace the one the source has.',
    // Recorded on a source by its sync only. Shown only when the server sends no message of its own (see
    // SERVER_MESSAGE_CODES), which names the key and its fingerprint.
    market_key_unconfirmed:
        'The market now signs with a new key that you have not confirmed, so EpicStaff refused its files and kept the ' +
        'last good listing. Confirm the new key on the Sources page only if its operator gave you its fingerprint.',
    market_rolled_back:
        'The market served older files than the ones EpicStaff already has, so EpicStaff kept the last good copy. ' +
        "This can mean the market's host was tampered with.",
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    market_protocol_unsupported:
        'The market uses a version of the market protocol this EpicStaff cannot read. Update EpicStaff to read this ' +
        'market.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    market_over_limit:
        'Checking a market file used more CPU time, memory or time than EpicStaff allows, so EpicStaff stopped it.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES).
    market_sync_error: 'An unexpected error stopped the sync. The last good listing is kept.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES), which names the setting.
    market_internal_network_disabled:
        'This EpicStaff does not allow markets on the internal network. The server administrator must enable ' +
        'PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED first.',
    // The problem itself comes in `errors[]`, at `internal_ca_certificates`.
    market_internal_ca_invalid: 'The CA certificates are not valid. Fix the problem listed and try again.',
    market_internal_ca_refused:
        'CA certificates are allowed only for a market on the internal network. Mark the market as on the internal ' +
        'network, or remove the certificates.',
    // The Store's organization actions answer it when the plugin declares access the caller's role does not have.
    permission_escalation_denied:
        "This plugin needs access your role doesn't have in this organization, so you can't turn it on. Ask a " +
        'SuperAdmin.',
    grant_suspended_by_superadmin:
        'A SuperAdmin suspended this plugin in your organization, so only a SuperAdmin can bring it back.',
    plugin_request_not_needed: 'You can add this plugin to your organization yourself, so there is no need to ask.',
    // Shown only when the server sends no message of its own (see SERVER_MESSAGE_CODES), which says which limit
    // applies.
    plugin_request_too_soon: 'You asked for this plugin recently. Try again later.',
    plugin_request_no_recipient:
        'Your organization has no admin with an email address, so nobody can be asked. Ask your SuperAdmin.',
    plugin_request_email_unavailable:
        "Email isn't set up on this EpicStaff, so requests can't be sent. Ask your SuperAdmin.",
    plugin_request_not_delivered:
        "The email to your organization's admins could not be sent, so nothing was recorded. Try again later.",
};

/**
 * Codes whose server message is what the UI shows, because it names what only the server knows: the plugin, the
 * versions it compared, the rule a market address breaks, where the market redirected to, which field of a market
 * package differs from its listing, which source and key a market package was judged against, where the plugin of a
 * taken identifier came from, which market revoked a release and why, which file uses which market protocol, which
 * file went over which check limit, the reference an unexpected sync error is logged under, why a market refused
 * access (no token, a refused one, or one EpicStaff can no longer decrypt), which new key waits for confirmation,
 * which request limit a plugin request ran into, or which server setting allows markets on the internal network.
 */
const SERVER_MESSAGE_CODES: ReadonlySet<PluginErrorCode> = new Set<PluginErrorCode>([
    'plugin_suspended',
    'plugin_version_not_newer',
    'market_url_refused',
    'market_unreachable',
    'market_package_mismatch',
    'market_package_untrusted',
    'plugin_identifier_taken',
    'plugin_bound_to_market',
    'market_release_revoked',
    'market_index_expired',
    'market_protocol_unsupported',
    'market_over_limit',
    'market_sync_error',
    'market_access_denied',
    'market_key_unconfirmed',
    'plugin_request_too_soon',
    'market_internal_network_disabled',
]);

/**
 * Codes whose message only says that problems were found: each problem is an item, also one of the whole request,
 * which names no `attr`. Any other error with no `attr` is one sentence, already said by the message or replaced by it.
 */
const PROBLEM_LIST_CODES: ReadonlySet<string> = new Set([
    'invalid',
    'invalid_plugin',
    'plugin_upgrade_unavailable',
    'invalid_plugin_settings',
    'invalid_plugin_limits',
    'invalid_plugin_role_permissions',
]);

function isPluginErrorCode(code: unknown): code is PluginErrorCode {
    return typeof code === 'string' && Object.hasOwn(PLUGIN_ERROR_MESSAGES, code);
}

/**
 * What the UI says for an error `code` and the server's message about it: the message for a known code (the server's
 * own for a code whose message names what only the server knows), the server's own message for an unknown code, else
 * `fallback`. Without a server message it is the code's own text.
 */
export function pluginErrorMessage(code: unknown, serverMessage: string | null, fallback: string): string {
    const message = serverMessage || null;
    if (!isPluginErrorCode(code)) return message ?? fallback;
    return SERVER_MESSAGE_CODES.has(code) && message ? message : PLUGIN_ERROR_MESSAGES[code];
}

/**
 * The server's own sentence in a failed plugin request's body, for a caller that must show it whatever the code; `null`
 * when the answer has none.
 */
export function pluginServerMessage(error: unknown): string | null {
    return extractServerMessage(error);
}

/**
 * Turns a failed plugin request into what the UI shows: the message of `pluginErrorMessage`, and the problems the
 * server listed: the located ones, and for a problem-list code (a refused package, an invalid market, refused CA
 * certificates) also those of the whole request. Any 413 is `package_too_large`, because nginx may refuse an
 * oversized upload before Django, with an HTML body.
 */
export function toPluginErrorView(error: unknown, fallback: string): PluginErrorView {
    if (!(error instanceof HttpErrorResponse)) return { code: null, message: fallback, items: [] };
    if (error.status === HttpStatusCode.PayloadTooLarge) {
        return { code: 'package_too_large', message: PLUGIN_ERROR_MESSAGES.package_too_large, items: [] };
    }
    const code = extractErrorCode(error);
    const listsWholeRequestProblems = code !== null && PROBLEM_LIST_CODES.has(code);
    const items = extractApiErrors(error).filter((item) => item.attr !== null || listsWholeRequestProblems);
    const message = pluginErrorMessage(code, extractServerMessage(error), fallback);
    return { code: isPluginErrorCode(code) ? code : null, message, items };
}
