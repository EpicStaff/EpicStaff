import {
    fieldValueSegments,
    keyedItemChanges,
    keyedListRowChanges,
    linkedEntityFormat,
    mapFieldRowChanges,
    MapKeyChange,
    reordersKeyedList,
} from './field-change-display';
import { FieldChange, NodeDiffStatus } from './types';

describe('the row changes of a map field', () => {
    it('lists the keys a restore changes and adds in version order, then the keys it removes', () => {
        const current = { kept: 'variables.kept', renamed: 'variables.old', gone: 'variables.gone' };
        const version = { fresh: 'variables.fresh', renamed: 'variables.new', kept: 'variables.kept' };
        const change: FieldChange = { path: 'input_map', field: 'input_map', status: 'changed', current, version };

        const rowChanges = mapFieldRowChanges(
            { status: 'changed', fields: [change], missingReferences: [] },
            'input_map'
        );

        expect(rowChanges).toEqual<MapKeyChange[]>([
            { key: 'fresh', status: 'added', current: null, version: 'variables.fresh' },
            { key: 'renamed', status: 'changed', current: 'variables.old', version: 'variables.new' },
            { key: 'gone', status: 'deleted', current: 'variables.gone', version: null },
        ]);
    });

    it('treats a key like __proto__ as a plain key', () => {
        const version = JSON.parse('{"__proto__": "variables.x"}') as Record<string, unknown>;

        expect(
            mapFieldRowChanges(
                {
                    status: 'changed',
                    fields: [{ path: 'input_map', field: 'input_map', status: 'changed', current: {}, version }],
                    missingReferences: [],
                },
                'input_map'
            )
        ).toEqual([{ key: '__proto__', status: 'added', current: null, version: 'variables.x' }]);
    });
});

describe('a linked entity the canvas node references but the lists lack', () => {
    const flowNames = new Map<unknown, string>([[41, 'Billing']]);

    // Only the canvas node carries `reference_names`: a name there is a flow the user can't see, no name one that
    // no longer exists. The version side has no names, so a flow it lacks stays `flow #id`.
    it.each<{ kind: string; canvasName: string | null; current: unknown; version: unknown; text: string }>([
        {
            kind: 'a canvas flow the user cannot see',
            canvasName: 'Payroll',
            current: 9,
            version: 42,
            text: 'Payroll (No access)',
        },
        {
            kind: 'a canvas flow that no longer exists',
            canvasName: null,
            current: 9,
            version: 42,
            text: 'flow #9 (Deleted)',
        },
        {
            kind: 'a version flow missing from the lists',
            canvasName: 'Payroll',
            current: 41,
            version: 7,
            text: 'Billing',
        },
    ])('tells why it is not listed: $kind', ({ canvasName, current, version, text }) => {
        const format = linkedEntityFormat(
            'flow',
            (id) => flowNames.get(id),
            () => ({ id: 9, name: canvasName })
        );

        expect(fieldValueSegments(null, current, version, format)[0].text).toBe(text);
        expect(format(7)).toBe('flow #7');
    });
});

describe('keyedListRowChanges', () => {
    const entriesChange = (current: unknown, version: unknown) => ({
        status: 'changed' as const,
        fields: [{ path: 'entries', field: 'entries', status: 'changed' as const, current, version }],
        missingReferences: [],
    });
    const keyOf = (entry: unknown): string => (entry as { key: string }).key;
    const entry = (key: string, value?: string) => (value === undefined ? { key } : { key, value });

    it('pairs the rows by key, in the version order, and lists the rows only the canvas has', () => {
        const changes = keyedListRowChanges(
            entriesChange(
                [entry('kept', 'variables.kept'), entry('moved', 'variables.old'), entry('gone', 'variables.gone')],
                [entry('moved', 'variables.new'), entry('new', 'variables.new'), entry('kept', 'variables.kept')]
            ),
            'entries',
            keyOf
        );

        expect(changes).toEqual({
            rows: [
                {
                    key: 'moved',
                    status: 'changed',
                    current: entry('moved', 'variables.old'),
                    version: entry('moved', 'variables.new'),
                },
                { key: 'new', status: 'added', current: null, version: entry('new', 'variables.new') },
                null,
            ],
            removed: [{ key: 'gone', status: 'deleted', current: entry('gone', 'variables.gone'), version: null }],
        });
    });

    it('pairs a repeated key by its occurrence', () => {
        const changes = keyedListRowChanges(
            entriesChange(
                [entry('user', 'variables.a'), entry('user', 'variables.b')],
                [entry('user', 'variables.a'), entry('user', 'variables.c'), entry('user', 'variables.d')]
            ),
            'entries',
            keyOf
        );

        expect(changes?.rows.map((row) => row?.status ?? null)).toEqual([null, 'changed', 'added']);
        expect(changes?.removed).toEqual([]);
    });

    it('treats a side that is not a list as no rows', () => {
        const changes = keyedListRowChanges(entriesChange(null, [entry('user')]), 'entries', keyOf);

        expect(changes).toEqual({
            rows: [{ key: 'user', status: 'added', current: null, version: entry('user') }],
            removed: [],
        });
    });
});

