import { HttpErrorResponse } from '@angular/common/http';

import { isGraphNotIndexedError } from './graph-not-indexed-error.util';

describe('isGraphNotIndexedError', () => {
    it('recognises only a 409 carrying the graph_not_indexed code', () => {
        const error = (status: number, body: unknown) =>
            isGraphNotIndexedError(new HttpErrorResponse({ status, error: body }));

        expect(
            error(409, {
                type: 'client_error',
                errors: [{ code: 'graph_not_indexed', detail: 'x', attr: null, context: null }],
            })
        ).toBe(true);
        expect(
            error(409, {
                type: 'client_error',
                errors: [{ code: 'upstream_resource_conflict', detail: 'x', attr: null, context: null }],
            })
        ).toBe(false);
        expect(error(409, 'graph_not_indexed')).toBe(false);
        expect(error(404, { code: 'graph_not_indexed' })).toBe(false);
    });
});
