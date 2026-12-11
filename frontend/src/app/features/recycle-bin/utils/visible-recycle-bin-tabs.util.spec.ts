import { ActionCode, ResourceCode } from '@shared/models';

import { CanFunction } from '../models/recycle-bin.model';
import { visibleRecycleBinTabs } from './visible-recycle-bin-tabs.util';

function canFrom(grants: [ResourceCode, ActionCode][]): CanFunction {
    return (resource, action) =>
        grants.some(([grantedResource, grantedAction]) => grantedResource === resource && grantedAction === action);
}

function visibleKeys(can: CanFunction, isRealtimeEnabled = true): string[] {
    return visibleRecycleBinTabs(can, isRealtimeEnabled).map((tab) => tab.key);
}

describe('visibleRecycleBinTabs', () => {
    it.each([
        [ResourceCode.Flows, 'flows'],
        [ResourceCode.Agents, 'agents'],
        [ResourceCode.Surfaces, 'surfaces'],
        [ResourceCode.Tools, 'tools'],
        [ResourceCode.Files, 'files'],
        [ResourceCode.KnowledgeSources, 'knowledge-sources'],
        [ResourceCode.KeyValueTables, 'key-value-tables'],
        [ResourceCode.Secrets, 'secrets'],
        [ResourceCode.Voice, 'voice-channels'],
        [ResourceCode.Webhooks, 'webhook-triggers'],
    ])('shows a tab only with READ on its resource (%s)', (resource, key) => {
        expect(visibleKeys(canFrom([[resource, ActionCode.Read]]))).toEqual([key]);
        expect(
            visibleKeys(
                canFrom([
                    [resource, ActionCode.Create],
                    [resource, ActionCode.Delete],
                ])
            )
        ).toEqual([]);
    });

    it('hides Voice channels while voice is off, whatever the access to voice', () => {
        const can = canFrom([
            [ResourceCode.Voice, ActionCode.Read],
            [ResourceCode.Webhooks, ActionCode.Read],
        ]);

        expect(visibleKeys(can, true)).toEqual(['voice-channels', 'webhook-triggers']);
        expect(visibleKeys(can, false)).toEqual(['webhook-triggers']);
    });
});
