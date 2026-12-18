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

// The rule the server applies to a saved node: an entry only where a row allows something; asked = allowed on the
// path or a folder holding it, minus a deny on the path or a folder holding it; an entry inside a broader one asking
// at least as much is dropped; given = asked actions a flow row has where the paths overlap, unless a deny of that
// action covers the narrower path.
const RULE_CASES: RuleCase[] = [
    {
        case: 'a deny inside the asked folder; the flow gives a sibling folder inside it',
        surfaceRows: [row(14, { can_view: 'allow', can_edit: 'allow' }), row(15, { can_view: 'deny' })],
        flowFiles: [{ path: 'finance/2026/', actions: ['read'] }],
        expected: [
            { path: 'finance/', surfaceName: 'Finance', requestedActions: ['read', 'update'], givenActions: ['read'] },
        ],
    },
    {
        case: 'the flow gives only the denied folder inside the asked one',
        surfaceRows: [row(14, { can_view: 'allow' }), row(15, { can_view: 'deny' })],
        flowFiles: [{ path: 'finance/hr/', actions: ['read'] }],
        expected: [{ path: 'finance/', surfaceName: 'Finance', requestedActions: ['read'], givenActions: [] }],
    },
    {
        case: 'a file asked inside a folder asked as much; the flow gives another file in the folder',
        surfaceRows: [row(14, { can_view: 'allow' }), row(16, { can_view: 'allow' })],
        flowFiles: [{ path: 'finance/b.txt', actions: ['read'] }],
        expected: [{ path: 'finance/', surfaceName: 'Finance', requestedActions: ['read'], givenActions: ['read'] }],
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
});
