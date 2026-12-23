import { MachineFileAccessRow } from '@shared/components';
import { coversPath, decidingRow } from '@shared/utils';

import { FLOW_FILE_ACTIONS, FlowFileAction, toFileAccessAction } from '../models/flow-files.model';
import { decisionPointsOf, flowFileActionsOn, FlowFilePathActions } from './flow-file-cover.util';

/** What the surfaces of an agent or task node ask for on one file or folder, and what the flow gives of it. */
export interface SurfaceFileRequestNoteEntry {
    /** A folder's ends with `/`. */
    path: string;
    /** The first surface that asks for it; null for the node's own (local) surface. */
    surfaceName: string | null;
    /** In the order of the action matrix's columns. */
    requestedActions: readonly FlowFileAction[];
    /** What the flow gives of `requestedActions`; empty when it gives nothing. */
    givenActions: readonly FlowFileAction[];
}

/** A surface of the node: its name (null for the node's own surface) and its file access rows. */
export interface SurfaceWithFileRows {
    name: string | null;
    storage_items: readonly MachineFileAccessRow[];
}

/** A surface row placed at its path. */
interface PlacedSurfaceRow {
    path: string;
    row: MachineFileAccessRow;
}

/**
 * What `surfaces` ask for, per file or folder, against the rows of the flow the reader may view (`flowFiles`). The
 * same rule the server's summary applies:
 * - an entry exists for each path a surface row allows something on; a row that only denies makes none;
 * - each surface decides an item by the item's own row, else by the nearest folder row above it (unset allows
 *   nothing); an action is asked when some surface allows it there and none denies it;
 * - an entry inside another entry's folder that asks no more than the folder is dropped: the folder speaks for it;
 * - it gets an asked action when, on its path or somewhere inside it, the surfaces ask it and the flow's rows, decided
 *   the same way, give it.
 *
 * A row of a file the reader can't see, or whose path `pathOf` does not know, is skipped. An entry names the first
 * surface that allows something on its path.
 */
export function surfaceFileRequestNoteEntries(
    surfaces: readonly SurfaceWithFileRows[],
    flowFiles: readonly FlowFilePathActions[],
    pathOf: (storageFileId: number) => string | null
): SurfaceFileRequestNoteEntry[] {
    const placedSurfaces = surfaces.map((surface) =>
        surface.storage_items.flatMap((row): PlacedSurfaceRow[] => {
            const path = row.storage_file === null ? null : pathOf(row.storage_file);
            return path === null ? [] : [{ path, row }];
        })
    );
    const surfaceNameByPath = new Map<string, string | null>();
    placedSurfaces.forEach((placedRows, index) => {
        for (const { path, row } of placedRows) {
            const allowsSomething = FLOW_FILE_ACTIONS.some((action) => stateOf(row, action) === 'allow');
            if (allowsSomething && !surfaceNameByPath.has(path)) surfaceNameByPath.set(path, surfaces[index].name);
        }
    });
    const asks = (action: FlowFileAction, path: string): boolean => {
        const states = placedSurfaces.map((placedRows) => {
            const decider = decidingRow(path, placedRows);
            return decider ? stateOf(decider.row, action) : 'unset';
        });
        return states.includes('allow') && !states.includes('deny');
    };
    const rowPaths = [...placedSurfaces.flat().map((placed) => placed.path), ...flowFiles.map((row) => row.path)];

    const requests = [...surfaceNameByPath].flatMap(([path, surfaceName]) => {
        const requestedActions = FLOW_FILE_ACTIONS.filter((action) => asks(action, path));
        return requestedActions.length > 0 ? [{ path, surfaceName, requestedActions }] : [];
    });

    return requests
        .filter(
            (request) =>
                !requests.some(
                    (folder) =>
                        folder.path !== request.path &&
                        coversPath(folder.path, request.path) &&
                        request.requestedActions.every((action) => folder.requestedActions.includes(action))
                )
        )
        .map((request) => ({
            ...request,
            givenActions: givenRequestedActions(request, flowFiles, rowPaths, asks),
        }));
}

/**
 * Of what is asked on `requested.path`, what the flow gives: an action is given when, on that path or on a path of
 * `rowPaths` inside it, it is asked (`asks`) and the flow's rows give it, each item decided by its own row or the
 * nearest folder row above it. The rule of the server's summary; `rowPaths` holds every row path of the asker and the
 * flow.
 */
export function givenRequestedActions(
    requested: { path: string; requestedActions: readonly FlowFileAction[] },
    flowFiles: readonly FlowFilePathActions[],
    rowPaths: readonly string[],
    asks: (action: FlowFileAction, path: string) => boolean
): FlowFileAction[] {
    const points = decisionPointsOf(requested.path, rowPaths);
    return requested.requestedActions.filter((action) =>
        points.some((point) => asks(action, point) && flowFileActionsOn(point, flowFiles).includes(action))
    );
}

function stateOf(row: MachineFileAccessRow, action: FlowFileAction): MachineFileAccessRow['can_view'] {
    return row[`can_${toFileAccessAction(action)}`];
}
