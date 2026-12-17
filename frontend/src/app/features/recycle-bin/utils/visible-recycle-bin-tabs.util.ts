import { ActionCode } from '@shared/models';

import { RECYCLE_BIN_TABS } from '../constants/recycle-bin-tabs.constants';
import { CanFunction, RecycleBinTabDefinition } from '../models/recycle-bin.model';

/** Whether the caller may see the tab: it needs READ on its resource, and a voice tab needs voice on. */
export function isRecycleBinTabVisible(
    tab: RecycleBinTabDefinition,
    can: CanFunction,
    isRealtimeEnabled: boolean
): boolean {
    return (isRealtimeEnabled || !tab.requiresRealtime) && can(tab.resource, ActionCode.Read);
}

/** Tabs the caller may see, in page order. */
export function visibleRecycleBinTabs(can: CanFunction, isRealtimeEnabled: boolean): RecycleBinTabDefinition[] {
    return RECYCLE_BIN_TABS.filter((tab) => isRecycleBinTabVisible(tab, can, isRealtimeEnabled));
}

/**
 * A Kind column where the tab has kinds to tell apart: storage rows (file / folder), or the bins of Tools,
 * whose column header holds the switch between them.
 */
export function recycleBinTabShowsKind(tab: RecycleBinTabDefinition): boolean {
    return tab.sources.length > 1 || tab.sources.includes('storage');
}
