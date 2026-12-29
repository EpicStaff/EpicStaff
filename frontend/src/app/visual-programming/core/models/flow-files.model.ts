import { FileAccessAction } from '@shared/models';

/** An action a flow gives its nodes on a file or folder, as the API names it (the role codes). */
export type FlowFileAction = 'list' | 'read' | 'update' | 'delete';

/**
 * One row of the flow's Flow files: a Storage file or folder and the actions the flow's nodes may get on it. A row of
 * a file the reader can't see has `storage_file: null` and its name in `reference_names`; it is sent back as it is.
 */
export interface FlowFilePermission {
    storage_file: number | null;
    actions: FlowFileAction[];
    /** Read only, never sent: `storage_file` is the file's name, given also when the reader can't see the file. */
    reference_names?: { storage_file?: string | null };
}

/** A row of a file the reader can see. */
export type VisibleFlowFilePermission = FlowFilePermission & { storage_file: number };

/**
 * The rows as the server keeps them: each its file and its actions, the actions and the rows in one fixed order (the
 * server stores neither order). `reference_names` is left out: it is read only.
 */
export function canonicalStorageFilePermissions(rows: readonly FlowFilePermission[]): FlowFilePermission[] {
    return rows
        .map(({ storage_file, actions }) => {
            const row: FlowFilePermission = { storage_file, actions: [...actions].sort() };
            return { row, key: JSON.stringify(row) };
        })
        .sort((left, right) => left.key.localeCompare(right.key))
        .map(({ row }) => row);
}

/** Every action, in the order of the action matrix's columns. */
export const FLOW_FILE_ACTIONS: readonly FlowFileAction[] = ['list', 'read', 'update', 'delete'];

/** The UI's name of each action. */
export const FLOW_FILE_ACTION_LABEL: Readonly<Record<FlowFileAction, string>> = {
    list: 'List',
    read: 'View',
    update: 'Edit',
    delete: 'Delete',
};

/** The icon of each action: the one on its column in the Flow files table. */
export const FLOW_FILE_ACTION_ICON: Readonly<Record<FlowFileAction, string>> = {
    list: 'list',
    read: 'eye',
    update: 'edit',
    delete: 'trash',
};

/** The API's field of a node's picks; a classification decision table has one for its pre code and one for its post code. */
export type FlowFilePicksWireKey =
    | 'graph_storage_file_permissions'
    | 'pre_graph_storage_file_permissions'
    | 'post_graph_storage_file_permissions';

/**
 * A node's `reference_names` of its picks: per pick field, the name of each picked file by its id, also of a file the
 * reader can't see (its pick reads as `null`).
 */
export type FlowFilePickNames = Readonly<Partial<Record<FlowFilePicksWireKey, Readonly<Record<string, string>>>>>;

const FILE_ACCESS_ACTION_BY_FLOW_FILE_ACTION: Readonly<Record<FlowFileAction, FileAccessAction>> = {
    list: 'list',
    read: 'view',
    update: 'edit',
    delete: 'delete',
};

const FLOW_FILE_ACTION_BY_FILE_ACCESS_ACTION: Readonly<Record<FileAccessAction, FlowFileAction>> = {
    list: 'list',
    view: 'read',
    edit: 'update',
    delete: 'delete',
};

/** The action matrix's name of a flow file action. */
export function toFileAccessAction(action: FlowFileAction): FileAccessAction {
    return FILE_ACCESS_ACTION_BY_FLOW_FILE_ACTION[action];
}

/** The API's name of an action of the action matrix. */
export function toFlowFileAction(action: FileAccessAction): FlowFileAction {
    return FLOW_FILE_ACTION_BY_FILE_ACCESS_ACTION[action];
}
