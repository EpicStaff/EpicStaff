import { NodeType } from '@shared/models';

import { ClassificationDecisionTableNodeModel, NodeModel } from '../models/node.model';

type NodeStorageFilePicks = Pick<
    ClassificationDecisionTableNodeModel,
    'graphStorageFilePermissions' | 'preGraphStorageFilePermissions' | 'postGraphStorageFilePermissions'
>;

type NodeStorageFilePicksWireKey =
    | 'graph_storage_file_permissions'
    | 'pre_graph_storage_file_permissions'
    | 'post_graph_storage_file_permissions';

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

/** `wireKey` with the picks for a save, a hidden pick (`null`) as it is; nothing when the node holds none (the server keeps its own). */
export function storageFilePicksPayload(
    picks: (number | null)[] | undefined,
    wireKey: NodeStorageFilePicksWireKey = 'graph_storage_file_permissions'
): Partial<Record<NodeStorageFilePicksWireKey, (number | null)[]>> {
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

/**
 * The node with its picks and the file rows of an agent or task node's inline surface cut to the files the user can
 * see, and how many were cut. A pick or a row of a file the user can't see (`null`) belongs to the source node only: a
 * new node can't be given it (the backend refuses it).
 */
export function withoutHiddenStorageAccessRows<T extends NodeModel>(node: T): { node: T; droppedCount: number } {
    let droppedCount = 0;
    const visible = <R>(items: R[], isHidden: (item: R) => boolean): R[] => {
        const kept = items.filter((item) => !isHidden(item));
        droppedCount += items.length - kept.length;
        return kept;
    };
    const picks = node as NodeStorageFilePicks;
    const fields = PICK_FIELDS.filter((field) => picks[field] !== undefined);
    const cut: NodeModel = {
        ...node,
        ...Object.fromEntries(fields.map((field) => [field, visible(picks[field]!, (pick) => pick === null)])),
    };
    if (cut.type !== NodeType.AGENT && cut.type !== NodeType.TASK) return { node: cut as T, droppedCount };
    const surface = cut.data.inline_surface;
    if (!surface) return { node: cut as T, droppedCount };
    const storageItems = visible(surface.storage_items, (row) => row.storage_file === null);
    const data = { ...cut.data, inline_surface: { ...surface, storage_items: storageItems } };
    return { node: { ...cut, data } as T, droppedCount };
}

/** Whether the node holds a pick or an inline surface row of a file the user can't see. */
export function hasHiddenStorageAccessRows(node: NodeModel): boolean {
    return withoutHiddenStorageAccessRows(node).droppedCount > 0;
}
