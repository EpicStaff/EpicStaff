import { MachineFileAccessRow } from '@shared/components';

import { FLOW_FILE_ACTIONS, FlowFileAction, toFileAccessAction } from '../models/flow-files.model';
import { coversPath, FlowFilePathActions, givenByFlowFiles } from './flow-file-cover.util';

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

/** One action a surface row allows or denies on a path. */
interface PathAction {
    path: string;
    action: FlowFileAction;
}

/**
 * What `surfaces` ask for, per file or folder, against the rows of the flow the reader may view (`flowFiles`). The
 * same rule the server's summary applies:
 * - an entry exists for each path a surface row allows something on; a row that only denies makes none;
 * - it asks the actions allowed on the path or on a folder holding it, less those a deny on the path or on a folder
 *   holding it takes away; an entry asking nothing is dropped;
 * - an entry inside another entry's folder that asks no more than the folder is dropped: the folder speaks for it;
 * - it gets an asked action when a flow row with that action overlaps the path and no deny of that action is on or
 *   above the narrower of the two paths.
 *
 * A row of a file the reader can't see, or whose path `pathOf` does not know, is skipped. An entry names the first
 * surface that allows something on its path.
 */
export function surfaceFileRequestNoteEntries(
    surfaces: readonly SurfaceWithFileRows[],
    flowFiles: readonly FlowFilePathActions[],
    pathOf: (storageFileId: number) => string | null
): SurfaceFileRequestNoteEntry[] {
    const allows: PathAction[] = [];
    const denies: PathAction[] = [];
    const surfaceNameByPath = new Map<string, string | null>();
    for (const surface of surfaces) {
        for (const row of surface.storage_items) {
            const path = row.storage_file === null ? null : pathOf(row.storage_file);
            if (path === null) continue;
            for (const action of FLOW_FILE_ACTIONS) {
                const state = row[`can_${toFileAccessAction(action)}`];
                if (state === 'allow') allows.push({ path, action });
                if (state === 'deny') denies.push({ path, action });
            }
            if (!surfaceNameByPath.has(path) && allows.some((allow) => allow.path === path)) {
                surfaceNameByPath.set(path, surface.name);
            }
        }
    }
    const isDenied = (action: FlowFileAction, path: string): boolean =>
        denies.some((deny) => deny.action === action && coversPath(deny.path, path));

    const requests = [...surfaceNameByPath].flatMap(([path, surfaceName]) => {
        const requestedActions = FLOW_FILE_ACTIONS.filter(
            (action) =>
                allows.some((allow) => allow.action === action && coversPath(allow.path, path)) &&
                !isDenied(action, path)
        );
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
            givenActions: request.requestedActions.filter((action) =>
                givenByFlowFiles({ path: request.path, actions: [action] }, flowFiles).some(
                    (cover) => !isDenied(action, cover.path)
                )
            ),
        }));
}
