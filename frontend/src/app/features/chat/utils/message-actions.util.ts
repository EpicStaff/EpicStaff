import { ChatOperatorMessage } from '../models/chat.model';

/** The bot actions the thread shows, each type in its own group under the message. */
export type MessageActionType = 'button' | 'link' | 'prompt';

/**
 * What one of a bot message's actions becomes under it, as the widget shows it to a visitor: a reply to send (a prompt,
 * or a button the widget answers with its text), a link to open, or a control with nothing to do here (another button
 * action, a link without an http(s) URL). `type` is the group it shows in; `source` is the action as the bot sent it.
 */
export type MessageActionControl = { type: MessageActionType; source: Record<string, unknown> } & (
    | { kind: 'send'; text: string; action?: Record<string, unknown> }
    | { kind: 'link'; text: string; url: string }
    | { kind: 'inert'; text: string }
);

/** One group of a bot message's controls, row by row: the buttons in a row per `sequence`, links and prompts in one. */
export interface MessageActionGroup {
    type: MessageActionType;
    rows: MessageActionControl[][];
}

// The button actions the widget answers by sending the button's text, with the button as the message's `action`.
const SENDING_BUTTON_ACTIONS: ReadonlySet<unknown> = new Set(['sendAction', 'sendButtonTextWithParams']);
// A test chat's action tooltip shows this much of the action's JSON; Raw data has all of it.
const ACTION_JSON_HINT_LENGTH = 300;
// Two no-break spaces a level: the tooltip wraps as `pre-line`, which keeps the line breaks but drops leading spaces.
const ACTION_JSON_INDENT = '\u00a0\u00a0';

/**
 * A bot message's controls in the widget's groups, top to bottom: buttons, links, prompts; a group with none is left
 * out. Forms, date pickers, other types and textless items get no control.
 */
export function messageActionGroups(actions: unknown[] | null): MessageActionGroup[] {
    const controls = messageActionControls(actions);
    const ofType = (type: MessageActionType): MessageActionControl[] =>
        controls.filter((control) => control.type === type);
    const groups: MessageActionGroup[] = [
        { type: 'button', rows: sequenceRows(ofType('button')) },
        { type: 'link', rows: [ofType('link')] },
        { type: 'prompt', rows: [ofType('prompt')] },
    ];
    return groups.filter(({ rows }) => rows.some((row) => row.length > 0));
}

/**
 * An action as the bot sent it, as indented JSON for its tooltip; past 300 characters, cut with "…". Counted in code
 * points, so the cut never splits an emoji's surrogate pair.
 */
export function actionJsonHint(action: Record<string, unknown>): string {
    const json = JSON.stringify(action, null, ACTION_JSON_INDENT);
    const characters = Array.from(json);
    return characters.length > ACTION_JSON_HINT_LENGTH
        ? `${characters.slice(0, ACTION_JSON_HINT_LENGTH).join('')}…`
        : json;
}

/**
 * The bot reply the visitor can still answer with its actions: the newest assistant message, unless a visitor or
 * operator message came after it (system lines do not count); null when there is none.
 */
export function latestBotReplyId(messages: readonly ChatOperatorMessage[]): string | null {
    for (let index = messages.length - 1; index >= 0; index--) {
        const { id, role } = messages[index];
        if (role === 'assistant') return id;
        if (role !== 'system') return null;
    }
    return null;
}

// The controls for a bot message's actions, in order.
function messageActionControls(actions: unknown[] | null): MessageActionControl[] {
    return (actions ?? []).flatMap((source): MessageActionControl[] => {
        if (!isPlainObject(source)) return [];
        const { type, text } = source;
        if (typeof text !== 'string' || text === '') return [];
        if (type === 'prompt') return [{ type: 'prompt', source, kind: 'send', text }];
        if (type === 'button') {
            return [
                SENDING_BUTTON_ACTIONS.has(source['action'])
                    ? { type: 'button', source, kind: 'send', text, action: actionReply(source, text) }
                    : { type: 'button', source, kind: 'inert', text },
            ];
        }
        if (type === 'link') {
            const url = linkUrl(source);
            return [
                url ? { type: 'link', source, kind: 'link', text, url } : { type: 'link', source, kind: 'inert', text },
            ];
        }
        return [];
    });
}

// The widget's button rows: one per `sequence` (missing or null: 1) read as text, in the order of their sequences, each
// row's buttons in the actions' order. A Map, not the widget's plain object, so no sequence can name a prototype key.
function sequenceRows(buttons: MessageActionControl[]): MessageActionControl[][] {
    const rows = new Map<string, MessageActionControl[]>();
    for (const button of buttons) {
        const sequence = String(button.source['sequence'] ?? 1);
        const row = rows.get(sequence);
        if (row) row.push(button);
        else rows.set(sequence, [button]);
    }
    return [...rows].sort(([left], [right]) => compareSequences(left, right)).map(([, row]) => row);
}

// As numbers when both read as one, else as text, as the widget orders its rows.
function compareSequences(left: string, right: string): number {
    const leftNumber = Number(left);
    const rightNumber = Number(right);
    if (Number.isNaN(leftNumber) || Number.isNaN(rightNumber)) return left.localeCompare(right);
    return leftNumber - rightNumber;
}

// What the widget sends back as the message's `action`: the button's identity, and its params only when it has any.
function actionReply(button: Record<string, unknown>, text: string): Record<string, unknown> {
    const { params } = button;
    return {
        type: button['type'],
        action: button['action'],
        text,
        ...(isPlainObject(params) && Object.keys(params).length > 0 ? { params } : {}),
    };
}

// The link's `params.url`, else (also when that is empty) its `url`, as the widget reads them, when that is an absolute
// http(s) URL; anything else opens nothing. The parsed form goes out, so the href is exactly what was checked.
function linkUrl(link: Record<string, unknown>): string | null {
    const params = link['params'];
    const url = (isPlainObject(params) ? params['url'] : undefined) || link['url'];
    if (typeof url !== 'string') return null;
    try {
        const { protocol, href } = new URL(url);
        return protocol === 'http:' || protocol === 'https:' ? href : null;
    } catch {
        return null;
    }
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}
