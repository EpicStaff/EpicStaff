import { conversationTime, deskRulesOf } from './conversation-row.util';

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

describe('conversationTime in the display timezone', () => {
    // Angular's en-US time format may put a narrow no-break space before AM/PM.
    const plain = (text: string): string => text.replace(/\s+/g, ' ');
    // 18:00 UTC on Monday 12 October 2026: 03:00 on Tuesday 13 October in Tokyo.
    const october12 = Date.parse('2026-10-12T18:00:00Z');
    const january20 = Date.parse('2026-01-20T12:00:00Z');

    it.each([
        // 23:00 on Monday in Tokyo, the evening before.
        ['2026-10-12T14:00:00Z', october12, 'Asia/Tokyo', 'Yesterday'],
        ['2026-10-12T14:00:00Z', october12, 'UTC', '2:00 PM'],
        ['2026-10-12T16:30:00Z', october12, 'Asia/Tokyo', '1:30 AM'],
        // 23:00 on 31 December 2025 in New York is already 2026 in UTC.
        ['2026-01-01T04:00:00Z', january20, 'America/New_York', 'Dec 31, 2025'],
        ['2026-01-01T04:00:00Z', january20, 'UTC', 'Jan 1'],
    ])('shows %s (now %s) in %s as %s', (sent, now, zone, expected) => {
        expect(plain(conversationTime(sent, now, 'en-US', zone))).toBe(expected);
    });
});
