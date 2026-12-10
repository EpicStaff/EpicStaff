import { IndexingEstimate } from '../models/base-rag.model';
import { toIndexingEstimateView } from './format-indexing-estimate.util';

function naiveEstimate(embedding: IndexingEstimate['embedding'], documentCount: number = 2): IndexingEstimate {
    return { rag_type: 'naive', document_count: documentCount, chunk_count: 40, embedding };
}

describe('toIndexingEstimateView', () => {
    it('marks approximate estimates, reports nothing to index, and treats a malformed estimate as unavailable', () => {
        const malformed = { rag_type: 'naive', document_count: 1, embedding: { tokens: 'abc', exact: true } };

        expect(toIndexingEstimateView(naiveEstimate({ tokens: 3547, exact: false, cost_usd: 0.5 }))).toEqual({
            state: 'ready',
            tokens: '≈ 3,547',
            cost: '≈ $0.50',
        });
        expect(toIndexingEstimateView(naiveEstimate({ tokens: 10, exact: true, cost_usd: 1 }))).toEqual({
            state: 'ready',
            tokens: '10',
            cost: '$1.00',
        });
        expect(toIndexingEstimateView(naiveEstimate({ tokens: 0, exact: true, cost_usd: 0 }, 0))).toEqual({
            state: 'already-indexed',
        });
        expect(toIndexingEstimateView(malformed as unknown as IndexingEstimate)).toEqual({ state: 'unavailable' });
    });
});
