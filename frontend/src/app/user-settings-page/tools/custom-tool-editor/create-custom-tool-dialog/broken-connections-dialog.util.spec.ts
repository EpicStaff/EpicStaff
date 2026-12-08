import { HttpErrorResponse } from '@angular/common/http';

import {
    brokenConnectionsOf,
    BrokenToolConnection,
    buildBrokenConnectionsDialog,
} from './broken-connections-dialog.util';

const BROKEN: BrokenToolConnection[] = [
    { surface: 'Shared <db>', flow: null, node: null, connection: 'production', missing_settings: ['token'] },
    {
        surface: null,
        flow: 'Billing',
        node: 'Lookup',
        connection: 'Database Search',
        missing_settings: ['token', 'db'],
    },
];

function errorResponse(status: number, body: unknown): HttpErrorResponse {
    return new HttpErrorResponse({ status, error: body });
}

function refusal(code: string, context: Record<string, unknown> | null): unknown {
    return { type: 'client_error', errors: [{ code, detail: 'Refused.', attr: null, context }] };
}

describe('brokenConnectionsOf', () => {
    it('reads the connections a refused tool update lists', () => {
        const error = errorResponse(409, refusal('tool_update_breaks_connections', { broken_connections: BROKEN }));

        expect(brokenConnectionsOf(error)).toEqual(BROKEN);
    });

    it.each([
        ['another conflict', 409, refusal('something_else', { broken_connections: BROKEN })],
        ['another status', 400, refusal('tool_update_breaks_connections', { broken_connections: BROKEN })],
        ['no connections in the context', 409, refusal('tool_update_breaks_connections', null)],
        ['no body', 409, null],
    ])('is null for %s', (_label, status, body) => {
        expect(brokenConnectionsOf(errorResponse(status, body))).toBeNull();
    });
});

describe('buildBrokenConnectionsDialog', () => {
    it('names each connection, where it is and what it misses, with names escaped', () => {
        const message = buildBrokenConnectionsDialog(BROKEN).message;

        expect(message).toContain(
            '<strong>production</strong> in surface <strong>Shared &lt;db&gt;</strong>: needs token'
        );
        expect(message).toContain(
            '<strong>Database Search</strong> in node <strong>Lookup</strong> of flow <strong>Billing</strong>: needs token, db'
        );
        expect(message).not.toContain('<db>');
    });
});
