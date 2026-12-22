import { FlowFileAction } from '../models/flow-files.model';

/** A file or folder with actions; a folder's path ends with `/`. */
export interface FlowFilePathActions {
    path: string;
    actions: readonly FlowFileAction[];
}

/**
 * The row of `rows` that decides the item at `path`: its own row, else the nearest folder row above it; undefined when
 * none does (then nothing is given there).
 */
export function decidingRow<T extends { path: string }>(path: string, rows: readonly T[]): T | undefined {
    let nearest: T | undefined;
    for (const row of rows) {
        if (coversPath(row.path, path) && (!nearest || row.path.length > nearest.path.length)) nearest = row;
    }
    return nearest;
}

/** The actions `rows` give on the item at `path`: those of the row deciding it; none without one. */
export function flowFileActionsOn(path: string, rows: readonly FlowFilePathActions[]): readonly FlowFileAction[] {
    return decidingRow(path, rows)?.actions ?? [];
}

/**
 * The paths where what rows give at `path` or inside it can differ: `path` itself and every path of `rowPaths` inside
 * it. Anything else inside `path` is decided as one of these is.
 */
export function decisionPointsOf(path: string, rowPaths: readonly string[]): string[] {
    return [path, ...new Set(rowPaths.filter((rowPath) => rowPath !== path && coversPath(path, rowPath)))];
}

/**
 * Of `requested.actions`, those the flow's rows give on `requested.path` or on something inside it, each item decided
 * by its own row or the nearest folder row above it: the server's rule. Used for display; the server decides at save.
 */
export function givenByFlowFiles(
    requested: FlowFilePathActions,
    flowFiles: readonly FlowFilePathActions[]
): FlowFileAction[] {
    const points = decisionPointsOf(
        requested.path,
        flowFiles.map((row) => row.path)
    );
    return requested.actions.filter((action) =>
        points.some((point) => flowFileActionsOn(point, flowFiles).includes(action))
    );
}

/** Whether `outer` covers `inner`: the same path, or a folder holding it. */
export function coversPath(outer: string, inner: string): boolean {
    return outer === inner || (outer.endsWith('/') && inner.startsWith(outer));
}
