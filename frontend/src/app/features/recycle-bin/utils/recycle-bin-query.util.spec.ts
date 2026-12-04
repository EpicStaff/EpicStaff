import { RECYCLE_BIN_TAB_BY_KEY } from '../constants/recycle-bin-tabs.constants';
import { RecycleBinTabKey } from '../models/recycle-bin.model';
import { DEFAULT_SORT, initialKindFilter, toListQuery } from './recycle-bin-query.util';

describe('toListQuery', () => {
    it('sends only filters the backend knows, never a tool source as an item type', () => {
        expect(toListQuery(' rep ', { field: 'daysLeft', direction: 'asc' }, 'folder', 'some')).toEqual({
            search: 'rep',
            ordering: 'days_left',
            itemType: 'folder',
            contents: 'some',
        });
        // Tools' Kind switch holds a source key: that picks the bin, it is no item type.
        expect(toListQuery('', DEFAULT_SORT, 'mcp_tool', 'toString')).toEqual({
            search: '',
            ordering: '-deleted_at',
            itemType: null,
            contents: null,
        });
    });
});

describe('initialKindFilter', () => {
    it.each<[RecycleBinTabKey, string | undefined, string | null]>([
        ['tools', undefined, 'python_tool'],
        ['tools', 'mcp_tool', 'mcp_tool'],
        ['tools', 'folder', 'python_tool'],
        ['files', 'folder', null],
    ])('opens the %s tab linked with ?kind=%s on %s', (tabKey, requestedKind, expected) => {
        expect(initialKindFilter(RECYCLE_BIN_TAB_BY_KEY[tabKey], requestedKind)).toBe(expected);
    });
});
