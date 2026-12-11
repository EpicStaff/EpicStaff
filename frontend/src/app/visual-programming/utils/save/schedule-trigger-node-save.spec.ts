import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { ProfileService } from '../../../services/auth/profile.service';
import { memberOf, ORGANIZATION_A } from '../../../services/auth/testing/current-user-fixtures';
import { FlowModel } from '../../core/models/flow.model';
import { NodeFactoryService } from '../../services/node-factory.service';
import { buildUuidToBackendIdMap, getConnectionDiff, getNodeDiff } from './diff';
import { buildBulkSavePayload } from './payload';

describe('saving a schedule trigger node just dropped on the canvas', () => {
    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
    });

    it('sends an inactive one-time schedule starting at its proposed time', () => {
        // Only the clock is faked: faking Intl too would hide the browser-zone stub below from the code.
        vi.useFakeTimers({ toFake: ['Date'] });
        vi.setSystemTime(new Date(2026, 9, 23, 12, 41, 7));
        // A browser in Kyiv, and a flow with no zone of its own: the new schedule runs in the browser's zone.
        const resolvedOptions = Intl.DateTimeFormat.prototype.resolvedOptions;
        vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockImplementation(function (
            this: Intl.DateTimeFormat
        ) {
            return { ...resolvedOptions.call(this), timeZone: 'Europe/Kyiv' };
        });
        TestBed.configureTestingModule({
            providers: [{ provide: ProfileService, useValue: { currentUserSignal: signal(memberOf(ORGANIZATION_A)) } }],
        });
        const node = TestBed.inject(NodeFactoryService).createNode(NodeType.SCHEDULE_TRIGGER);
        const previous: FlowModel = { nodes: [], connections: [] };
        const current: FlowModel = { nodes: [node], connections: [] };
        const idMap = buildUuidToBackendIdMap(current.nodes);

        const payload = buildBulkSavePayload(
            1,
            getNodeDiff(previous, current),
            getConnectionDiff(previous, current, idMap),
            current,
            idMap,
            0
        );

        const [sent] = payload['schedule_trigger_node_list'] as Record<string, unknown>[];
        expect(sent['node_name']).toBe('Once on 23 Oct 2026 at 13-00');
        expect(sent['is_active']).toBe(false);
        expect(sent['schedule']).toEqual({
            run_mode: 'once',
            start_date_time: '2026-10-23T13:00:00',
            interval: null,
            end: { type: 'never', date_time: null, max_runs: null },
            timezone: 'Europe/Kyiv',
        });
    });
});
