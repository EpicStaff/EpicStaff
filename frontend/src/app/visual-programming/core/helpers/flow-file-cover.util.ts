import { coversPath, decidingRow } from '@shared/utils';

import { FlowFileAction } from '../models/flow-files.model';

/** A file or folder with actions; a folder's path ends with `/`. */
export interface FlowFilePathActions {
    path: string;
    actions: readonly FlowFileAction[];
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
