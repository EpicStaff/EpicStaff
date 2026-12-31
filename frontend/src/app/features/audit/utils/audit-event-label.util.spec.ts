import { AuditSessionEvent } from '../models/audit-session.models';
import { auditNameLabel } from './audit-event-label.util';

function llmRequestEvent(messageType: string, data: Record<string, unknown>): AuditSessionEvent {
    return {
        id: 'event-1',
        parent_id: 'node-1',
        session_id: 1,
        session_message_id: null,
        kind: 'event',
        status: null,
        name: 'Support',
        flow_name: 'Support flow',
        node_type: 'AGENT',
        input: null,
        output: null,
        error: null,
        details: { message_type: messageType, event: 'llm_request', data },
        event_time: '2026-01-01T00:00:00Z',
        record_time: null,
        ord_id: 1,
        filter_matched: true,
    };
}

describe('auditNameLabel for a model call', () => {
    const settings = { temperature: 0.5, max_tokens: 1000 };

    it.each([
        {
            case: 'model, provider and settings',
            messageType: 'agent_node_stream',
            data: { provider: 'openai', model: 'gpt-4o', settings },
            expected: 'Model call · gpt-4o (openai) · temperature: 0.5, max_tokens: 1000',
        },
        {
            case: 'object and array values as JSON',
            messageType: 'task_node_stream',
            data: { provider: 'openai', model: 'gpt-4o', settings: { tool_choice: { type: 'auto' }, stop: ['END'] } },
            expected: 'Model call · gpt-4o (openai) · tool_choice: {"type":"auto"}, stop: ["END"]',
        },
        {
            case: 'no settings',
            messageType: 'agent_node_stream',
            data: { provider: 'openai', model: 'gpt-4o', settings: {} },
            expected: 'Model call · gpt-4o (openai)',
        },
        {
            case: 'no provider',
            messageType: 'agent_node_stream',
            data: { model: 'gpt-4o', settings },
            expected: 'Model call · gpt-4o · temperature: 0.5, max_tokens: 1000',
        },
        {
            case: 'an older agent event without a model',
            messageType: 'agent_node_stream',
            data: { llm_call: 1, messages: [] },
            expected: 'Agent step',
        },
        {
            case: 'an older task event without a model',
            messageType: 'task_node_stream',
            data: { llm_call: 1, messages: [] },
            expected: 'Task step',
        },
    ])('shows $case', ({ messageType, data, expected }) => {
        expect(auditNameLabel(llmRequestEvent(messageType, data))).toBe(expected);
    });
});
