import { GetRecycleBinDetailResponse, GetRecycleBinEntryResponse, RecycleBinDetail } from '../models/recycle-bin.model';
import { toRecycleBinDetail, toRecycleBinItem, toStorageRecycleBinItem } from './recycle-bin-mappers.util';

function entry(overrides: Partial<GetRecycleBinEntryResponse> = {}): GetRecycleBinEntryResponse {
    return {
        id: 3,
        name: 'Writer',
        deleted_at: '2026-10-01T10:00:00Z',
        days_left: 6,
        details: [],
        contents: [],
        hidden_contents: [],
        contents_total: 0,
        contents_counts: [],
        owner_in_bin: false,
        owner_id: null,
        ...overrides,
    };
}

describe('recycle bin mappers', () => {
    it('keeps unknown kinds and names blank contents, keyed by position since names repeat', () => {
        const item = toRecycleBinItem(
            'flow',
            entry({
                contents: [
                    { name: 'Old', kind: 'crew' },
                    { name: '', kind: 'table' },
                    { name: '', kind: 'table' },
                ],
                contents_total: 3,
            })
        );
        expect(item.contents).toEqual([
            { name: 'Old', nodeType: 'crew', key: 'crew-0' },
            { name: 'Unnamed', nodeType: 'table', key: 'table-1' },
            { name: 'Unnamed', nodeType: 'table', key: 'table-2' },
        ]);
    });

    it('lists a storage folder’s contents as a tree, each item under its parent', () => {
        const item = toStorageRecycleBinItem({
            ...entry({ id: 9, name: 'docs/reports/' }),
            item_type: 'folder',
            // In the order a punctuation-blind collation could send them: the subfolder's file first.
            contents: [
                { name: 'sub/b.txt', kind: 'file' },
                { name: 'a.txt', kind: 'file' },
                { name: 'sub/', kind: 'folder' },
                { name: 'sub.md', kind: 'file' },
            ],
            contents_total: 4,
        });
        expect(item.contents).toEqual([
            { name: 'a.txt', nodeType: 'file', key: 'a.txt', depth: 0 },
            { name: 'sub/', nodeType: 'folder', key: 'sub/', depth: 0 },
            { name: 'b.txt', nodeType: 'file', key: 'sub/b.txt', depth: 1 },
            { name: 'sub.md', nodeType: 'file', key: 'sub.md', depth: 0 },
        ]);
    });

    it.each([
        ['docs/reports/report.pdf', 'report.pdf'],
        ['docs/old/', 'old/'],
        ['root.txt', 'root.txt'],
    ])('shows the storage row %s by its own name %s, keeping the full path', (path, ownName) => {
        const item = toStorageRecycleBinItem({
            ...entry({ id: 1, name: path }),
            item_type: path.endsWith('/') ? 'folder' : 'file',
        });
        expect(item.displayName).toBe(ownName);
        expect(item.name).toBe(path);
    });

    it.each<[string, GetRecycleBinDetailResponse, RecycleBinDetail]>([
        [
            'a date as a Date',
            { label: 'Created', value: '2026-09-01T08:00:00Z', format: 'date' },
            { label: 'Created', format: 'date', value: new Date('2026-09-01T08:00:00Z') },
        ],
        [
            'a size as bytes',
            { label: 'Size', value: 2048, format: 'size' },
            { label: 'Size', format: 'size', value: 2048 },
        ],
        [
            'a notice as a notice',
            { label: 'Comes back to', value: 'A new docs/ folder', format: 'notice' },
            { label: 'Comes back to', format: 'notice', value: 'A new docs/ folder' },
        ],
        [
            'an unknown user as a user, not as an empty field',
            { label: 'Deleted by', value: null, format: 'user' },
            { label: 'Deleted by', format: 'user', value: null },
        ],
        [
            'a null value of another format as an empty field',
            { label: 'Created', value: null, format: 'date' },
            { label: 'Created', format: 'empty', value: null },
        ],
        [
            'a date that does not parse as text',
            { label: 'Created', value: 'soon', format: 'date' },
            { label: 'Created', format: 'text', value: 'soon' },
        ],
        [
            'a size that is not a number as text',
            { label: 'Size', value: 'big', format: 'size' },
            { label: 'Size', format: 'text', value: 'big' },
        ],
    ])('maps %s', (_case, response, detail) => {
        expect(toRecycleBinDetail(response)).toEqual(detail);
    });
});
