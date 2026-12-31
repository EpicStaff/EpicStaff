import { CanFunction, RecycleBinSourceKey } from '../models/recycle-bin.model';
import { hasKindSwitch } from './recycle-bin-query.util';
import { visibleRecycleBinTabs } from './visible-recycle-bin-tabs.util';

/**
 * The recycle-bin tab a binned item of `source` lands in, searched to `searchText` and switched to that source on a
 * tab with several (Tools, AI models). Null when no tab lists the source or the caller may not see it.
 */
export function recycleBinSearchUrl(
    source: RecycleBinSourceKey,
    searchText: string | null,
    can: CanFunction,
    isRealtimeEnabled: boolean
): string | null {
    const tab = visibleRecycleBinTabs(can, isRealtimeEnabled).find((candidate) => candidate.sources.includes(source));
    if (tab === undefined) {
        return null;
    }
    const query = [
        searchText ? `search=${encodeURIComponent(searchText)}` : null,
        hasKindSwitch(tab) ? `kind=${source}` : null,
    ].filter((part) => part !== null);
    return `/recycle-bin/${tab.key}${query.length > 0 ? `?${query.join('&')}` : ''}`;
}
