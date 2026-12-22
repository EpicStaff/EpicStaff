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
    /** Rows or surfaces the reader can't see change what is given here; they are never named. */
    affected_by_hidden?: boolean;
}

/** A node with file access: whether it is locked for the reader, and what its surfaces ask for (agent and task). */
export interface FlowStorageAccessSummaryNode extends FlowStorageAccessSummaryNodeReference {
    is_file_access_locked: boolean;
    surface_file_requests: SurfaceFileRequest[];
}

/** What storage does on a path, unlike what the rows say (a storage limit the editor can't prevent). */
export type FlowStorageAccessNoteKind = 'names_visible_in_listing' | 'closed_inside_open';

/** A storage limit on a path the reader may view, for one node of the flow. */
export interface FlowStorageAccessNote extends FlowStorageAccessSummaryNodeReference {
    storage_file: number;
    reference_names: { storage_file: string };
    action: FlowFileAction;
    kind: FlowStorageAccessNoteKind;
    /** The agent page to link; null when there is none to link (a code node, or an agent the reader can't view). */
    agent_definition_id: number | null;
}

/** `GET graphs/{id}/storage-access-summary/`: what the editor can't know itself about the saved flow's file access. */
export interface FlowStorageAccessSummary {
    storage_file_permissions: FlowStorageAccessSummaryRow[];
    nodes: FlowStorageAccessSummaryNode[];
    access_notes?: FlowStorageAccessNote[];
}

/** One file or folder whose actions change for a node, with those actions. */
export interface FlowStorageAccessChange {
    storage_file: number;
    reference_names: { storage_file: string };
    actions: FlowFileAction[];
}

/** A node whose access the unsaved rows would change: what it would get and what it would lose. */
export interface FlowStorageAccessPreviewNode extends FlowStorageAccessSummaryNodeReference {
    gained: FlowStorageAccessChange[];
    lost: FlowStorageAccessChange[];
}

/**
 * `POST graphs/{id}/storage-access-preview/`: what saving the unsaved rows would change, per node the reader may view;
 * `has_hidden_changes` when it also changes access the reader can't see.
 */
export interface FlowStorageAccessPreview {
    nodes: FlowStorageAccessPreviewNode[];
    has_hidden_changes: boolean;
}
