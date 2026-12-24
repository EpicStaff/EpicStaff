import { approvalTimeLeft } from './approval-time-left.util';

const NOW = Date.parse('2026-12-10T09:00:00Z');

describe('approvalTimeLeft', () => {
    it.each([
        { expiresAt: '2026-12-12T13:59:00Z', shown: '2d 4h' },
        { expiresAt: '2026-12-12T09:59:00Z', shown: '2d' },
        { expiresAt: '2026-12-10T13:59:59Z', shown: '4h' },
        { expiresAt: '2026-12-10T09:25:30Z', shown: '25m' },
        { expiresAt: '2026-12-10T09:00:59Z', shown: '<1m' },
        { expiresAt: '2026-12-10T08:55:00Z', shown: '<1m' },
        { expiresAt: 'not a time', shown: '' },
    ])('shows $expiresAt as "$shown", rounded down', ({ expiresAt, shown }) => {
        expect(approvalTimeLeft(expiresAt, NOW)).toBe(shown);
    });
});
