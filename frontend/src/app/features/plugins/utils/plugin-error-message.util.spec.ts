import { HttpErrorResponse } from '@angular/common/http';

import { PluginErrorCode } from '../models/plugin-error.model';
import { PLUGIN_ERROR_MESSAGES, pluginErrorMessage, toPluginErrorView } from './plugin-error-message.util';

function failure(status: number, body: unknown): HttpErrorResponse {
    return new HttpErrorResponse({ status, error: body });
}

/** Every code the plugin endpoints answer with, and the market codes only a sync records. */
const ENDPOINT_CODES: PluginErrorCode[] = [
    'not_authenticated',
    'permission_denied',
    'org_context_required',
    'org_membership_required',
    'organization_not_found',
    'organization_inactive',
    'invalid',
    'unsupported_media_type',
    'invalid_plugin',
    'invalid_signature',
    'package_too_large',
    'plugin_upgrade_unavailable',
    'plugin_package_not_found',
    'package_not_pending',
    'package_file_mismatch',
    'untrusted_not_acknowledged',
    'plugin_not_found',
    'invalid_authorize_request',
    'plugin_not_running',
    'plugin_already_granted',
    'plugin_has_no_backend',
    'invalid_plugin_settings',
    'invalid_plugin_limits',
    'no_plugin_node',
    'no_plugin_database_server',
    'grant_not_found',
    'hook_not_retryable',
    'grant_not_suspendable',
    'grant_not_suspended',
    'plugin_suspended',
    'invalid_purge_phrase',
    'grant_not_purgeable',
    'plugin_not_uninstallable',
    'plugin_not_uninstalling',
    'plugin_not_purgeable',
    'plugin_uninstalling',
    'removal_not_retryable',
    'hook_job_not_found',
    'org_removed_hook_not_retryable',
    'org_removed_hook_not_skippable',
    'plugin_version_not_newer',
    'plugin_not_upgradable',
    'review_outdated',
    'access_growth_not_acknowledged',
    'upgrade_not_cancellable',
    'upgrade_not_retryable',
    'plugin_upgrade_open',
    'backup_not_found',
    'restore_not_allowed',
    'invalid_restore_phrase',
    'plugin_development_mode_off',
    'throttled',
    'market_listing_not_found',
    'market_listing_changed',
    'market_package_mismatch',
    'market_package_untrusted',
    'plugin_identifier_taken',
    'market_source_removed',
    'plugin_bound_to_market',
    'market_release_revoked',
    'market_index_expired',
    'market_url_refused',
    'market_unreachable',
    'market_file_too_large',
    'market_invalid',
    'market_signature_invalid',
    'market_key_changed',
    'market_source_exists',
    'market_source_not_found',
    'market_access_denied',
    'market_key_unconfirmed',
    'market_rolled_back',
    'market_protocol_unsupported',
    'market_over_limit',
    'market_sync_error',
    'market_internal_network_disabled',
    'market_internal_ca_refused',
    'market_internal_ca_invalid',
    'permission_escalation_denied',
    'grant_suspended_by_superadmin',
    'plugin_request_not_needed',
    'plugin_request_too_soon',
    'plugin_request_no_recipient',
    'plugin_request_email_unavailable',
    'plugin_request_not_delivered',
];

/** Codes the UI shows with the server's own message. */
const SERVER_MESSAGE_CODES: PluginErrorCode[] = [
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
];

