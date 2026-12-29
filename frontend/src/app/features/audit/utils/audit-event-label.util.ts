import { AuditSessionEvent, AuditSessionInitiator } from '../models/audit-session.models';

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

const TRIGGER_TYPE_LABELS = new Map<string, string>([['dispatched_by_flow', 'FLOW']]);

function humanize(value: string): string {
    const spaced = value.replaceAll('_', ' ');
    return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

export function auditEventLabel(event: AuditSessionEvent): string | null {
    const messageType = event.details?.['message_type'];
    if (event.kind !== 'event' || typeof messageType !== 'string' || messageType.trim() === '') {
        return null;
    }
    const type = messageType.trim();
    return EVENT_TYPE_LABELS.get(type) ?? humanize(type);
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

export function auditInitiatorLabel(event: AuditSessionEvent): string {
    const initiator = event.details?.['initiator'] as AuditSessionInitiator | undefined;
    if (event.kind !== 'session') {
        return event.started_by ?? '';
    }
    if (!initiator) {
        return '';
    }
    const triggerType = TRIGGER_TYPE_LABELS.get(initiator.trigger_type) ?? humanize(initiator.trigger_type);
    const trigger = [triggerType, initiator.trigger_node_name, initiator.trigger_flow_name].filter(Boolean).join(' · ');
    const via = initiator.trigger_type === 'manual' ? undefined : trigger;
    const apiKey = `API key "${initiator.api_key_name ?? ''}"`;
    switch (initiator.kind) {
        case 'user':
            return [via, initiator.user_email].filter(Boolean).join(' · ');
        case 'api_key_user':
            return [via, apiKey, initiator.user_email].filter(Boolean).join(' · ');
        case 'api_key_system':
            return [via, apiKey, 'system'].filter(Boolean).join(' · ');
        case 'plugin':
            return [via, `Plugin ${initiator.plugin_identifier ?? ''}`, initiator.user_email]
                .filter(Boolean)
                .join(' · ');
        default:
            return trigger;
    }
}
