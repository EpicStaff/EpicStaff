/**
 * The field labels the API puts in front of a field's message (`base_url: …`, nested `python_code: secret_ids: …`),
 * at the start of the text or after the "; " that joins several messages.
 */
const FIELD_PREFIX = /(^|; )((?:[a-z][a-z0-9_]*: )+)/g;
const FIELD_LABEL = /([a-z][a-z0-9_]*): /g;

/** Words of a field name written as acronyms; matched whole, between underscores. */
const ACRONYMS: ReadonlyMap<string, string> = new Map([
    ['api', 'API'],
    ['url', 'URL'],
    ['llm', 'LLM'],
    ['id', 'ID'],
]);

/**
 * Fields whose label on screen is not their API name in words. The two sender fields of a webhook trigger are one
 * control on screen, "Allowed senders", so a refusal of either names that control.
 * The auth kind of a webhook trigger is the "Auth strategy" control on screen.
 */
const FIELD_LABELS: ReadonlyMap<string, string> = new Map([
    ['allowed_source_cidrs', 'Allowed senders'],
    ['source_mode', 'Allowed senders'],
    ['auth_kind', 'Auth strategy'],
]);

/**
 * Reads a server error message as a sentence: each leading field label becomes words (`api_key_secret_id:` →
 * `API key secret:`, `base_url:` → `Base URL:`), and the first letter is capitalised. Nothing else in the message
 * changes case.
 */
export function humanizeErrorMessage(message: string | null | undefined): string {
    if (!message) return '';
    const labelled = message.replace(
        FIELD_PREFIX,
        (_match, start: string, prefix: string) =>
            start + prefix.replace(FIELD_LABEL, (_label, field: string) => `${fieldLabel(field)}: `)
    );
    return capitalize(labelled);
}

function fieldLabel(field: string): string {
    const label = FIELD_LABELS.get(field);
    if (label) return label;
    const words = field.replace(/_id$/, '').split('_');
    return capitalize(words.map((word) => ACRONYMS.get(word) ?? word).join(' '));
}

function capitalize(text: string): string {
    return text.charAt(0).toUpperCase() + text.slice(1);
}
