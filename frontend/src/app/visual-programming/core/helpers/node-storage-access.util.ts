import type { MachineFileAccessRow } from '@shared/components';
import { NodeType } from '@shared/models';

import { ClassificationDecisionTableNodeModel, NodeModel } from '../models/node.model';

type NodeStorageAccessLists = Pick<
    ClassificationDecisionTableNodeModel,
    'storageAccessList' | 'preStorageAccessList' | 'postStorageAccessList'
>;

/** The node types with one file access list; a classification decision table has two, for its pre and post code. */
const ONE_LIST_NODE_TYPES: ReadonlySet<NodeType> = new Set([
    NodeType.PYTHON,
    NodeType.WEBHOOK_TRIGGER,
    NodeType.FILE_EXTRACTOR,
    NodeType.AUDIO_TO_TEXT,
]);

/** The empty lists a node created in the editor starts with; nothing for a type without a list. */
export function newNodeStorageAccessLists(type: NodeType): NodeStorageAccessLists {
    if (type === NodeType.CLASSIFICATION_TABLE) return { preStorageAccessList: [], postStorageAccessList: [] };
    return ONE_LIST_NODE_TYPES.has(type) ? { storageAccessList: [] } : {};
}

/** `field` with the rows for a save, every row as it is; nothing when the node holds no list (the server keeps its own). */
export function storageAccessListPayload(
    rows: MachineFileAccessRow[] | undefined,
    field: 'storage_access_list' | 'pre_storage_access_list' | 'post_storage_access_list' = 'storage_access_list'
): Partial<Record<typeof field, MachineFileAccessRow[]>> {
    return rows ? { [field]: rows } : {};
}

/** The files and folders the node's lists name, every list of it; rows of files the user can't see have no id. */
export function storageAccessFileIds(node: NodeModel): Set<number> {
    const lists = node as NodeStorageAccessLists;
    const rows = [
        ...(lists.storageAccessList ?? []),
        ...(lists.preStorageAccessList ?? []),
        ...(lists.postStorageAccessList ?? []),
    ];
    return new Set(rows.flatMap((row) => (row.storage_file === null ? [] : [row.storage_file])));
}

/** Whether any list of the node has a row. */
export function hasStorageAccessRows(node: NodeModel): boolean {
    const lists = node as NodeStorageAccessLists;
    return [lists.storageAccessList, lists.preStorageAccessList, lists.postStorageAccessList].some(
        (rows) => (rows?.length ?? 0) > 0
    );
}

/**
 * The node with every list cut to the rows of files the user can see, and how many rows were cut: its file access
 * lists, and the file rows of an agent or task node's inline surface. A row of a file the user can't see
 * (`storage_file: null`) belongs to the source node only: a new node can't be given it (the backend refuses it).
 */
export function withoutHiddenStorageAccessRows<T extends NodeModel>(node: T): { node: T; droppedCount: number } {
    let droppedCount = 0;
    const visibleRows = <R extends { storage_file: number | null }>(rows: R[]): R[] => {
        const visible = rows.filter((row) => row.storage_file !== null);
        droppedCount += rows.length - visible.length;
        return visible;
    };
    const lists = node as NodeStorageAccessLists;
    const keys = (['storageAccessList', 'preStorageAccessList', 'postStorageAccessList'] as const).filter(
        (key) => lists[key] !== undefined
    );
    const cut: NodeModel = { ...node, ...Object.fromEntries(keys.map((key) => [key, visibleRows(lists[key]!)])) };
    if (cut.type !== NodeType.AGENT && cut.type !== NodeType.TASK) return { node: cut as T, droppedCount };
    const surface = cut.data.inline_surface;
    if (!surface) return { node: cut as T, droppedCount };
    const data = { ...cut.data, inline_surface: { ...surface, storage_items: visibleRows(surface.storage_items) } };
    return { node: { ...cut, data } as T, droppedCount };
}

/** Whether the node holds a row of a file the user can't see, in a list or in its inline surface. */
export function hasHiddenStorageAccessRows(node: NodeModel): boolean {
    return withoutHiddenStorageAccessRows(node).droppedCount > 0;
}
