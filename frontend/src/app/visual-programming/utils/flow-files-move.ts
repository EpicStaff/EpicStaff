import { NodeType } from '@shared/models';
import { coversPath, decidingRow } from '@shared/utils';

import { FlowFileAccess } from '../core/helpers/flow-file-access.util';
import { decisionPointsOf } from '../core/helpers/flow-file-cover.util';
import {
    holdsHiddenFileAccess,
    missingPickAction,
    picksForViewOnly,
    storageFilePicksOf,
} from '../core/helpers/node-storage-access.util';
import { FlowFilePermission, VisibleFlowFilePermission } from '../core/models/flow-files.model';
import { NodeModel } from '../core/models/node.model';

/** Why a move of nodes between flows (extract to a subflow, unpack a subflow) was refused as a whole. */
export const FLOW_FILES_MOVE_REFUSED_MESSAGE =
    "Can't move: the nodes would lose file access, or you don't hold the file access they need.";

/** One flow of a move: its Flow files as the editor holds them, and the reader's access in it. */
export interface FlowFilesOfFlow {
    rows: readonly FlowFilePermission[];
    access: FlowFileAccess;
}

/** A flow made by the move (extract to a subflow): no rows yet, so nothing of it needs knowing. */
export const NEW_FLOW_FILES: FlowFilesOfFlow = { rows: [], access: FlowFileAccess.empty() };

/** A source row a moved node uses: picked (`pickedViewOnly` says whether the node only Views it), or reached by its surfaces (null). */
interface FlowFileUse {
    row: VisibleFlowFilePermission;
    pickedViewOnly: boolean | null;
}

/**
 * The target flow's Flow files after `movedNodes` move into it from the source flow, or null when the move must be
 * refused as a whole. The rows the moved nodes use travel with them, file by file: a file the target lacks gets the
 * source row with its actions; a file the target has keeps the target's row. A folder row that travels takes the source
 * rows inside it along (rows that close a file included), as they decide the folder's items. Refused when a moved node is locked for
 * the reader or holds file access they can't see, when the target's row of a used file has fewer actions than the
 * source row (the move would cut access), or when the reader may not make the grant: they lack an action of a row that
 * would be added, or may not pick the target's row a moved node picks (`missingPickAction`). Without the reader's
 * summary of the source flow nothing of a saved node's access is known (its lock, what its surfaces reach), so a move
 * that needs it (`moveNeedsFlowFileAccess`) is refused.
 */
export function flowFilesAfterMove(
    movedNodes: readonly NodeModel[],
    source: FlowFilesOfFlow,
    target: FlowFilesOfFlow
): FlowFilePermission[] | null {
    if (!source.access.isLoaded() && moveNeedsFlowFileAccess(movedNodes)) return null;
    const sourceRows = visibleRows(source.rows);
    const targetRowByFile = new Map(visibleRows(target.rows).map((row) => [row.storage_file, row]));
    const addedRowByFile = new Map<number, FlowFilePermission>();
    /** Whether `row` may travel (or the target's row of its file may serve); false refuses the move. */
    const carries = (row: VisibleFlowFilePermission, pickedViewOnly: boolean | null): boolean => {
        const targetRow = targetRowByFile.get(row.storage_file);
        if (!targetRow) {
            if (addedRowByFile.has(row.storage_file)) return true;
            if (missingPickAction(row, false, source.access) !== null) return false;
            addedRowByFile.set(row.storage_file, row);
            return rowsInside(row, sourceRows).every((inner) => carries(inner, null));
        }
        if (row.actions.some((action) => !targetRow.actions.includes(action))) return false;
        return pickedViewOnly === null || missingPickAction(targetRow, pickedViewOnly, target.access) === null;
    };
    for (const node of movedNodes) {
        if (holdsHiddenFileAccess(node)) return null;
        if (node.backendId !== null && source.access.isNodeLocked(node.type, node.backendId)) return null;
        for (const { row, pickedViewOnly } of flowFileUsesOf(node, sourceRows, source.access)) {
            if (!carries(row, pickedViewOnly)) return null;
        }
    }
    return [...target.rows, ...addedRowByFile.values()];
}

/**
 * Whether judging a move of `nodes` needs the reader's summary of their flow: some node picks a file, or is a saved
 * agent or task node (its surfaces may reach the flow's rows). Without either, no node uses a row or is locked.
 */
export function moveNeedsFlowFileAccess(nodes: readonly NodeModel[]): boolean {
    return nodes.some(
        (node) =>
            storageFilePicksOf(node).length > 0 ||
            (node.backendId !== null && (node.type === NodeType.AGENT || node.type === NodeType.TASK))
    );
}

/**
 * The source rows `node` uses: the rows it picks, and the rows that decide something its surfaces ask for (on the asked
 * path or inside it) and give some of it.
 */
function flowFileUsesOf(
    node: NodeModel,
    sourceRows: readonly VisibleFlowFilePermission[],
    surfaceAccess: Pick<FlowFileAccess, 'surfaceFileRequests'>
): FlowFileUse[] {
    const picks = new Set(storageFilePicksOf(node));
    const pickedViewOnly = picksForViewOnly(node.type);
    const picked = sourceRows
        .filter((row) => picks.has(row.storage_file))
        .map((row): FlowFileUse => ({ row, pickedViewOnly }));
    // A node not saved yet has no access the server knows of.
    const requests = node.backendId === null ? [] : surfaceAccess.surfaceFileRequests(node.type, node.backendId);
    const placedRows = sourceRows.flatMap((row) => {
        const path = row.reference_names?.storage_file;
        return path ? [{ path, row }] : [];
    });
    const reached = new Set<VisibleFlowFilePermission>();
    for (const request of requests) {
        const points = decisionPointsOf(
            request.reference_names.storage_file,
            placedRows.map((placed) => placed.path)
        );
        for (const point of points) {
            const decider = decidingRow(point, placedRows)?.row;
            if (decider?.actions.some((action) => request.requested_actions.includes(action))) reached.add(decider);
        }
        // A row without a path is known only by its file.
        sourceRows
            .filter((row) => !row.reference_names?.storage_file && row.storage_file === request.storage_file)
            .forEach((row) => reached.add(row));
    }
    return [...picked, ...[...reached].map((row): FlowFileUse => ({ row, pickedViewOnly: null }))];
}

/** The rows strictly inside the folder of `folderRow`; none for a file or a row without a path. */
function rowsInside(
    folderRow: VisibleFlowFilePermission,
    rows: readonly VisibleFlowFilePermission[]
): VisibleFlowFilePermission[] {
    const folderPath = folderRow.reference_names?.storage_file;
    if (!folderPath?.endsWith('/')) return [];
    return rows.filter((row) => {
        const path = row.reference_names?.storage_file;
        return !!path && path !== folderPath && coversPath(folderPath, path);
    });
}

function visibleRows(rows: readonly FlowFilePermission[]): VisibleFlowFilePermission[] {
    return rows.filter((row): row is VisibleFlowFilePermission => row.storage_file !== null);
}
