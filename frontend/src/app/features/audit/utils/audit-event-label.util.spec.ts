import { AuditSessionEvent } from '../models/audit-session.models';
import { auditInitiatorLabel } from './audit-event-label.util';

function sessionEvent(
    initiator?: Record<string, unknown>,
    kind: AuditSessionEvent['kind'] = 'session'
): AuditSessionEvent {
    return { kind, details: initiator ? { initiator } : {} } as AuditSessionEvent;
}

describe('auditInitiatorLabel', () => {
    it('names the user who started the session', () => {
        const event = sessionEvent({ kind: 'user', trigger_type: 'manual', user_email: 'a@b.c' });
        expect(auditInitiatorLabel(event)).toBe('a@b.c');
    });

    it('names the API key and its owner', () => {
        const event = sessionEvent({
            kind: 'api_key_user',
            trigger_type: 'manual',
            api_key_name: 'CI',
            user_email: 'a@b.c',
        });
        expect(auditInitiatorLabel(event)).toBe('API key "CI" · a@b.c');
    });

    it('marks a system API key', () => {
        const event = sessionEvent({ kind: 'api_key_system', trigger_type: 'manual', api_key_name: 'sys' });
        expect(auditInitiatorLabel(event)).toBe('API key "sys" · system');
    });

    it('names the trigger type and its node', () => {
        const event = sessionEvent({ kind: 'trigger', trigger_type: 'webhook', trigger_node_name: 'Orders hook' });
        expect(auditInitiatorLabel(event)).toBe('Webhook · Orders hook');
    });

    it('adds how a user-started session was triggered when it was not a manual run', () => {
        const event = sessionEvent({ kind: 'user', trigger_type: 'dispatched_by_flow', user_email: 'a@b.c' });
        expect(auditInitiatorLabel(event)).toBe('FLOW · a@b.c');
    });

    it('names the flow that triggered the session', () => {
        const event = sessionEvent({
            kind: 'user',
            trigger_type: 'dispatched_by_flow',
            trigger_flow_name: 'Orders',
            user_email: 'a@b.c',
        });
        expect(auditInitiatorLabel(event)).toBe('FLOW · Orders · a@b.c');
    });

    it('is empty for sessions recorded before the initiator existed', () => {
        expect(auditInitiatorLabel(sessionEvent())).toBe('');
    });

    it('shows who started the session on node and event rows', () => {
        expect(auditInitiatorLabel({ ...sessionEvent(undefined, 'node'), started_by: 'a@b.c' })).toBe('a@b.c');
        expect(auditInitiatorLabel({ ...sessionEvent(undefined, 'event'), started_by: 'a@b.c' })).toBe('a@b.c');
        expect(auditInitiatorLabel(sessionEvent(undefined, 'node'))).toBe('');
    });
});
