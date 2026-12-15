import { ChatSendKey } from '@shared/models';

/**
 * Whether a keydown in a chat message field sends the message. Ctrl+Enter (⌘+Enter on a Mac) always sends; the send
 * key decides only whether a plain Enter sends too. With `enter` it does, and Shift+Enter is left to add a line; with
 * `ctrl_enter` a plain Enter is left to add a line. The Enter that confirms an IME composition picks a candidate, so it
 * never sends.
 *
 *  Enter,        'enter'      → true
 *  Ctrl+Enter,   'enter'      → true
 *  Shift+Enter,  'enter'      → false
 *  Enter,        'ctrl_enter' → false
 *  Ctrl+Enter,   'ctrl_enter' → true
 *  Shift+Enter,  'ctrl_enter' → false
 */
export function isChatSendKeydown(event: KeyboardEvent, sendKey: ChatSendKey): boolean {
    if (event.key !== 'Enter' || event.isComposing || event.shiftKey || event.altKey) return false;
    return event.ctrlKey || event.metaKey || sendKey === 'enter';
}

/**
 * The send key the user chose, one entry per key, as a hint shows it. Ctrl+Enter also sends with `enter`; a hint names
 * the chosen key only.
 *
 *  chatSendKeys('enter', false)      → ['Enter']
 *  chatSendKeys('ctrl_enter', false) → ['Ctrl', 'Enter']
 *  chatSendKeys('ctrl_enter', true)  → ['⌘', 'Enter']
 */
export function chatSendKeys(sendKey: ChatSendKey, isMac: boolean): readonly string[] {
    if (sendKey === 'enter') return ['Enter'];
    return [isMac ? '⌘' : 'Ctrl', 'Enter'];
}

/**
 * The send key the user chose as one label, for a tooltip or an option: joined with `+`, or run together after ⌘ as Mac
 * shortcuts are written.
 *
 *  chatSendKeyLabel('enter', false)      → 'Enter'
 *  chatSendKeyLabel('ctrl_enter', false) → 'Ctrl+Enter'
 *  chatSendKeyLabel('ctrl_enter', true)  → '⌘Enter'
 */
export function chatSendKeyLabel(sendKey: ChatSendKey, isMac: boolean): string {
    return chatSendKeys(sendKey, isMac).join(isMac ? '' : '+');
}