describe('reordersKeyedList', () => {
    const entriesChange = (current: unknown, version: unknown) => ({
        status: 'changed' as const,
        fields: [{ path: 'entries', field: 'entries', status: 'changed' as const, current, version }],
        missingReferences: [],
    });
    const keyOf = (entry: unknown): string => (entry as { key: string }).key;
    /** Entries from `key=path` texts; a text with no `=` has no path. */
    const entries = (...texts: string[]) =>
        texts.map((text) => {
            const [key, value] = text.split('=');
            return value === undefined ? { key } : { key, value };
        });

    it.each<{ case: string; current: string[]; version: string[]; reorders: boolean }>([
        { case: 'the same order', current: ['a', 'b', 'c'], version: ['a', 'b', 'c'], reorders: false },
        { case: 'a reorder alone', current: ['a', 'b', 'c'], version: ['c', 'a', 'b'], reorders: true },
        {
            case: 'a reorder with changed rows',
            current: ['a=variables.x', 'b=variables.y'],
            version: ['b=variables.z', 'a=variables.x'],
            reorders: true,
        },
        {
            case: 'changed rows in the same order',
            current: ['a=variables.x', 'b=variables.y'],
            version: ['a=variables.z', 'b=variables.y'],
            reorders: false,
        },
        {
            case: 'added and removed keys only',
            current: ['a', 'gone', 'b'],
            version: ['new', 'a', 'b'],
            reorders: false,
        },
        {
            // Paired by occurrence: the first `user` with the first, so swapping two `user` rows changes rows instead.
            case: 'repeated keys swapped among themselves',
            current: ['user=variables.a', 'user=variables.b'],
            version: ['user=variables.b', 'user=variables.a'],
            reorders: false,
        },
        {
            case: 'a repeated key moved past another key',
            current: ['a', 'b', 'a'],
            version: ['a', 'a', 'b'],
            reorders: true,
        },
        { case: 'a side that is not a list', current: [], version: ['a', 'b'], reorders: false },
    ])('$case: $reorders', ({ current, version, reorders }) => {
        expect(reordersKeyedList(entriesChange(entries(...current), entries(...version)), 'entries', keyOf)).toBe(
            reorders
        );
    });
});

describe('keyedItemChanges', () => {
    const diffOf = (fields: FieldChange[], status: NodeDiffStatus = 'changed') => ({
        status,
        fields,
        missingReferences: [],
    });
    const itemChange = (path: string, field: string, current: unknown, version: unknown): FieldChange => ({
        path,
        field,
        status: 'changed',
        current,
        version,
    });
    const TASK = { name: 'Review', instructions: 'Check it', output_schema: {}, context_tasks: [1] };

    it('gathers the changed fields of each item, then gives the items a restore adds or removes whole', () => {
        const changes = keyedItemChanges(
            diffOf([
                itemChange('tasks[1].name', 'tasks[].name', 'Old', 'Research'),
                itemChange('tasks[1].context_tasks', 'tasks[].context_tasks', [2], []),
                { path: 'tasks[2]', field: 'tasks[]', status: 'added', current: null, version: TASK },
                { path: 'tasks[3]', field: 'tasks[]', status: 'deleted', current: TASK, version: null },
                itemChange('node_name', 'node_name', 'a', 'b'),
            ]),
            'tasks'
        );

        expect(changes).toEqual([
            {
                key: '1',
                status: 'changed',
                fields: ['name', 'context_tasks'],
                current: { name: 'Old', context_tasks: [2] },
                version: { name: 'Research', context_tasks: [] },
            },
            { key: '2', status: 'added', fields: [], current: null, version: TASK },
            { key: '3', status: 'deleted', fields: [], current: TASK, version: null },
        ]);
    });

    it('reads a key written with its prefix, even one holding brackets and dots', () => {
        const changes = keyedItemChanges(
            diffOf([
                itemChange('condition_groups[name=a].b].expression', 'condition_groups[].expression', 'x > 1', 'x > 2'),
            ]),
            'condition_groups'
        );

        expect(changes?.map(({ key, fields }) => ({ key, fields }))).toEqual([{ key: 'a].b', fields: ['expression'] }]);
    });

    it('gives nothing when no item of the collection changed', () => {
        const nameChange = itemChange('tasks[1].name', 'tasks[].name', 'Old', 'Research');

        expect(keyedItemChanges(diffOf([itemChange('node_name', 'node_name', 'a', 'b')]), 'tasks')).toBeNull();
        expect(keyedItemChanges(diffOf([nameChange]), 'condition_groups')).toBeNull();
    });
});
