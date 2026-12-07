import { ChatSendKey } from '@shared/models';

import { isChatSendKeydown } from './chat-send-key.util';

describe('isChatSendKeydown', () => {
    it.each<{ keys: string; init: KeyboardEventInit; sendKey: ChatSendKey; sends: boolean }>([
        { keys: 'Enter', init: { key: 'Enter' }, sendKey: 'enter', sends: true },
        { keys: 'Shift+Enter', init: { key: 'Enter', shiftKey: true }, sendKey: 'enter', sends: false },
        { keys: 'Ctrl+Enter', init: { key: 'Enter', ctrlKey: true }, sendKey: 'enter', sends: true },
        { keys: '⌘+Enter', init: { key: 'Enter', metaKey: true }, sendKey: 'enter', sends: true },
        { keys: 'Alt+Enter', init: { key: 'Enter', altKey: true }, sendKey: 'enter', sends: false },
        { keys: 'an IME-confirming Enter', init: { key: 'Enter', isComposing: true }, sendKey: 'enter', sends: false },
        { keys: 'a letter', init: { key: 'a' }, sendKey: 'enter', sends: false },
        { keys: 'Enter', init: { key: 'Enter' }, sendKey: 'ctrl_enter', sends: false },
        { keys: 'Ctrl+Enter', init: { key: 'Enter', ctrlKey: true }, sendKey: 'ctrl_enter', sends: true },
        { keys: '⌘+Enter', init: { key: 'Enter', metaKey: true }, sendKey: 'ctrl_enter', sends: true },
        { keys: 'Shift+Enter', init: { key: 'Enter', shiftKey: true }, sendKey: 'ctrl_enter', sends: false },
        { keys: 'Alt+Enter', init: { key: 'Enter', altKey: true }, sendKey: 'ctrl_enter', sends: false },
        {
            keys: 'Ctrl+Shift+Enter',
            init: { key: 'Enter', ctrlKey: true, shiftKey: true },
            sendKey: 'ctrl_enter',
            sends: false,
        },
        {
            keys: 'an IME-confirming Ctrl+Enter',
            init: { key: 'Enter', ctrlKey: true, isComposing: true },
            sendKey: 'ctrl_enter',
            sends: false,
        },
        { keys: 'Ctrl+S', init: { key: 's', ctrlKey: true }, sendKey: 'ctrl_enter', sends: false },
    ])('$keys with $sendKey as the send key sends: $sends', ({ init, sendKey, sends }) => {
        expect(isChatSendKeydown(new KeyboardEvent('keydown', init), sendKey)).toBe(sends);
    });
});
