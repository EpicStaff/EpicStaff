import { ActionCode } from '@shared/models';

import { RECYCLE_BIN_SOURCES } from '../constants/recycle-bin-sources.constants';
import { RECYCLE_BIN_TABS } from '../constants/recycle-bin-tabs.constants';
import { CanFunction, RecycleBinTabDefinition } from '../models/recycle-bin.model';

/** The tab with only the bins that exist now: the voice ones need voice on. */
export function withAvailableSources(
    tab: RecycleBinTabDefinition,
    isRealtimeEnabled: boolean
): RecycleBinTabDefinition {
    if (isRealtimeEnabled) return tab;
    return { ...tab, sources: tab.sources.filter((source) => !RECYCLE_BIN_SOURCES[source].requiresRealtime) };
}

/** Tabs the caller may see, in page order: READ on the resource, and at least one bin that exists now. */
export function visibleRecycleBinTabs(can: CanFunction, isRealtimeEnabled: boolean): RecycleBinTabDefinition[] {
    return RECYCLE_BIN_TABS.map((tab) => withAvailableSources(tab, isRealtimeEnabled)).filter(
        (tab) => tab.sources.length > 0 && can(tab.resource, ActionCode.Read)
    );
}

/**
 * A Kind column where the tab has kinds to tell apart: storage rows (file / folder), or the bins of Tools
 * and AI models, whose column header holds the switch between them.
 */
export function recycleBinTabShowsKind(tab: RecycleBinTabDefinition): boolean {
    return tab.sources.length > 1 || tab.sources.includes('storage');
}
