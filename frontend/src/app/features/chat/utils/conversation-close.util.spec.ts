import { ChatConversation } from '../models/chat.model';
import { closedSummary } from './conversation-close.util';

// Angular's en-US time format may put a narrow no-break space before AM/PM.
const plain = (text: string): string => text.replace(/\s+/g, ' ');

type Closed = Pick<ChatConversation, 'status' | 'close_reason' | 'closed_at' | 'closed_by_user_id' | 'closed_by_name'>;

describe('closedSummary', () => {
    it('tells a close today from an earlier day on the calendar of the display timezone', () => {
        // Now is 14:30 on 12 October in New York; 03:00 UTC that day is 23:00 the day before there.
        const now = Date.parse('2026-10-12T18:30:00Z');
        const lateLastNight: Closed = {
            status: 'closed',
            close_reason: 'ended',
            closed_at: '2026-10-12T03:00:00Z',
            closed_by_user_id: null,
            closed_by_name: null,
        };
        expect(plain(closedSummary(lateLastNight, 'support', 3, now, 'en-US', 'America/New_York'))).toContain(
            'Oct 11, 11:00 PM'
        );
        expect(plain(closedSummary(lateLastNight, 'support', 3, now, 'en-US', 'UTC'))).toMatch(/· 3:00 AM$/);
    });
});