describe('toPluginErrorView', () => {
    it('has a message for every code the plugin endpoints answer with, and no other', () => {
        expect(Object.keys(PLUGIN_ERROR_MESSAGES).sort()).toEqual([...ENDPOINT_CODES].sort());
    });

    it.each(ENDPOINT_CODES.filter((code) => !SERVER_MESSAGE_CODES.includes(code)))('maps %s to its message', (code) => {
        const view = toPluginErrorView(failure(400, { status_code: 400, code, message: 'server text' }), 'fallback');

        expect(view.code).toBe(code);
        expect(view.message).toBe(PLUGIN_ERROR_MESSAGES[code]);
    });

    it("shows the server's message for a refused run, which names the plugin", () => {
        const message = 'This run uses resources of the plugin "Weather", which is suspended in this organization.';
        const view = toPluginErrorView(
            failure(409, {
                status_code: 409,
                code: 'plugin_suspended',
                message,
                plugin: { identifier: 'weather', name: 'Weather' },
                organization: { id: 3 },
            }),
            'fallback'
        );

        expect(view).toEqual({ code: 'plugin_suspended', message, items: [] });
    });

    it("shows the server's sentence for a version that is not newer, which names both versions", () => {
        const view = toPluginErrorView(
            failure(409, {
                status_code: 409,
                code: 'plugin_version_not_newer',
                message: '0.6.0 is not newer than the installed 0.7.0.',
                installed_version: '0.7.0',
                latest_version: '0.7.0',
            }),
            'fallback'
        );

        expect(view).toEqual({
            code: 'plugin_version_not_newer',
            message: '0.6.0 is not newer than the installed 0.7.0.',
            items: [],
        });
    });

    it('says development mode is off when the deployment refuses a development change', () => {
        const view = toPluginErrorView(
            failure(409, {
                status_code: 409,
                code: 'plugin_development_mode_off',
                message: 'Plugin development mode is off on this deployment.',
            }),
            'fallback'
        );

        expect(view).toEqual({
            code: 'plugin_development_mode_off',
            message: 'Plugin development mode is off on this deployment.',
            items: [],
        });
    });

    it('lists why a package cannot upgrade the installed plugin', () => {
        const view = toPluginErrorView(
            failure(409, {
                status_code: 409,
                code: 'plugin_upgrade_unavailable',
                message: 'The package cannot upgrade the installed plugin.',
                errors: [
                    { loc: 'manifest.backend', message: 'a new version cannot drop the backend' },
                    {
                        loc: 'package.database/migrations/001_weather.sql',
                        message: '001_weather.sql is already applied; a new version must keep it unchanged',
                    },
                ],
            }),
            'fallback'
        );

        expect(view.message).toBe(PLUGIN_ERROR_MESSAGES.plugin_upgrade_unavailable);
        expect(view.items.map((item) => item.loc)).toEqual([
            'manifest.backend',
            'package.database/migrations/001_weather.sql',
        ]);
    });

    it("shows the server's sentence for a request made too soon, which says which limit applies", () => {
        const message = 'You can ask for 10 plugins a day. Try again tomorrow.';
        const view = toPluginErrorView(
            failure(429, {
                status_code: 429,
                code: 'plugin_request_too_soon',
                message,
                next_request_at: '2026-11-21T09:00:00Z',
            }),
            'fallback'
        );

        expect(view).toEqual({ code: 'plugin_request_too_soon', message, items: [] });
    });

    it('falls back to its own text for a refused run without a server message', () => {
        const view = toPluginErrorView(failure(409, { status_code: 409, code: 'plugin_suspended' }), 'fallback');

        expect(view.message).toBe(PLUGIN_ERROR_MESSAGES.plugin_suspended);
    });

    it('tells to reload the list when a suspend or a resume no longer fits the grant', () => {
        const suspend = toPluginErrorView(
            failure(409, { status_code: 409, code: 'grant_not_suspendable', message: 'Not suspendable.' }),
            'fallback'
        );
        const resume = toPluginErrorView(
            failure(409, { status_code: 409, code: 'grant_not_suspended', message: 'Not suspended.' }),
            'fallback'
        );

        expect(suspend.message).toBe(
            "This organization's grant cannot be suspended in its current state. Reload the list."
        );
        expect(resume.message).toBe('This grant is not suspended. Reload the list.');
    });

    it('says a confirmation text that no longer matches may come from a renamed organization', () => {
        const view = toPluginErrorView(
            failure(400, { status_code: 400, code: 'invalid_purge_phrase', message: 'Invalid phrase.' }),
            'fallback'
        );

        expect(view.message).toBe(
            'The confirmation text does not match. The name may have changed; reload and try again.'
        );
    });

    it('tells to reject and upload again when the stored package no longer matches the review', () => {
        const view = toPluginErrorView(
            failure(409, { status_code: 409, code: 'package_file_mismatch', message: 'Package file mismatch.' }),
            "Couldn't approve the package."
        );

        expect(view.code).toBe('package_file_mismatch');
        expect(view.message).toContain('Reject it and upload it again.');
    });

    it('tells what to check when approving a database package finds no plugin database server', () => {
        const view = toPluginErrorView(
            failure(409, { status_code: 409, code: 'no_plugin_database_server', message: 'No server.' }),
            "Couldn't approve the package."
        );

        expect(view.code).toBe('no_plugin_database_server');
        expect(view.message).toBe(
            'EpicStaff has no plugin database server registered. Check that plugins are enabled, then restart ' +
                'django_app.'
        );
    });

    it.each([
        [
            'market_unreachable',
            502,
            'The market redirected to https://market.example.com/v2/; add that address instead.',
        ],
        ['market_url_refused', 400, 'Only https addresses can be added.'],
        [
            'market_access_denied',
            502,
            'https://market.acme.example/market.json answered HTTP 401: this market is private and needs a read token.',
        ],
    ])("shows the server's sentence for %s, which names what only the server saw", (code, status, message) => {
        const view = toPluginErrorView(failure(status, { status_code: status, code, message }), 'fallback');

        expect(view).toEqual({ code, message, items: [] });
    });

    it.each([
        [
            'market_package_mismatch',
            502,
            "The package's version is 1.2.1, but the market lists it as 1.2.0. Nothing was stored.",
        ],
        // Refused at download, or at approval once the source no longer pins the key; the package then stays pending.
        [
            'market_package_untrusted',
            409,
            'The package is signed by key 0011223344556677, which Acme market no longer pins.',
        ],
        ['plugin_identifier_taken', 409, 'A plugin with the id weather is already installed from upload.'],
        // Refused at download, or at approval once the market revoked the version meanwhile.
        ['market_release_revoked', 409, 'Acme market revoked Weather 1.2.0: it leaks the API key.'],
        [
            'market_index_expired',
            409,
            "Acme market's index expired on 2026-11-18; sync again once the market publishes a fresh one.",
        ],
        [
            'market_protocol_unsupported',
            502,
            'index.json uses market protocol 2; this reader supports protocol 1 only. Update EpicStaff to read this ' +
                'market.',
        ],
        ['market_over_limit', 502, 'Checking index.json used more than 30 seconds of CPU time; EpicStaff stopped it.'],
    ])("shows the server's sentence for %s, which names what only the server knows", (code, status, message) => {
        const view = toPluginErrorView(failure(status, { status_code: status, code, message }), 'fallback');

        expect(view).toEqual({ code, message, items: [] });
    });

    // Only the server knows whether the plugin's source is still there, so its sentence is shown as it is.
    it.each([
        [
            'source kept',
            'Weather was installed from Acme market, so it cannot be changed by uploading a package. Update it from ' +
                "its market source on the plugin's page.",
        ],
        [
            'source removed',
            'Weather was installed from https://market.acme.example/, so it cannot be changed by uploading a ' +
                'package. Its source was removed, so it cannot be updated. To install another version, delete the ' +
                'plugin permanently (Delete permanently, which also deletes its data), then install it again.',
        ],
    ])("shows the server's sentence for an upload over a bound plugin, %s", (_case, message) => {
        const view = toPluginErrorView(
            failure(409, { status_code: 409, code: 'plugin_bound_to_market', message }),
            'fallback'
        );

        expect(view).toEqual({ code: 'plugin_bound_to_market', message, items: [] });
    });

    it('says, for a plugin bound to a market and no server message, to update it from its source or replace it', () => {
        const view = toPluginErrorView(failure(409, { status_code: 409, code: 'plugin_bound_to_market' }), 'fallback');

        expect(view.message).toContain("Update it from its market source on the plugin's page.");
        expect(view.message).toContain('If its source was removed, it cannot be updated');
        // Not "uninstall and reinstall": an uninstalled plugin refuses every new package.
        expect(view.message).toContain('"Delete permanently"');
        expect(view.message).toContain('deletes its data');
        expect(view.message).not.toMatch(/uninstall/i);
        expect(view.message).not.toContain('later version');
    });

    it('lists why the market files are not valid', () => {
        const view = toPluginErrorView(
            failure(502, {
                status_code: 502,
                code: 'market_invalid',
                message: 'Invalid market.',
                errors: [{ loc: 'market.json.protocol', message: 'Input should be 1' }],
            }),
            'fallback'
        );

        expect(view.message).toBe("The market's files do not follow the market protocol.");
        expect(view.items).toEqual([{ loc: 'market.json.protocol', message: 'Input should be 1' }]);
    });

    it('no longer knows the code for a package needing a feature this version lacks', () => {
        const view = toPluginErrorView(
            failure(400, { status_code: 400, code: 'plugin_feature_unavailable', message: 'Server text.' }),
            'fallback'
        );

        expect(view.code).toBeNull();
        expect(view.message).toBe('Server text.');
    });

    it('treats any 413 as package_too_large, also the HTML page nginx answers with', () => {
        const view = toPluginErrorView(failure(413, '<html><body>413 Request Entity Too Large</body></html>'), 'x');

        expect(view).toEqual({
            code: 'package_too_large',
            message: PLUGIN_ERROR_MESSAGES.package_too_large,
            items: [],
        });
    });

    it('keeps the well-formed errors[] items of a refused package', () => {
        const view = toPluginErrorView(
            failure(400, {
                status_code: 400,
                code: 'invalid_plugin',
                message: 'Invalid plugin.',
                errors: [
                    { loc: 'manifest.user_permissions[1].action', message: 'Unknown action.' },
                    { loc: 7, message: 'dropped' },
                    'dropped',
                ],
            }),
            'x'
        );

        expect(view.items).toEqual([{ loc: 'manifest.user_permissions[1].action', message: 'Unknown action.' }]);
    });

    it("uses the server's message for an unknown code, and the fallback without a JSON body", () => {
        expect(toPluginErrorView(failure(500, { code: 'boom', message: 'It broke.' }), 'fallback').message).toBe(
            'It broke.'
        );
        expect(toPluginErrorView(failure(502, 'Bad gateway'), 'fallback')).toEqual({
            code: null,
            message: 'fallback',
            items: [],
        });
        expect(toPluginErrorView(new Error('not http'), 'fallback').message).toBe('fallback');
    });
});

