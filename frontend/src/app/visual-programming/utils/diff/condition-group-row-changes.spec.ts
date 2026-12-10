import { ConditionGroupRowChanges, conditionGroupRowChanges, GroupFieldColumns } from './condition-group-row-changes';
import { diffProjections } from './diff-fields';
import { NodeDiffStatus } from './types';

describe('conditionGroupRowChanges', () => {
    const COLUMNS: GroupFieldColumns = {
        group_type: { name: 'Group type' },
        expression: { name: 'Expression', colId: 'expression' },
        field_expressions: {
            colIdOfKey: (field) => `field_${field}`,
            shownText: (text) => text.replace('vars.', '@'),
        },
        manipulation: { name: 'Manipulation', colId: 'manipulation', shownText: (text) => text.replace('vars.', '@') },
        next_node: { name: 'Next Node', colId: 'next_node', format: (value) => `Node ${String(value)}` },
    };

    type Group = Record<string, unknown>;
    const group = (position: number, fields: Group = {}): Group => ({
        position,
        expression: 'x > 1',
        field_expressions: {},
        manipulation: null,
        next_node: null,
        ...fields,
    });

    /** The groups of both sides by name, in order; the diff is the real one between them. */
    function rowChangesOf(
        current: Record<string, Group>,
        version: Record<string, Group>,
        status: NodeDiffStatus = 'changed'
    ): ConditionGroupRowChanges | null {
        const fields = diffProjections({ condition_groups: current }, { condition_groups: version });
        return conditionGroupRowChanges({ status, fields, missingReferences: [] }, Object.keys(version), COLUMNS);
    }

    const hints = (changes: ConditionGroupRowChanges | null): Record<string, string | null> =>
        Object.fromEntries([...(changes?.rows ?? new Map())].map(([name, mark]) => [name, mark.hint]));

    it('names the changed columns of a row in the grid order, each once', () => {
        const changes = rowChangesOf(
            { yes: group(1, { next_node: 'uuid:a', expression: 'x > 1' }) },
            { yes: group(1, { next_node: 'uuid:b', expression: 'x > 2' }) }
        );

        expect(changes?.rows.get('yes')).toMatchObject({
            status: 'changed',
            hint: expect.stringContaining('Expression, Next Node'),
        });
        expect(changes?.removed).toEqual([]);
    });

    it.each<{ case: string; current: unknown; version: unknown; columns: string }>([
        {
            case: 'one key changed',
            current: { a: '> 1', b: '' },
            version: { a: '> 2', b: '' },
            columns: 'a',
        },
        { case: 'a key only the version has', current: {}, version: { a: '> 1' }, columns: 'a' },
        {
            case: 'a key only the canvas has, after the version keys',
            current: { z: '1', a: '1' },
            version: { a: '2' },
            columns: 'a, z',
        },
    ])('names the field columns of a map by key: $case', ({ current, version, columns }) => {
        const changes = rowChangesOf(
            { yes: group(1, { field_expressions: current }) },
            { yes: group(1, { field_expressions: version }) }
        );

        expect(Object.keys(hints(changes))).toEqual(['yes']);
        // The hint ends with the changed column names, in order.
        expect(hints(changes)['yes']?.replace(/\.$/, '').endsWith(` ${columns}`)).toBe(true);
    });

    it('marks a group only the version has as added, with no tooltip', () => {
        const changes = rowChangesOf({ yes: group(1) }, { yes: group(1), no: group(2) });

        expect(changes?.rows.get('no')).toEqual({ status: 'added', hint: null, cells: new Map() });
        expect(changes?.rows.has('yes')).toBe(false);
    });

    it('gives the groups only the canvas has in their canvas order, as the diff compares them', () => {
        const changes = rowChangesOf(
            { late: group(3, { expression: 'late' }), yes: group(1), early: group(2, { expression: 'early' }) },
            { yes: group(1) }
        );

        expect(changes?.removed).toEqual([
            { key: 'early', group: group(2, { expression: 'early' }) },
            { key: 'late', group: group(3, { expression: 'late' }) },
        ]);
        expect(changes?.rows.size).toBe(0);
    });

    // Only a real reorder marks a row: a shift caused by groups a restore adds or removes is not a move, and of
    // two swapped groups the one moved up is marked.
    it.each<{ case: string; current: string[]; version: string[]; moved: string[] }>([
        { case: 'same order', current: ['a', 'b', 'c'], version: ['a', 'b', 'c'], moved: [] },
        {
            case: 'swap of two neighbours: the one moved up',
            current: ['a', 'b', 'c'],
            version: ['b', 'a', 'c'],
            moved: ['b'],
        },
        { case: 'swap of the last two', current: ['a', 'b', 'c'], version: ['a', 'c', 'b'], moved: ['c'] },
        { case: 'move to the top', current: ['a', 'b', 'c', 'd'], version: ['d', 'a', 'b', 'c'], moved: ['d'] },
        { case: 'move to the bottom', current: ['a', 'b', 'c', 'd'], version: ['b', 'c', 'd', 'a'], moved: ['a'] },
        { case: 'add at the top: a shift, no move', current: ['a', 'b'], version: ['x', 'a', 'b'], moved: [] },
        { case: 'remove at the top: a shift, no move', current: ['x', 'a', 'b'], version: ['a', 'b'], moved: [] },
        { case: 'remove one and move another', current: ['a', 'b', 'c', 'd'], version: ['c', 'a', 'd'], moved: ['c'] },
        { case: 'add one and move another', current: ['a', 'b', 'c'], version: ['c', 'x', 'a', 'b'], moved: ['c'] },
        {
            case: 'reversed: the middle group keeps its position, so only the one moved up',
            current: ['a', 'b', 'c'],
            version: ['c', 'b', 'a'],
            moved: ['c'],
        },
        {
            case: 'reversed four: the groups moved up',
            current: ['a', 'b', 'c', 'd'],
            version: ['d', 'c', 'b', 'a'],
            moved: ['d', 'c', 'b'],
        },
        { case: 'nothing shared', current: ['a'], version: ['b'], moved: [] },
        { case: 'empty', current: [], version: [], moved: [] },
    ])('marks the moved groups: $case', ({ current, version, moved }) => {
        const inOrder = (keys: string[]) => Object.fromEntries(keys.map((key, index) => [key, group(index + 1)]));

        const changes = rowChangesOf(inOrder(current), inOrder(version));

        const movedRows = [...(changes?.rows ?? new Map())]
            .filter(([, mark]) => mark.hint?.startsWith('Moved'))
            .map(([key]) => key);
        expect(movedRows.sort()).toEqual([...moved].sort());
    });

    it('marks a move next to a removed group by the canvas position', () => {
        const changes = rowChangesOf(
            { a: group(1), b: group(2), c: group(3), d: group(4) },
            { c: group(1), a: group(2), d: group(3) }
        );

        expect(Object.keys(hints(changes))).toEqual(['c']);
        expect(hints(changes)['c']).toMatch(/\b3\b/);
        expect(changes?.removed.map(({ key }) => key)).toEqual(['b']);
    });

    it('marks nothing for a field the grid does not name', () => {
        expect(
            rowChangesOf({ yes: group(1, { dock_visible: true }) }, { yes: group(1, { dock_visible: false }) })
        ).toBeNull();
    });

    it.each<NodeDiffStatus>(['added', 'deleted', 'unchanged'])('marks no row of a node a restore %s', (status) => {
        expect(
            rowChangesOf({ yes: group(1, { expression: 'a' }) }, { yes: group(1, { expression: 'b' }) }, status)
        ).toBeNull();
    });

    it('marks nothing off the Changes tab or when no group changed', () => {
        expect(conditionGroupRowChanges(null, ['yes'], COLUMNS)).toBeNull();
        expect(rowChangesOf({ yes: group(1) }, { yes: group(1) })).toBeNull();
    });
});
