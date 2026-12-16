import { FlowFileAction } from '../models/flow-files.model';

/** A file or folder with actions; a folder's path ends with `/`. */
export interface FlowFilePathActions {
    path: string;
    actions: readonly FlowFileAction[];
}

/**
 * What the flow's rows give of `requested`, by the same path-cover rule the server applies: for each row where one path
 * covers the other, the narrower path with the requested actions the row also has. Empty when the flow gives nothing of
 * it. Used for display and to decide which rows a move between flows carries (`flowFilesAfterMove`); the server still
 * decides at save.
 */
export function givenByFlowFiles(
    requested: FlowFilePathActions,
    flowFiles: readonly FlowFilePathActions[]
): FlowFilePathActions[] {
    return flowFiles.flatMap((row) => {
        const narrower = narrowerPath(requested.path, row.path);
        if (narrower === null) return [];
        const actions = requested.actions.filter((action) => row.actions.includes(action));
        return actions.length > 0 ? [{ path: narrower, actions }] : [];
    });
}

/** Whether `outer` covers `inner`: the same path, or a folder holding it. */
export function coversPath(outer: string, inner: string): boolean {
    return outer === inner || (outer.endsWith('/') && inner.startsWith(outer));
}

/** The narrower of two paths when one covers the other; else null. */
function narrowerPath(left: string, right: string): string | null {
    if (coversPath(left, right)) return right;
    if (coversPath(right, left)) return left;
    return null;
}
