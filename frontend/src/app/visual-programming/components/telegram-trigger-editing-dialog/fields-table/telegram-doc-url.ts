const TELEGRAM_BOT_API_BASE = 'https://core.telegram.org/bots/api';
const AVAILABLE_TYPES_ANCHOR = `${TELEGRAM_BOT_API_BASE}#available-types`;

const SCALAR_TYPES = new Set(['integer', 'string', 'boolean', 'true', 'float']);

const ARRAY_PATTERN = /^Array\[(.+)\]$/i;

/**
 * Return the Telegram Bot API documentation URL for a given field type.
 *
 * Unwraps nested `Array[...]` wrappers, routes scalars to the shared
 * `#available-types` anchor, and sends every other complex type to its
 * lower-cased object anchor on the Telegram Bot API page.
 */
export function telegramDocUrl(type: string): string {
    const trimmed = type.trim();

    const arrayMatch = ARRAY_PATTERN.exec(trimmed);
    if (arrayMatch) {
        return telegramDocUrl(arrayMatch[1]);
    }

    if (SCALAR_TYPES.has(trimmed.toLowerCase())) {
        return AVAILABLE_TYPES_ANCHOR;
    }

    return `${TELEGRAM_BOT_API_BASE}#${trimmed.toLowerCase()}`;
}
