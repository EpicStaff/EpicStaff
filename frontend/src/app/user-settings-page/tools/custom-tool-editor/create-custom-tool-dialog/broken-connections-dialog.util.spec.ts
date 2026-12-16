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

        expect(brokenConnectionsOf(error)).toEqual({ connections: BROKEN, hiddenCount: 0 });
    });

    it('reads how many broken connections are in places the user cannot see', () => {
        const error = errorResponse(
            409,
            refusal('tool_update_breaks_connections', { broken_connections: [], hidden_count: 3 })
        );

        expect(brokenConnectionsOf(error)).toEqual({ connections: [], hiddenCount: 3 });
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
        const message = buildBrokenConnectionsDialog({ connections: BROKEN, hiddenCount: 0 }).message;

        expect(message).toContain(
            '<strong>production</strong> in surface <strong>Shared &lt;db&gt;</strong>: needs token'
        );
        expect(message).toContain(
            '<strong>Database Search</strong> in node <strong>Lookup</strong> of flow <strong>Billing</strong>: needs token, db'
        );
        expect(message).not.toContain('<db>');
    });
});

describe('buildBrokenConnectionsDialog with connections the user cannot see', () => {
    it('adds the places the user cannot see after the listed ones', () => {
        const message = buildBrokenConnectionsDialog({ connections: BROKEN.slice(0, 1), hiddenCount: 2 }).message;

        expect(message).toContain("<li>… and 2 places you can't see</li></ul>");
    });

    it.each([
        [1, "This change makes a setting required that connections in 1 place you can't see don't set."],
        [4, "This change makes a setting required that connections in 4 places you can't see don't set."],
    ])('names only the count, with no empty list, when %i are hidden', (hiddenCount, expected) => {
        const message = buildBrokenConnectionsDialog({ connections: [], hiddenCount }).message;

        expect(message).toBe(expected);
    });
});
