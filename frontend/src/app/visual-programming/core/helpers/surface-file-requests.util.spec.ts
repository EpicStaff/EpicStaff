import { MachineFileAccessRow } from '@shared/components';

import { FlowFilePathActions } from './flow-file-cover.util';
import { surfaceFileRequestNoteEntries, SurfaceFileRequestNoteEntry } from './surface-file-requests.util';

/** The reader's storage tree: every path the rows below name, by id. */
const PATH_BY_ID: Readonly<Record<number, string>> = {
    14: 'finance/',
    15: 'finance/hr/',
    16: 'finance/a.txt',
};

type RowState = MachineFileAccessRow['can_view'];

/** A surface row on `storageFileId`: `allow` or `deny` on each named action, the rest unset. */
function row(
    storageFileId: number,
    states: Partial<Record<'can_list' | 'can_view' | 'can_edit' | 'can_delete', RowState>>
): MachineFileAccessRow {
    return {
        storage_file: storageFileId,
        can_list: 'unset',
        can_view: 'unset',
        can_edit: 'unset',
        can_delete: 'unset',
        ...states,
    };
}

interface RuleCase {
    case: string;
    surfaceRows: MachineFileAccessRow[];
    flowFiles: FlowFilePathActions[];
    expected: SurfaceFileRequestNoteEntry[];
}

// The rule the server applies to a saved node: an entry only where a row allows something; asked = what the surfaces
// allow on the path, each item decided by its own row or else the nearest folder row above it (unset allows nothing),
// a deny of any surface taking the action away; an entry inside a broader one asking at least as much is dropped;
// given = asked actions the node gets on the path or inside it, where the flow's rows, resolved the same way, allow
// them too.
const RULE_CASES: RuleCase[] = [
    {
        case: 'a deny inside the asked folder; the flow gives a sibling folder inside it',
        surfaceRows: [row(14, { can_view: 'allow', can_edit: 'allow' }), row(15, { can_view: 'deny' })],
        flowFiles: [{ path: 'finance/2026/', actions: ['read'] }],
        expected: [
            {
                path: 'finance/',
                surfaceNames: ['Finance'],
                requestedActions: ['read', 'update'],
                givenActions: ['read'],
            },
        ],
    },
    {
        case: 'the flow gives only the denied folder inside the asked one',
        surfaceRows: [row(14, { can_view: 'allow' }), row(15, { can_view: 'deny' })],
        flowFiles: [{ path: 'finance/hr/', actions: ['read'] }],
        expected: [{ path: 'finance/', surfaceNames: ['Finance'], requestedActions: ['read'], givenActions: [] }],
    },
    {
        case: 'a file asked inside a folder asked as much; the flow gives another file in the folder',
        surfaceRows: [row(14, { can_view: 'allow' }), row(16, { can_view: 'allow' })],
        flowFiles: [{ path: 'finance/b.txt', actions: ['read'] }],
        expected: [{ path: 'finance/', surfaceNames: ['Finance'], requestedActions: ['read'], givenActions: ['read'] }],
    },
    {
        case: "an unset cell on a file's own row inside an asked folder does not ask that action",
        surfaceRows: [row(14, { can_view: 'allow' }), row(16, { can_edit: 'allow' })],
        flowFiles: [],
        expected: [
            { path: 'finance/', surfaceNames: ['Finance'], requestedActions: ['read'], givenActions: [] },
            { path: 'finance/a.txt', surfaceNames: ['Finance'], requestedActions: ['update'], givenActions: [] },
        ],
    },
    {
        case: 'the flow gives the folder but its row on the asked file closes it',
        surfaceRows: [row(16, { can_view: 'allow' })],
        flowFiles: [
            { path: 'finance/', actions: ['read'] },
            { path: 'finance/a.txt', actions: [] },
        ],
        expected: [{ path: 'finance/a.txt', surfaceNames: ['Finance'], requestedActions: ['read'], givenActions: [] }],
    },
];

