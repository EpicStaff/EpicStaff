import { ChatConversation } from '../models/chat.model';
import { sectionOfConversation } from './conversation-section.util';

const MESSAGE_AT = '2026-10-12T14:24:00.000000Z';
const HANDOFF_AT = '2026-10-12T14:20:00.000000Z';

const conversation = (overrides: Partial<ChatConversation>): ChatConversation => ({
    id: 'c-1',
    binding_id: 'b-1',
    mode: 'bot',
    state: 'idle',
    is_test: false,
    assigned_operator_id: null,
    tokens_used: 0,
    turns: 0,
    tokens_today: 0,
    turns_today: 0,
    last_message_at: null,
    last_message_preview: '',
    handoff_reason: '',
    handoff_at: null,
    claimed_at: null,
    visitor_number: 1,
    chat_user_id: null,
    assigned_operator_name: null,
    last_message_role: 'user',
    last_message_author_user_id: null,
    last_message_author_name: null,
    visitor_waiting_since: null,
    status: 'open',
    close_reason: null,
    closed_at: null,
    closed_by_user_id: null,
    closed_by_name: null,
    ...overrides,
});

describe('sectionOfConversation', () => {
    it('files a conversation by who must answer, keeping tests apart', () => {
        const waiting = { mode: 'awaiting_human' as const, handoff_at: HANDOFF_AT, visitor_waiting_since: HANDOFF_AT };
        const takenOver = {
            mode: 'human' as const,
            handoff_at: HANDOFF_AT,
            assigned_operator_id: 7,
            last_message_at: MESSAGE_AT,
        };
        expect(sectionOfConversation(conversation(waiting))).toBe('waiting');
        expect(sectionOfConversation(conversation({ ...takenOver, visitor_waiting_since: MESSAGE_AT }))).toBe(
            'waiting'
        );
        expect(sectionOfConversation(conversation(takenOver))).toBe('in_progress');
        expect(sectionOfConversation(conversation({ last_message_at: MESSAGE_AT }))).toBe('bot');
        expect(sectionOfConversation(conversation({ status: 'closed', last_message_at: MESSAGE_AT }))).toBe('closed');
        expect(
            sectionOfConversation(
                conversation({ is_test: true, visitor_waiting_since: MESSAGE_AT, last_message_at: MESSAGE_AT })
            )
        ).toBe('test_open');
        expect(
            sectionOfConversation(conversation({ is_test: true, status: 'closed', last_message_at: MESSAGE_AT }))
        ).toBe('test_closed');
    });

    // The server lists a conversation nowhere until its first message, outside Waiting: so does the column.
    it('files nothing outside Waiting before the first message', () => {
        expect(sectionOfConversation(conversation({}))).toBeNull();
        expect(sectionOfConversation(conversation({ status: 'closed' }))).toBeNull();
        expect(
            sectionOfConversation(conversation({ mode: 'human', handoff_at: HANDOFF_AT, assigned_operator_id: 7 }))
        ).toBeNull();
        expect(sectionOfConversation(conversation({ is_test: true }))).toBeNull();
    });
});
