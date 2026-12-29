import { waitingSessionsMessage } from './waiting-sessions-guard.service';

describe('waitingSessionsMessage', () => {
    it.each([
        [1, 1, '1 session of this flow is waiting for approval. Continuing stops it.'],
        [3, 1, '3 sessions of this flow are waiting for approval. Continuing stops them.'],
        [1, 2, '1 session of the selected flows is waiting for approval. Continuing stops it.'],
        [5, 2, '5 sessions of the selected flows are waiting for approval. Continuing stops them.'],
    ])('says %i waiting sessions across %i flows as "%s"', (count, flowCount, message) => {
        expect(waitingSessionsMessage(count, flowCount)).toBe(message);
    });

    // A refusal that did not say how many sessions wait: the text names no number.
    it.each([
        [1, 'Sessions of this flow are waiting for approval. Continuing stops them.'],
        [2, 'Sessions of the selected flows are waiting for approval. Continuing stops them.'],
    ])('says an unknown number of waiting sessions across %i flows as "%s"', (flowCount, message) => {
        // Cast only so the spec compiles before the parameter takes `undefined`.
        const unknownCount = undefined as unknown as number;
        expect(waitingSessionsMessage(unknownCount, flowCount)).toBe(message);
    });
});
