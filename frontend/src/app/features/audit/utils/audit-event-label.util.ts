import { AuditSessionEvent } from '../models/audit-session.models';

const EVENT_TYPE_LABELS = new Map<string, string>([
    ['start', 'Start'],
    ['finish', 'Finish'],
    ['python', 'Python'],
    ['python_stream', 'Stream'],
    ['error', 'Error'],
    ['llm', 'LLM'],
    ['condition_group', 'Condition'],
    ['condition_group_manipulation', 'Condition update'],
    ['classification_prompt', 'Classification prompt'],
    ['agent_node_stream', 'Agent step'],
    ['task_node_stream', 'Task step'],
    ['extracted_chunks', 'Chunks'],
    ['subgraph_start', 'Subgraph start'],
    ['subgraph_finish', 'Subgraph finish'],
    ['subgraph_dispatch', 'Subflow dispatch'],
    ['session_start', 'Session start'],
    ['session_end', 'Session end'],
]);

function humanize(value: string): string {
    const spaced = value.replaceAll('_', ' ');
    return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

// "Model call · gpt-4o (openai) · temperature: 0.5"; null for other events and for older ones without a model
function modelCallLabel(details: AuditSessionEvent['details']): string | null {
    const data = details?.['data'];
    if (details?.['event'] !== 'llm_request' || !isPlainObject(data)) {
        return null;
    }
    const { model, provider, settings } = data;
    if (typeof model !== 'string' || model === '') {
        return null;
    }
    const parts = ['Model call', typeof provider === 'string' && provider !== '' ? `${model} (${provider})` : model];
    if (isPlainObject(settings) && Object.keys(settings).length > 0) {
        const entries = Object.entries(settings).map(
            ([name, value]) => `${name}: ${typeof value === 'string' ? value : JSON.stringify(value)}`
        );
        parts.push(entries.join(', '));
    }
    return parts.join(' · ');
}

export function auditEventLabel(event: AuditSessionEvent): string | null {
    const messageType = event.details?.['message_type'];
    if (event.kind !== 'event' || typeof messageType !== 'string' || messageType.trim() === '') {
        return null;
    }
    const type = messageType.trim();
    return modelCallLabel(event.details) ?? EVENT_TYPE_LABELS.get(type) ?? humanize(type);
}

// FILE_EXTRACTOR → "File extractor"
export function auditNodeTypeLabel(nodeType: string): string {
    return humanize(nodeType.toLowerCase());
}

export function auditNameLabel(event: AuditSessionEvent): string | null {
    const label = auditEventLabel(event);
    if (label === null || event.name.toLowerCase().includes(label.toLowerCase())) {
        return null;
    }
    return label;
}
