import { HttpErrorResponse } from '@angular/common/http';

import { toPluginErrorView } from './plugin-error-message.util';

function failure(status: number, body: unknown): HttpErrorResponse {
    return new HttpErrorResponse({ status, error: body });
}

function serverError(detail: string): unknown {
    return { type: 'server_error', errors: [{ code: 'boom', detail, attr: null, context: null }] };
}

describe('toPluginErrorView', () => {
    it('maps 413 to package_too_large, keeps well-formed errors[] items and falls back without a code', () => {
        expect(toPluginErrorView(failure(413, '<html>413</html>'), 'x').code).toBe('package_too_large');

        const fieldItem = { code: 'invalid_plugin', detail: 'Required.', attr: 'manifest.name', context: null };
        const wholeRequestItem = { code: 'invalid_plugin', detail: 'Invalid plugin.', attr: null, context: null };
        const refused = toPluginErrorView(
            failure(400, { type: 'client_error', errors: [fieldItem, wholeRequestItem] }),
            'fallback'
        );
        expect(refused.items).toEqual([fieldItem, wholeRequestItem]);

        expect(toPluginErrorView(failure(502, 'Bad gateway'), 'fallback')).toEqual({
            code: null,
            message: 'fallback',
            items: [],
        });
    });

    it.each([
        [
            'plugin_suspended',
            'This run uses resources of the plugin "Weather", which is suspended in this organization.',
        ],
        ['plugin_version_not_newer', '0.6.0 is not newer than the installed 0.7.0.'],
    ])("shows the server's message for %s, which names what only the server knows", (code, message) => {
        const view = toPluginErrorView(
            failure(409, { type: 'client_error', errors: [{ code, detail: message, attr: null, context: null }] }),
            'fallback'
        );

        expect(view).toEqual({ code, message, items: [] });
    });

    it.each([
        ["the server's message for an unknown code", failure(500, serverError('It broke.')), 'It broke.'],
        ['the fallback for an unknown code without a message', failure(500, serverError('')), 'fallback'],
        ['the fallback for an error that is not HTTP', new Error('not http'), 'fallback'],
    ])('shows %s', (_label, error, message) => {
        expect(toPluginErrorView(error, 'fallback')).toEqual({ code: null, message, items: [] });
    });
});
