import { FlowFileAction } from './flow-files.model';

/** A node of the flow as the summary names it; `node_type` is the backend's (`python_node`, `agent_node` …). */
export interface FlowStorageAccessSummaryNodeReference {
    node_type: string;
    id: number;
    node_name: string;
}

/** One row of the flow's Flow files with what the reader may do on it and the nodes that use it. */
export interface FlowStorageAccessSummaryRow {
    /** Null for a file the reader can't see: its name is in `reference_names`, and it has no actions allowed. */
    storage_file: number | null;
    reference_names: { storage_file: string };
    actions: FlowFileAction[];
    /** The actions the reader may tick, untick or pick on the row (a folder: on everything inside it). */
    entity_actions_allowed: FlowFileAction[];
    used_by: FlowStorageAccessSummaryNodeReference[];
}

/** A file or folder an agent or task node's surfaces ask for, and what the flow gives on it. */
export interface SurfaceFileRequest {
    storage_file: number;
    reference_names: { storage_file: string };
    requested_actions: FlowFileAction[];
    given_actions: FlowFileAction[];
}

/** A node with file access: whether it is locked for the reader, and what its surfaces ask for (agent and task). */
export interface FlowStorageAccessSummaryNode extends FlowStorageAccessSummaryNodeReference {
    is_file_access_locked: boolean;
    surface_file_requests: SurfaceFileRequest[];
}

/** `GET graphs/{id}/storage-access-summary/`: what the editor can't know itself about the saved flow's file access. */
export interface FlowStorageAccessSummary {
    storage_file_permissions: FlowStorageAccessSummaryRow[];
    nodes: FlowStorageAccessSummaryNode[];
}
