import { RECYCLE_BIN_TABS } from '../constants/recycle-bin-tabs.constants';
import { CanFunction, RecycleBinSourceKey } from '../models/recycle-bin.model';
import { hasKindSwitch } from './recycle-bin-query.util';
import { isRecycleBinTabVisible } from './visible-recycle-bin-tabs.util';

/**
 * The recycle-bin tab a binned item of `source` lands in, searched to `searchText` and switched to that source on a
 * tab with two (Tools). Null when no tab lists the source or the caller may not see it.
 */
export function recycleBinSearchUrl(
    source: RecycleBinSourceKey,
    searchText: string | null,
    can: CanFunction,
    isRealtimeEnabled: boolean
): string | null {
    const tab = RECYCLE_BIN_TABS.find((candidate) => candidate.sources.includes(source));
    if (tab === undefined || !isRecycleBinTabVisible(tab, can, isRealtimeEnabled)) {
        return null;
    }
    const query = [
        searchText ? `search=${encodeURIComponent(searchText)}` : null,
        hasKindSwitch(tab) ? `kind=${source}` : null,
    ].filter((part) => part !== null);
    return `/recycle-bin/${tab.key}${query.length > 0 ? `?${query.join('&')}` : ''}`;
}
