import { HttpErrorResponse } from '@angular/common/http';

import { suggestErrorState } from './rag-suggest-error.util';

function envelope(code: string): unknown {
    return { type: 'client_error', errors: [{ code, detail: 'Refused.', attr: null, context: null }] };
}

describe('suggestErrorState', () => {
    it.each([
        ['an index that is not ready', 409, envelope('rag_index_not_ready'), true],
        ['a GraphRAG with no LLM config', 409, envelope('graph_rag_llm_not_configured'), false],
        ['a GraphRAG with no embedder configured', 409, envelope('graph_rag_embedder_not_configured'), false],
        [
            'a GraphRAG with neither LLM config nor embedder',
            409,
            envelope('graph_rag_llm_and_embedder_not_configured'),
            false,
        ],
        ['knowledge metrics temporarily unavailable', 409, envelope('rag_error'), true],
        ['a network failure', 0, null, true],
        ['a server error with an HTML body', 500, '<html><body>Bad Gateway</body></html>', true],
        ['the old error body without a code', 409, { error: 'Something went wrong' }, true],
        ['an empty body', 409, null, true],
    ])('for %s', (_case: string, status: number, body: unknown, canRetry: boolean) => {
        const error = new HttpErrorResponse({ status, error: body });

        expect(suggestErrorState(error)).toEqual({ message: expect.any(String), canRetry });
    });
});
