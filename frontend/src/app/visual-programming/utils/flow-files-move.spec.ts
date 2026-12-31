import { NodeType } from '@shared/models';

import { FlowFileAccess } from '../core/helpers/flow-file-access.util';
import { FlowFileAction, FlowFilePermission } from '../core/models/flow-files.model';
import { NodeModel } from '../core/models/node.model';
import { flowFilesAfterMove, FlowFilesOfFlow } from './flow-files-move';

const REPORTS: FlowFilePermission = {
    storage_file: 12,
    actions: ['read', 'update'],
    reference_names: { storage_file: 'reports/' },
};
/** A row inside `reports/` that closes `reports/secret.txt`: it ticks nothing. */
const SECRET_CLOSED: FlowFilePermission = {
    storage_file: 13,
    actions: [],
    reference_names: { storage_file: 'reports/secret.txt' },
};
const NOTES: FlowFilePermission = {
    storage_file: 21,
    actions: ['list', 'read'],
    reference_names: { storage_file: 'notes.txt' },
};

/** The saved Python node 7 that picks `reports/`; not locked for the reader in its flow. */
const REPORT_BUILDER = {
    id: 'report-builder',
    backendId: 7,
    type: NodeType.PYTHON,
    node_name: 'Build report',
    data: {},
    position: { x: 0, y: 0 },
    ports: null,
    input_map: {},
    output_variable_path: null,
    size: { width: 200, height: 100 },
    graphStorageFilePermissions: [12],
} as unknown as NodeModel;

/** An agent node with no picks: saved (its surfaces may reach the flow's rows, as only the summary tells) or not. */
const agentNode = (backendId: number | null): NodeModel =>
    ({
        ...REPORT_BUILDER,
        id: 'accountant',
        backendId,
        type: NodeType.AGENT,
        graphStorageFilePermissions: undefined,
    }) as NodeModel;

/** The reader's summary of the source flow did not load: nothing is known of their access there. */
const NO_SUMMARY = new FlowFileAccess(null);

/** A flow's rows and the reader's summary of them: `held` gives the reader's actions per file. */
function flowFiles(rows: FlowFilePermission[], held: Record<number, FlowFileAction[]>): FlowFilesOfFlow {
    return {
        rows,
        access: new FlowFileAccess({
            storage_file_permissions: rows.map((row) => ({
                storage_file: row.storage_file,
                reference_names: { storage_file: row.reference_names?.storage_file ?? '' },
                actions: row.actions,
                entity_actions_allowed: row.storage_file === null ? [] : (held[row.storage_file] ?? []),
                used_by: [],
            })),
            nodes: [
                {
                    node_type: 'python_node',
                    id: 7,
                    node_name: 'Build report',
                    is_file_access_locked: false,
                    surface_file_requests: [],
                },
            ],
        }),
    };
}

const HOLDS_ALL: FlowFileAction[] = ['list', 'read', 'update', 'delete'];

describe('flowFilesAfterMove', () => {
    it.each([
        {
            node: REPORT_BUILDER,
            move: 'carries the row of a file the target lacks, with the source actions',
            readerHoldsInSource: HOLDS_ALL,
            targetRows: [NOTES],
            expected: [
                { storage_file: 21, actions: ['list', 'read'] },
                { storage_file: 12, actions: ['read', 'update'] },
            ],
        },
        {
            node: REPORT_BUILDER,
            move: "keeps the target's own row of the same file when it gives at least as much",
            readerHoldsInSource: HOLDS_ALL,
            targetRows: [{ ...REPORTS, actions: ['list', 'read', 'update'] } as FlowFilePermission],
            expected: [{ storage_file: 12, actions: ['list', 'read', 'update'] }],
        },
        {
            node: REPORT_BUILDER,
            move: "is refused when the target's row of the file has fewer actions: the node would lose Edit",
            readerHoldsInSource: HOLDS_ALL,
            targetRows: [{ ...REPORTS, actions: ['read'] } as FlowFilePermission],
            expected: null,
        },
        {
            node: REPORT_BUILDER,
            move: 'is refused when the reader lacks an action of the row it would add, though the node is not locked',
            readerHoldsInSource: ['list', 'read'] as FlowFileAction[],
            targetRows: [NOTES],
            expected: null,
        },
        {
            node: REPORT_BUILDER,
            move: 'carries the row closing a file inside the folder it carries, so the file stays closed there',
            readerHoldsInSource: HOLDS_ALL,
            sourceRows: [REPORTS, SECRET_CLOSED, NOTES],
            targetRows: [NOTES],
            expected: [
                { storage_file: 21, actions: ['list', 'read'] },
                { storage_file: 12, actions: ['read', 'update'] },
                { storage_file: 13, actions: [] },
            ],
        },
        {
            node: agentNode(9),
            move: "is refused for a saved agent node while the source flow's summary is not loaded: its access is unknown",
            readerHoldsInSource: HOLDS_ALL,
            sourceAccess: NO_SUMMARY,
            targetRows: [NOTES],
            expected: null,
        },
        {
            node: agentNode(null),
            move: 'passes for an unsaved agent node without picks while the summary is not loaded: it has no access yet',
            readerHoldsInSource: HOLDS_ALL,
            sourceAccess: NO_SUMMARY,
            targetRows: [NOTES],
            expected: [{ storage_file: 21, actions: ['list', 'read'] }],
        },
    ])(
        'moving $node.type node $node.id into another flow $move',
        ({ node, readerHoldsInSource, sourceAccess, sourceRows, targetRows, expected }) => {
            // The reader holds nothing on `reports/secret.txt`: carrying a row that closes it only narrows.
            const loadedSource = flowFiles(sourceRows ?? [REPORTS, NOTES], {
                12: readerHoldsInSource,
                13: [],
                21: HOLDS_ALL,
            });
            const source = { ...loadedSource, access: sourceAccess ?? loadedSource.access };
            const target = flowFiles(targetRows, { 12: HOLDS_ALL, 21: HOLDS_ALL });

            const rows = flowFilesAfterMove([node], source, target);

            expect(rows?.map(({ storage_file, actions }) => ({ storage_file, actions })) ?? null).toEqual(expected);
        }
    );
});
