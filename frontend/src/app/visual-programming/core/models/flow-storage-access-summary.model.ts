/** An action a node may take on a file or folder, as the file access lists name it. */
export type FileAccessAction = 'list' | 'view' | 'edit' | 'delete';

/** A node that may act on a file or folder of the flow's summary. */
export interface FlowStorageAccessSummaryNode {
    /** The backend node model name, e.g. `AgentNode`, `PythonNode`. */
    node_type: string;
    /** The node's backend id. */
    node_id: number;
    node_name: string;
    actions: FileAccessAction[];
}

/** One file or folder that nodes of the flow may act on (`GET graphs/{id}/storage-access-summary/`). */
export interface FlowStorageAccessSummaryItem {
    /** Null for a file the reader can't see; its path is still given. */
    storage_file: number | null;
    path: string;
    item_type: 'file' | 'folder';
    nodes: FlowStorageAccessSummaryNode[];
}
