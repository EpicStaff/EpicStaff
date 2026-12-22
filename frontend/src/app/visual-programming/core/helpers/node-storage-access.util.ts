import { NodeType } from '@shared/models';

import {
    FlowFileAction,
    FlowFilePermission,
    FlowFilePicksWireKey,
    VisibleFlowFilePermission,
} from '../models/flow-files.model';
import { ClassificationDecisionTableNodeModel, NodeModel } from '../models/node.model';
import { FlowFileAccess } from './flow-file-access.util';
import { coversPath } from './flow-file-cover.util';

/** The paste toast when a pasted node lost picks the flow it lands in can't honour (`withFlowFilePicksHonoured`). */
export const FILE_PICKS_NOT_PASTED_MESSAGE =
    "Some file picks were not pasted: this flow doesn't have those files or you can't use them.";

/** The paste toast when a pasted agent or task node lost inline surface rows (`withoutHiddenInlineSurfaceFiles`). */
export const INLINE_SURFACE_FILES_NOT_PASTED_MESSAGE =
    "Some files of the agent's surface were not pasted: you don't have access to them.";

type NodeStorageFilePicks = Pick<
    ClassificationDecisionTableNodeModel,
    'graphStorageFilePermissions' | 'preGraphStorageFilePermissions' | 'postGraphStorageFilePermissions'
>;

const PICK_FIELDS = [
    'graphStorageFilePermissions',
    'preGraphStorageFilePermissions',
    'postGraphStorageFilePermissions',
] as const;

/** The node types with one slot of picks; a classification decision table has two, for its pre and post code. */
const ONE_SLOT_NODE_TYPES: ReadonlySet<NodeType> = new Set([
    NodeType.PYTHON,
    NodeType.WEBHOOK_TRIGGER,
    NodeType.FILE_EXTRACTOR,
    NodeType.AUDIO_TO_TEXT,
]);

/** The node types that get View of a picked row and nothing else. */
const VIEW_ONLY_NODE_TYPES: ReadonlySet<NodeType> = new Set([NodeType.FILE_EXTRACTOR, NodeType.AUDIO_TO_TEXT]);

/** The reader's actions a pick can need, in the order a refusal names the first one missing. */
const PICK_ACTIONS: readonly FlowFileAction[] = ['read', 'update', 'delete'];

/** The empty picks a node created in the editor starts with; nothing for a type without picks. */
export function newNodeStorageFilePicks(type: NodeType): NodeStorageFilePicks {
    if (type === NodeType.CLASSIFICATION_TABLE) {
        return { preGraphStorageFilePermissions: [], postGraphStorageFilePermissions: [] };
    }
    return ONE_SLOT_NODE_TYPES.has(type) ? { graphStorageFilePermissions: [] } : {};
}

/** Whether some slot of the node picks the row of `storageFileId`. */
export function picksStorageFile(node: NodeModel, storageFileId: number): boolean {
    const picks = node as NodeStorageFilePicks;
    return PICK_FIELDS.some((field) => picks[field]?.includes(storageFileId) ?? false);
}

/**
 * The node with only the picks of files `rows` hold; the node itself when it holds no other. The server drops a pick
 * with its row and refuses a pick of a file that is no row of the flow. A hidden pick (`null`) is kept: its row is one
 * the reader can't see, and the server keeps both.
 */
export function withPicksOfFlowFileRows<T extends NodeModel>(node: T, rows: readonly FlowFilePermission[]): T {
    const rowIds = new Set(rows.map((row) => row.storage_file));
    const isHeld = (pick: number | null): boolean => pick === null || rowIds.has(pick);
    const picks = node as NodeStorageFilePicks;
    const fields = PICK_FIELDS.filter((field) => picks[field]?.some((pick) => !isHeld(pick)));
    if (fields.length === 0) return node;
    return { ...node, ...Object.fromEntries(fields.map((field) => [field, picks[field]!.filter(isHeld)])) };
}

/** `wireKey` with the picks for a save, a hidden pick (`null`) as it is; nothing when the node holds none (the server keeps its own). */
export function storageFilePicksPayload(
    picks: (number | null)[] | undefined,
    wireKey: FlowFilePicksWireKey = 'graph_storage_file_permissions'
): Partial<Record<FlowFilePicksWireKey, (number | null)[]>> {
    return picks ? { [wireKey]: picks } : {};
}

/**
 * The picks in one fixed order, ids ascending and hidden picks (`null`) last, each kept: the server stores no order, so
 * the order of a node's picks is never a change. For comparisons only; a save sends the order the node holds.
 */
export function sortedStorageFilePicks(picks: (number | null)[] | undefined): (number | null)[] | undefined {
    return (
        picks &&
        [...picks].sort((left, right) => (left ?? Number.POSITIVE_INFINITY) - (right ?? Number.POSITIVE_INFINITY))
    );
}

/** The node with every slot of picks in the order `sortedStorageFilePicks` gives; the node itself when it has none. */
export function withSortedStorageFilePicks<T extends NodeModel>(node: T): T {
    const picks = node as NodeStorageFilePicks;
    const fields = PICK_FIELDS.filter((field) => picks[field] !== undefined);
    if (fields.length === 0) return node;
    return { ...node, ...Object.fromEntries(fields.map((field) => [field, sortedStorageFilePicks(picks[field])])) };
}

