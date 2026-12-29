import { AuditSessionEvent } from '../models/audit-session.models';
import { buildAuditRows } from './build-audit-rows.util';

function auditEvent(fields: Partial<AuditSessionEvent>): AuditSessionEvent {
    return { parent_id: '', node_type: '', name: '', event_time: '', details: {}, ...fields } as AuditSessionEvent;
}

describe('buildAuditRows', () => {
    it("repeats the session's started by label on its node and event rows", () => {
        const rows = buildAuditRows([
            auditEvent({
                id: 's',
                kind: 'session',
                started_by: 'a@b.c',
                details: {
                    initiator: {
                        kind: 'user',
                        trigger_type: 'dispatched_by_flow',
                        trigger_flow_name: 'Parent',
                        user_email: 'a@b.c',
                    },
                },
            }),
            auditEvent({ id: 'n', parent_id: 's', kind: 'node', started_by: 'a@b.c' }),
            auditEvent({ id: 'e', parent_id: 'n', kind: 'event', started_by: 'a@b.c' }),
        ]);

        expect(rows.map((row) => row.initiatorLabel)).toEqual([
            'FLOW · Parent · a@b.c',
            'FLOW · Parent · a@b.c',
            'FLOW · Parent · a@b.c',
        ]);
    });

    it('shows who started the session on an event whose session is not in the results', () => {
        const rows = buildAuditRows([auditEvent({ id: 'e', parent_id: 'n', kind: 'event', started_by: 'a@b.c' })]);

        expect(rows[0].initiatorLabel).toBe('a@b.c');
    });
});