describe('pluginErrorMessage', () => {
    it.each([
        // A stored sync failure whose code names a fixed reason.
        ['market_signature_invalid', 'Signature mismatch.', PLUGIN_ERROR_MESSAGES.market_signature_invalid],
        [
            'market_rolled_back',
            'Index sequence 41 is older than the accepted 42.',
            'The market served older files than the ones EpicStaff already has, so EpicStaff kept the last good ' +
                "copy. This can mean the market's host was tampered with.",
        ],
        // A stored sync failure whose server sentence names what only the server saw.
        ['market_unreachable', 'Timed out after 10 s.', 'Timed out after 10 s.'],
        ['market_unreachable', null, PLUGIN_ERROR_MESSAGES.market_unreachable],
        ['market_unreachable', '', PLUGIN_ERROR_MESSAGES.market_unreachable],
        // A stored sync failure whose server sentence names the file, the limit or the log reference.
        [
            'market_over_limit',
            'Checking index.json used more than 1 GiB of memory; EpicStaff stopped it. The last good listing is kept.',
            'Checking index.json used more than 1 GiB of memory; EpicStaff stopped it. The last good listing is kept.',
        ],
        [
            'market_sync_error',
            'An unexpected error stopped this sync (reference 7f3a); the last good listing is kept',
            'An unexpected error stopped this sync (reference 7f3a); the last good listing is kept',
        ],
        [
            'market_protocol_unsupported',
            null,
            'The market uses a version of the market protocol this EpicStaff cannot read. Update EpicStaff to read ' +
                'this market.',
        ],
        [
            'market_over_limit',
            null,
            'Checking a market file used more CPU time, memory or time than EpicStaff allows, so EpicStaff stopped it.',
        ],
        ['market_sync_error', '', 'An unexpected error stopped the sync. The last good listing is kept.'],
        // A stored sync failure whose server sentence says whether the token was missing, refused or undecryptable.
        [
            'market_access_denied',
            "https://market.acme.example/index.json answered HTTP 401: the market refused EpicStaff's read token; " +
                'replace it.',
            "https://market.acme.example/index.json answered HTTP 401: the market refused EpicStaff's read token; " +
                'replace it.',
        ],
        [
            'market_access_denied',
            null,
            "The market refused EpicStaff's request: it is private and needs a valid read token. Enter the market's " +
                'read token, or replace the one the source has.',
        ],
        // A stored sync failure whose server sentence names the key waiting for confirmation.
        [
            'market_key_unconfirmed',
            'index.json is signed with key 0F1E2D3C4B5A6978 (SHA256:Lq3d9Vb0), which waits for your confirmation; ' +
                'the last good listing is kept.',
            'index.json is signed with key 0F1E2D3C4B5A6978 (SHA256:Lq3d9Vb0), which waits for your confirmation; ' +
                'the last good listing is kept.',
        ],
        [
            'market_key_unconfirmed',
            '',
            'The market now signs with a new key that you have not confirmed, so EpicStaff refused its files and kept ' +
                'the last good listing. Confirm the new key on the Sources page only if its operator gave you its ' +
                'fingerprint.',
        ],
        // A code this version does not know yet.
        ['market_expired', 'The index expired.', 'The index expired.'],
        [null, null, 'fallback'],
    ])('says, for code %s and server message %s, %s', (code, serverMessage, expected) => {
        expect(pluginErrorMessage(code, serverMessage, 'fallback')).toBe(expected);
    });
});
