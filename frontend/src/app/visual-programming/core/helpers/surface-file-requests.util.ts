import { MachineFileAccessRow } from '@shared/components';
import { coversPath, decidingRow } from '@shared/utils';

import { FLOW_FILE_ACTIONS, FlowFileAction, toFileAccessAction } from '../models/flow-files.model';
import { decisionPointsOf, flowFileActionsOn, FlowFilePathActions } from './flow-file-cover.util';

/** What the surfaces of an agent or task node ask for on one file or folder, and what the flow gives of it. */
export interface SurfaceFileRequestNoteEntry {
    /** A folder's ends with `/`. */
    path: string;
    /** Every surface that allows something on it, in surface order. */
    surfaceNames: readonly string[];
    /** What the surfaces ask together, in the order of the action matrix's columns. */
    requestedActions: readonly FlowFileAction[];
    /** What the flow gives of `requestedActions`; empty when it gives nothing. */
    givenActions: readonly FlowFileAction[];
}

/** A surface of the node: the name the note shows for it and its file access rows. */
export interface SurfaceWithFileRows {
    name: string;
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
 *   the same way, give it;
 * - a path of a row inside an asked entry (not asked itself) is an entry too when, by the access the node's run gets
 *   (surfaces and flow both allow, a folder closed inside an open one stays closed), it closes an asked action the
 *   folder it lies in gets, and gets less than is asked: it asks what the surfaces ask on it (List only on a folder)
 *   and gets what the node gets on that path alone (`narrowedInside`).
 *
 * A row of a file the reader can't see, or whose path `pathOf` does not know, is skipped. An entry names every surface
 * that allows something on its path, in surface order. Entries are sorted by path, as the server sorts them.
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
    const surfaceNamesByPath = new Map<string, string[]>();
    placedSurfaces.forEach((placedRows, index) => {
        const surfaceName = surfaces[index].name;
        for (const { path, row } of placedRows) {
            if (!FLOW_FILE_ACTIONS.some((action) => stateOf(row, action) === 'allow')) continue;
            const surfaceNames = surfaceNamesByPath.get(path) ?? [];
            if (!surfaceNames.includes(surfaceName)) surfaceNamesByPath.set(path, [...surfaceNames, surfaceName]);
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

    const requests = [...surfaceNamesByPath].flatMap(([path, surfaceNames]) => {
        const requestedActions = FLOW_FILE_ACTIONS.filter((action) => asks(action, path));
        return requestedActions.length > 0 ? [{ path, surfaceNames, requestedActions }] : [];
    });

    const asked = requests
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
    const askedPaths = asked.map((request) => request.path);
    const surfaceNamesAllowingOn = (path: string, actions: readonly FlowFileAction[]): string[] =>
        surfaces
            .filter((_, index) => {
                const decider = decidingRow(path, placedSurfaces[index]);
                return decider !== undefined && actions.some((action) => stateOf(decider.row, action) === 'allow');
            })
            .map((surface) => surface.name);
    const inside = narrowedInside(rowPaths, askedPaths, flowFiles, asks).map((request) => ({
        ...request,
        surfaceNames: surfaceNamesAllowingOn(request.path, request.requestedActions),
    }));
    return [...asked, ...inside].sort((first, second) =>
        first.path < second.path ? -1 : first.path > second.path ? 1 : 0
    );
}

/**
 * The paths among `rowPaths` inside an asked one (`askedPaths`, not asked themselves) where the node gets less than is
 * asked: what it gets on the path closes an asked action it gets on the folder the path lies in, and it does not get
 * all that is asked there. What the node gets is the enforced access (`enforcedAllows`). Each asks what the surfaces
 * ask on it (List only on a folder) and is given what the node gets on it alone. The server's rule (`_narrowed_inside`)
 * for the rows the reader can view.
 */
function narrowedInside(
    rowPaths: readonly string[],
    askedPaths: readonly string[],
    flowFiles: readonly FlowFilePathActions[],
    asks: (action: FlowFileAction, path: string) => boolean
): { path: string; requestedActions: FlowFileAction[]; givenActions: FlowFileAction[] }[] {
    const machinePaths = [...new Set(rowPaths)];
    const gets = (action: FlowFileAction, path: string): boolean =>
        enforcedAllows(action, path, machinePaths, flowFiles, asks);
    return machinePaths.flatMap((path) => {
        if (askedPaths.includes(path) || !askedPaths.some((askedPath) => coversPath(askedPath, path))) return [];
        const requestedActions = FLOW_FILE_ACTIONS.filter(
            (action) => (action !== 'list' || isFolder(path)) && asks(action, path)
        );
        const folder = foldersAbove(path)[0];
        const closesGivenAbove = requestedActions.some(
            (action) => folder !== undefined && gets(action, folder) && !gets(action, path)
        );
        const givenActions = requestedActions.filter((action) => gets(action, path));
        return closesGivenAbove && givenActions.length < requestedActions.length
            ? [{ path, requestedActions, givenActions }]
            : [];
    });
}

/**
 * Whether the node gets `action` on `path` as its run's credential gives it (the server's `enforced` over `intersect`):
 * the surfaces ask it there (`asks`), the flow's rows give it there, and no folder above closes it while a folder above
 * that one opens it (the Deny above beats the Allow below). The folders judged are those of `machinePaths`, the row
 * paths of the surfaces and the flow. List on a file gives nothing.
 */
function enforcedAllows(
    action: FlowFileAction,
    path: string,
    machinePaths: readonly string[],
    flowFiles: readonly FlowFilePathActions[],
    asks: (action: FlowFileAction, path: string) => boolean
): boolean {
    const intersectedAllows = (at: string): boolean =>
        (action !== 'list' || isFolder(at)) && asks(action, at) && flowFileActionsOn(at, flowFiles).includes(action);
    if (!intersectedAllows(path)) return false;
    let opened = false;
    for (const folder of foldersAbove(path).reverse()) {
        if (!machinePaths.includes(folder)) continue;
        const allowed = intersectedAllows(folder);
        if (opened && !allowed) return false;
        opened ||= allowed;
    }
    return true;
}

function isFolder(path: string): boolean {
    return path.endsWith('/');
}

/** The folders `path` lies in, nearest first (`a/b/`, `a/` for `a/b/c.txt` and `a/b/c/`); none at the top. */
function foldersAbove(path: string): string[] {
    const segments = (isFolder(path) ? path.slice(0, -1) : path).split('/').slice(0, -1);
    return segments.map((_, index) => segments.slice(0, segments.length - index).join('/') + '/');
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
