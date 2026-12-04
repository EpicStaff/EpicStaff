import { deskRulesOf } from './conversation-row.util';

describe('deskRulesOf', () => {
    it('turns a wait overdue after the response time only on a desk whose rule is to mark it', () => {
        const desk = { style: 'support', response_time_seconds: 600 } as const;
        expect(deskRulesOf({ ...desk, on_response_timeout: 'overdue' })).toEqual({
            style: 'support',
            overdueAfterMs: 600_000,
        });
        expect(deskRulesOf({ ...desk, on_response_timeout: 'handback' }).overdueAfterMs).toBeNull();
        expect(deskRulesOf({ ...desk, style: 'ongoing', on_response_timeout: 'wait' })).toEqual({
            style: 'ongoing',
            overdueAfterMs: null,
        });
    });
});