describe('surfaceFileRequestNoteEntries', () => {
    it.each(RULE_CASES)('asks and gives as the server does: $case', ({ surfaceRows, flowFiles, expected }) => {
        const entries = surfaceFileRequestNoteEntries(
            [{ name: 'Finance', storage_items: surfaceRows }],
            flowFiles,
            (storageFileId) => PATH_BY_ID[storageFileId] ?? null
        );

        expect(entries).toEqual(expected);
    });

    it('lists every surface asking for one path, in surface order, and asks what they ask together', () => {
        const entries = surfaceFileRequestNoteEntries(
            [
                { name: 'Finance', storage_items: [row(14, { can_view: 'allow' })] },
                { name: 'Payroll', storage_items: [row(14, { can_edit: 'allow' })] },
            ],
            [{ path: 'finance/', actions: ['read'] }],
            (storageFileId) => PATH_BY_ID[storageFileId] ?? null
        );

        expect(entries).toEqual([
            {
                path: 'finance/',
                surfaceNames: ['Finance', 'Payroll'],
                requestedActions: ['read', 'update'],
                givenActions: ['read'],
            },
        ]);
    });

    // Unless a case says otherwise, the surface asks List, View, Edit and Delete on "storage/" and the flow gives
    // "storage/" List + View and has a row of its own on a file inside. A row the reader cannot see is not among the
    // flow's rows the note gets.
    const INSIDE_PATH_BY_ID: Readonly<Record<number, string>> = {
        20: 'storage/',
        21: 'storage/sub/',
        22: 'storage/sub/x.txt',
        30: 'a/',
    };
    const PLAN_PATH = 'storage/teams/developer/story2_plan.md';
    const ASKS_EVERYTHING = [row(20, { can_list: 'allow', can_view: 'allow', can_edit: 'allow', can_delete: 'allow' })];
    const withPlanRow = (planActions: FlowFilePathActions['actions']): FlowFilePathActions[] => [
        { path: 'storage/', actions: ['list', 'read'] },
        { path: PLAN_PATH, actions: planActions },
    ];
    const INSIDE_CASES: {
        case: string;
        surfaceRows: MachineFileAccessRow[];
        flowFiles: FlowFilePathActions[];
        expected: Record<string, { requested: string[]; given?: string[] }>;
    }[] = [
        {
            case: 'a file the flow closes inside the asked folder is its own entry; a file has no List',
            surfaceRows: ASKS_EVERYTHING,
            flowFiles: withPlanRow([]),
            expected: {
                'storage/': { requested: ['list', 'read', 'update', 'delete'], given: ['list', 'read'] },
                [PLAN_PATH]: { requested: ['read', 'update', 'delete'], given: [] },
            },
        },
        {
            case: 'a file the flow gives in full inside the asked folder adds no entry',
            surfaceRows: ASKS_EVERYTHING,
            flowFiles: withPlanRow(['read', 'update', 'delete']),
            expected: { 'storage/': { requested: ['list', 'read', 'update', 'delete'] } },
        },
        {
            case: 'a file closed by a row the reader cannot see is not named',
            surfaceRows: ASKS_EVERYTHING,
            flowFiles: [{ path: 'storage/', actions: ['list', 'read'] }],
            expected: {
                'storage/': { requested: ['list', 'read', 'update', 'delete'], given: ['list', 'read'] },
            },
        },
        {
            // The node gets nothing on "storage/sub/", so the flow's row on x.txt closes nothing it would get.
            case: 'a file the flow closes inside a folder the surfaces close is not named, though they reopen the file',
            surfaceRows: [row(20, { can_view: 'allow' }), row(21, {}), row(22, { can_view: 'allow' })],
            flowFiles: [
                { path: 'storage/', actions: ['read'] },
                { path: 'storage/sub/x.txt', actions: [] },
            ],
            expected: { 'storage/': { requested: ['read'], given: ['read'] } },
        },
        {
            // A folder the flow reopens inside one it closes gives nothing when enforced, so the row on d.txt closes
            // nothing the node would get.
            case: 'a file the flow closes inside a folder it reopens inside a closed one is not named',
            surfaceRows: [row(30, { can_view: 'allow' })],
            flowFiles: [
                { path: 'a/', actions: ['read'] },
                { path: 'a/b/', actions: [] },
                { path: 'a/b/c/', actions: ['read'] },
                { path: 'a/b/c/d.txt', actions: [] },
            ],
            expected: { 'a/': { requested: ['read'], given: ['read'] }, 'a/b/': { requested: ['read'], given: [] } },
        },
    ];

    it.each(INSIDE_CASES)(
        'names a path inside an asked folder the flow gives less on: $case',
        ({ surfaceRows, flowFiles, expected }) => {
            const entries = surfaceFileRequestNoteEntries(
                [{ name: 'Everything', storage_items: surfaceRows }],
                flowFiles,
                (storageFileId) => INSIDE_PATH_BY_ID[storageFileId] ?? null
            );

            expect(entries.map((entry) => entry.path)).toEqual(Object.keys(expected));
            for (const entry of entries) {
                expect(entry.requestedActions).toEqual(expected[entry.path].requested);
                if (expected[entry.path].given !== undefined) {
                    expect(entry.givenActions).toEqual(expected[entry.path].given);
                }
            }
        }
    );
});
