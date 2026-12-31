import { senderEntryKey } from '@shared/utils';

import { ChatBinding, ChatBindingInput, ChatBindingPatch } from '../models/chat.model';

// The bot API's allowed senders: the server checks the list against the mode, so they are always sent together.
const SENDER_KEYS = ['bot_source_mode', 'bot_allowed_source_cidrs'] as const;

/**
 * The server applies `exclude_unset`: send only what changed. Budgets are always finite numbers (decision 13). The
 * allowed senders go as a pair once either changed.
 */
export function bindingPatch(original: ChatBinding, values: ChatBindingInput): ChatBindingPatch {
    const patch: Record<string, unknown> = {};
    for (const key of Object.keys(values) as (keyof ChatBindingInput)[]) {
        if (comparable(key, original[key]) !== comparable(key, values[key])) patch[key] = values[key];
    }
    if (SENDER_KEYS.some((key) => key in patch)) {
        for (const key of SENDER_KEYS) patch[key] = values[key];
    }
    return patch as ChatBindingPatch;
}

/**
 * A value as compared with its edited copy. The server stores the allowed senders normalized (a single address with its
 * full-length prefix) and the form shows them as typed, so they are compared by what they name.
 */
function comparable(key: keyof ChatBindingInput, value: ChatBindingInput[keyof ChatBindingInput]): string {
    if (key === 'bot_allowed_source_cidrs' && Array.isArray(value)) {
        return JSON.stringify(value.map((entry: string) => senderEntryKey(entry)));
    }
    return JSON.stringify(value);
}
