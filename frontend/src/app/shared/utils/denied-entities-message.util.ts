import type { DeniedEntitiesErrorBody, DeniedEntity, EntityKind } from '@shared/models';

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
const LIST_INTRODUCTION = 'Not allowed:';

/**
 * The sentence that tells the user about a 403 refusal on items: the envelope's `message`, then "Not allowed:" and
 * the refused items it names (`denied_entities`), then "… and N you can't see" (`hidden_denied_count`). A refusal whose `message`
 * already names an item or the hidden ones is not told twice. `fallback` stands in for a body without a message.
 */
export function formatDeniedEntitiesMessage(body: unknown, fallback = 'Forbidden'): string {
    const refusal = readRefusal(body);
    const message = refusal.message?.trim() || fallback;
    const untold = refusal.denied_entities.filter((entity) => !message.includes(`"${entity.name}"`));
    // An item refused several actions is listed once per action; the reader sees it once.
    const names = [...new Set(untold.map(entityLabel))];
    const hiddenCount = message.includes(HIDDEN_ITEMS_PHRASE) ? 0 : refusal.hidden_denied_count;
    if (!names.length && !hiddenCount) return message;
    if (!names.length)
        return `${message} ${LIST_INTRODUCTION} ${hiddenCount} ${hiddenCount === 1 ? 'item' : 'items'} ${HIDDEN_ITEMS_PHRASE}.`;
    const hidden = hiddenCount ? ` … and ${hiddenCount} ${HIDDEN_ITEMS_PHRASE}` : '';
    return `${message} ${LIST_INTRODUCTION} ${names.join(', ')}${hidden}.`;
}

function entityLabel(entity: DeniedEntity): string {
    return `${ENTITY_KIND_LABELS[entity.entity_type]} "${entity.name}"`;
}

function readRefusal(body: unknown): Pick<DeniedEntitiesErrorBody, 'denied_entities' | 'hidden_denied_count'> & {
    message?: string;
} {
    if (typeof body !== 'object' || body === null) return { denied_entities: [], hidden_denied_count: 0 };
    const { message, denied_entities, hidden_denied_count } = body as Partial<DeniedEntitiesErrorBody>;
    return {
        message: typeof message === 'string' ? message : undefined,
        denied_entities: Array.isArray(denied_entities) ? denied_entities : [],
        hidden_denied_count: typeof hidden_denied_count === 'number' ? hidden_denied_count : 0,
    };
}
