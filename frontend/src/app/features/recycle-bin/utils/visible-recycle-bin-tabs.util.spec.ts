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
    it.each<[ResourceCode, string[]]>([
        // Flow versions sit right after Flows and share its permission.
        [ResourceCode.Flows, ['flows', 'flow-versions']],
        [ResourceCode.Agents, ['agents']],
        [ResourceCode.Surfaces, ['surfaces']],
        [ResourceCode.Tools, ['tools']],
        [ResourceCode.Venvs, ['virtual-environments']],
        [ResourceCode.Files, ['files']],
        [ResourceCode.KnowledgeSources, ['knowledge-sources']],
        [ResourceCode.KeyValueTables, ['key-value-tables']],
        [ResourceCode.Secrets, ['secrets']],
        [ResourceCode.Voice, ['voice-channels']],
        [ResourceCode.Webhooks, ['webhook-triggers']],
    ])('shows tabs only with READ on their resource (%s)', (resource, keys) => {
        expect(visibleKeys(canFrom([[resource, ActionCode.Read]]))).toEqual(keys);
        expect(
            visibleKeys(
                canFrom([
                    [resource, ActionCode.Create],
                    [resource, ActionCode.Delete],
                ])
            )
        ).toEqual([]);
    });

    it('places Virtual environments right after Tools', () => {
        const can = canFrom([
            [ResourceCode.Tools, ActionCode.Read],
            [ResourceCode.Venvs, ActionCode.Read],
            [ResourceCode.Files, ActionCode.Read],
        ]);

        expect(visibleKeys(can)).toEqual(['tools', 'virtual-environments', 'files']);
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