/** Whether nodes of this type only ever View a picked row (File Extractor, Audio): their pick needs View only. */
export function picksForViewOnly(type: NodeType): boolean {
    return VIEW_ONLY_NODE_TYPES.has(type);
}

/** Every file the node picks, in any slot; a hidden pick (`null`) included. */
export function storageFilePicksOf(node: NodeModel): (number | null)[] {
    const picks = node as NodeStorageFilePicks;
    return PICK_FIELDS.flatMap((field) => picks[field] ?? []);
}

/**
 * The first action the reader lacks to let a node pick `row`, or null when they may: picking is a grant, so they must
 * hold every action the node gets from the row (`viewOnly`: View; else every action the row gives, List on a folder
 * judged as View). Without the summary (`isLoaded` false) nothing is known, so nothing may be picked. A row the summary
 * lacks was added in this session: the Flow files dialog let the reader tick only what they hold.
 */
export function missingPickAction(
    row: VisibleFlowFilePermission,
    viewOnly: boolean,
    access: Pick<FlowFileAccess, 'isLoaded' | 'heldActions'>
): FlowFileAction | null {
    const held = access.isLoaded() ? access.heldActions(row.storage_file) : [];
    if (held === null) return null;
    const needed: readonly FlowFileAction[] = viewOnly
        ? ['read']
        : givenActions(row).map((action) => (action === 'list' ? 'read' : action));
    return PICK_ACTIONS.find((action) => needed.includes(action) && !held.includes(action)) ?? null;
}

/**
 * Whether a pick of `row` gives a node nothing ("Closed in this flow"): a pick only narrows the flow, and neither the
 * row nor any of `rows` under it gives an action. Rows the reader can't see count by their path like any other.
 */
export function isClosedInFlow(row: FlowFilePermission, rows: readonly FlowFilePermission[]): boolean {
    const path = row.reference_names?.storage_file;
    const rowsUnder = path ? rows.filter((other) => coversPath(path, other.reference_names?.storage_file ?? '')) : [];
    return ![row, ...rowsUnder].some((other) => givenActions(other).length > 0);
}

/** The actions `row` gives: List only on a folder, as storage lists folders and never a single file. */
function givenActions(row: FlowFilePermission): FlowFileAction[] {
    const isFolder = row.reference_names?.storage_file?.endsWith('/') ?? false;
    return row.actions.filter((action) => isFolder || action !== 'list');
}

/**
 * The node with only the picks a flow with `rows` can honour (a row of the same file the reader may pick,
 * `missingPickAction`), and whether any was dropped. A hidden pick (`null`) is never kept: it is the source node's only.
 */
export function withFlowFilePicksHonoured<T extends NodeModel>(
    node: T,
    rows: readonly FlowFilePermission[],
    access: Pick<FlowFileAccess, 'isLoaded' | 'heldActions'>
): { node: T; droppedPicks: boolean } {
    const rowByStorageFileId = new Map(
        rows.flatMap((row): [number, VisibleFlowFilePermission][] =>
            row.storage_file === null ? [] : [[row.storage_file, { ...row, storage_file: row.storage_file }]]
        )
    );
    const viewOnly = picksForViewOnly(node.type);
    const isHonoured = (pick: number | null): boolean => {
        const row = pick === null ? undefined : rowByStorageFileId.get(pick);
        return !!row && missingPickAction(row, viewOnly, access) === null;
    };
    const picks = node as NodeStorageFilePicks;
    const fields = PICK_FIELDS.filter((field) => picks[field] !== undefined);
    const kept = Object.fromEntries(fields.map((field) => [field, picks[field]!.filter(isHonoured)]));
    const droppedPicks = fields.some((field) => kept[field].length < picks[field]!.length);
    return { node: { ...node, ...kept }, droppedPicks };
}

/**
 * The node with the file rows of an agent or task node's inline surface cut to the files the user has access to, and
 * whether any was cut. A row of a file the user can't see (`null`) belongs to the source node only: a new node can't be
 * given it (the backend refuses it).
 */
export function withoutHiddenInlineSurfaceFiles<T extends NodeModel>(node: T): { node: T; droppedFiles: boolean } {
    const typed: NodeModel = node;
    if (typed.type !== NodeType.AGENT && typed.type !== NodeType.TASK) return { node, droppedFiles: false };
    const surface = typed.data.inline_surface;
    if (!surface) return { node, droppedFiles: false };
    const storageItems = surface.storage_items.filter((row) => row.storage_file !== null);
    if (storageItems.length === surface.storage_items.length) return { node, droppedFiles: false };
    const data = { ...typed.data, inline_surface: { ...surface, storage_items: storageItems } };
    return { node: { ...typed, data } as T, droppedFiles: true };
}

/** Whether the node holds a pick or an inline surface row of a file the user can't see. */
export function holdsHiddenFileAccess(node: NodeModel): boolean {
    return storageFilePicksOf(node).includes(null) || withoutHiddenInlineSurfaceFiles(node).droppedFiles;
}
