// Pins the chat contract as the chat service checks it: the start node declares chat_history and user_message (inside
// the Domain's `variables` when it has that shape), the end node's output map has reply. Unit layer: a pure function.
import { satisfiesChatContract } from './chat-contract.util';

const CHAT_READY_START = { chat_history: [], user_message: 'Our city library has opened a new reading room.' };
const CHAT_READY_END = { reply: 'variables.reply' };

describe('satisfiesChatContract', () => {
    it.each<{ case: string; start: Record<string, unknown>; end: Record<string, unknown>; expected: boolean }>([
        { case: 'both start names and reply', start: CHAT_READY_START, end: CHAT_READY_END, expected: true },
        {
            case: 'both start names inside the Domain shape, and reply',
            start: { variables: { chat_history: [], user_message: '' }, persistent_variables: {} },
            end: CHAT_READY_END,
            expected: true,
        },
        {
            case: 'a start without chat_history',
            start: { user_message: 'Our city library has opened a new reading room.' },
            end: CHAT_READY_END,
            expected: false,
        },
        { case: 'a start without user_message', start: { chat_history: [] }, end: CHAT_READY_END, expected: false },
        {
            case: 'an end without reply',
            start: CHAT_READY_START,
            end: { summary: 'variables.summary' },
            expected: false,
        },
    ])('is $expected for $case', ({ start, end, expected }) => {
        expect(satisfiesChatContract(start, end)).toBe(expected);
    });
});
