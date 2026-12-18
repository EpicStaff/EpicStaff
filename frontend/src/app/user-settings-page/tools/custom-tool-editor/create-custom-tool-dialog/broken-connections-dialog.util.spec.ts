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

/** The dialog's text for a refused tool update whose 409 carries `context`, read the way the editor reads it. */
function dialogMessageFor(context: Record<string, unknown>): string {
    const error = errorResponse(409, refusal('tool_update_breaks_connections', context));
    const broken = brokenConnectionsOf(error);
    expect(broken).not.toBeNull();
    return buildBrokenConnectionsDialog(broken!).message;
}

describe('brokenConnectionsOf', () => {
    it('reads the connections a refused tool update lists', () => {
        const error = errorResponse(409, refusal('tool_update_breaks_connections', { broken_connections: BROKEN }));

        expect(brokenConnectionsOf(error)?.connections).toEqual(BROKEN);
    });

    it.each([
        ['missing', {}],
        ['false', { has_hidden_broken_connections: false }],
        ['0', { has_hidden_broken_connections: 0 }],
        ['the string "true"', { has_hidden_broken_connections: 'true' }],
        ['null', { has_hidden_broken_connections: null }],
    ])('reads no hidden broken connections when the flag is %s', (_label, flag) => {
        const message = dialogMessageFor({ broken_connections: BROKEN.slice(0, 1), ...flag });

        expect(message).not.toContain("you don't have access to");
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
        const message = dialogMessageFor({ broken_connections: BROKEN });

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
    it('adds the places the user cannot see after the listed ones, without their number', () => {
        const message = dialogMessageFor({
            broken_connections: BROKEN.slice(0, 1),
            has_hidden_broken_connections: true,
        });

        expect(message).toMatch(/<li>[^<]*you don't have access to[^<]*<\/li><\/ul>$/);
        expect(message).not.toContain("can't see");
        expect(message).not.toMatch(/\d/);
    });

    it('says only that some places are hidden, with no empty list and no number, when none are listed', () => {
        const message = dialogMessageFor({ broken_connections: [], has_hidden_broken_connections: true });

        expect(message).toContain("you don't have access to");
        expect(message).not.toContain("can't see");
        expect(message).not.toContain('<ul>');
        expect(message).not.toMatch(/\d/);
    });
});
