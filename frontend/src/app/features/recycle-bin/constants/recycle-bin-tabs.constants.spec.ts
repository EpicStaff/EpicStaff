import { ResourceCode } from '@shared/models';

import { RECYCLE_BIN_TAB_BY_KEY, RECYCLE_BIN_TABS } from './recycle-bin-tabs.constants';

describe('RECYCLE_BIN_TAB_BY_KEY', () => {
    it('files each tab under its own key, so its route matches the record', () => {
        for (const [key, tab] of Object.entries(RECYCLE_BIN_TAB_BY_KEY)) {
            expect(tab.key).toBe(key);
        }
    });

    it('puts the Flow versions tab right after Flows, gated by the Flows permission and showing the version bin', () => {
        const flowsIndex = RECYCLE_BIN_TABS.findIndex((tab) => tab.key === 'flows');

        expect(RECYCLE_BIN_TABS[flowsIndex + 1]).toMatchObject({
            key: 'flow-versions',
            label: 'Flow versions',
            resource: ResourceCode.Flows,
            sources: ['flow_version'],
            pluralNoun: 'flow versions',
        });
    });
});
