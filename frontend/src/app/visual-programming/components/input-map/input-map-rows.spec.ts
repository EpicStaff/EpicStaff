import { inputMapFromRows, InputMapRow, isUnfinishedInputMapRow } from './input-map-rows';

describe('inputMapFromRows', () => {
    it('saves named rows in order, trimmed and with a missing path as empty, and leaves out rows without a name', () => {
        const saved = inputMapFromRows([
            { key: 'topic', value: 'variables.topic|none' },
            { key: '', value: 'variables.' },
            { key: ' user ', value: null },
            { key: null, value: null },
            { key: 'all', value: 'variables.' },
        ]);

        expect(Object.entries(saved)).toEqual([
            ['topic', 'variables.topic|none'],
            ['user', ''],
            ['all', 'variables.'],
        ]);
    });
});

describe('isUnfinishedInputMapRow', () => {
    it.each<{ row: InputMapRow; unfinished: boolean }>([
        // A default does not make a path.
        { row: { key: 'topic', value: '|none' }, unfinished: true },
        // The new-row path maps all fields, the whole variables root.
        { row: { key: 'topic', value: 'variables.' }, unfinished: false },
        // A row without a name is empty, not unfinished: saving leaves it out.
        { row: { key: ' ', value: '' }, unfinished: false },
    ])('$row is unfinished: $unfinished', ({ row, unfinished }) => {
        expect(isUnfinishedInputMapRow(row)).toBe(unfinished);
    });
});
