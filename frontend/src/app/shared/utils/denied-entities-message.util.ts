import type { DeniedEntitiesErrorContext, DeniedEntity, EntityKind } from '@shared/models';

import { extractApiErrors, extractErrorCode } from './http-error.util';

const ENTITY_KIND_LABELS: Readonly<Record<EntityKind, string>> = {
    flow: 'Flow',
    agent: 'Agent',
    python_tool: 'Python tool',
    mcp_tool: 'MCP tool',
    knowledge_source: 'Knowledge source',
    secret: 'Secret',
    file: 'File',
};

const HIDDEN_ITEMS_PHRASE = "you can't see";
const MORE_ITEMS_PATTERN = /\band \d+ more\b/;
const LIST_INTRODUCTION = 'Not allowed:';

/** A refusal on items as its error reports it: the sentence (`detail`, null when none) and the items (`context`). */
export interface EntityRefusal extends DeniedEntitiesErrorContext {
    message: string | null;
}

/**
 * The sentence that tells the user about a 403 refusal on items (a failed request, read from its error envelope);
 * see {@link formatRefusal}. `fallback` stands in for an error without a sentence.
 */
export function formatDeniedEntitiesMessage(error: unknown, fallback = 'Forbidden'): string {
    return formatRefusal(readRefusal(error), fallback);
}

/**
 * The sentence for a refusal: its `message`, then "Not allowed:" and the refused items it names (`denied_entities`),
 * then "… and N more" (`more_denied_count`, visible items past the backend's list limit), then "and N you can't see"
 * (`hidden_denied_count`). A refusal whose `message` already names an item, the "and N more" part or the hidden ones
 * is not told twice. `fallback` stands in for a refusal without a message.
 */
export function formatRefusal(refusal: EntityRefusal, fallback = 'Forbidden'): string {
    const message = refusal.message?.trim() || fallback;
    const untold = refusal.denied_entities.filter((entity) => !message.includes(`"${entity.name}"`));
    // An item refused several actions is listed once per action; the reader sees it once.
    const names = [...new Set(untold.map(entityLabel))];
    const hiddenCount = message.includes(HIDDEN_ITEMS_PHRASE) ? 0 : refusal.hidden_denied_count;
    if (!names.length && !hiddenCount) return message;
    if (!names.length)
        return `${message} ${LIST_INTRODUCTION} ${hiddenCount} ${hiddenCount === 1 ? 'item' : 'items'} ${HIDDEN_ITEMS_PHRASE}.`;
    const moreCount = MORE_ITEMS_PATTERN.test(message) ? 0 : refusal.more_denied_count;
    const more = moreCount ? ` … and ${moreCount} more` : '';
    const hiddenLead = more ? ', and' : ' … and';
    const hidden = hiddenCount ? `${hiddenLead} ${hiddenCount} ${HIDDEN_ITEMS_PHRASE}` : '';
    return `${message} ${LIST_INTRODUCTION} ${names.join(', ')}${more}${hidden}.`;
}

/**
 * Refusals of a machine's file access list that its editor shows above the list: a file action the saver lacks
 * (403, items named) and a list too long for one storage credential (400 "Too many single files").
 */
const FILE_ACCESS_REFUSAL_CODES = new Set<string>(['entity_permission_denied', 'temporary_policy_too_large']);

/** The sentence a file access list shows for a refused save, or null when the error is not such a refusal. */
export function fileAccessRefusalMessage(error: unknown): string | null {
    const code = extractErrorCode(error);
    if (code === null || !FILE_ACCESS_REFUSAL_CODES.has(code)) return null;
    return formatDeniedEntitiesMessage(error);
}

/**
 * The refusal a failed request reports, from the first error of its envelope: the sentence from `detail`, the items
 * and counts from `context`. Empty (no message, no items) for anything else.
 */
export function readRefusal(error: unknown): EntityRefusal {
    const [first] = extractApiErrors(error);
    const context: Partial<Record<keyof DeniedEntitiesErrorContext, unknown>> = first?.context ?? {};
    const { denied_entities, hidden_denied_count, more_denied_count } = context;
    return {
        message: first?.detail || null,
        denied_entities: Array.isArray(denied_entities) ? (denied_entities as DeniedEntity[]) : [],
        hidden_denied_count: typeof hidden_denied_count === 'number' ? hidden_denied_count : 0,
        more_denied_count: typeof more_denied_count === 'number' ? more_denied_count : 0,
    };
}

function entityLabel(entity: DeniedEntity): string {
    return `${ENTITY_KIND_LABELS[entity.entity_type]} "${entity.name}"`;
}
