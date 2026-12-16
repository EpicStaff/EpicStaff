import { NodeType } from '@shared/models';

import { FlowFileAction } from '../models/flow-files.model';
import {
    FlowStorageAccessSummary,
    FlowStorageAccessSummaryNode,
    FlowStorageAccessSummaryNodeReference,
    FlowStorageAccessSummaryRow,
    SurfaceFileRequest,
} from '../models/flow-storage-access-summary.model';

/** The summary's `node_type` of each editor node type that has file access. */
const SUMMARY_NODE_TYPE: Readonly<Partial<Record<NodeType, string>>> = {
    [NodeType.AGENT]: 'agent_node',
    [NodeType.TASK]: 'task_node',
    [NodeType.PYTHON]: 'python_node',
    [NodeType.WEBHOOK_TRIGGER]: 'webhook_trigger_node',
    [NodeType.CLASSIFICATION_TABLE]: 'classification_decision_table_node',
    [NodeType.FILE_EXTRACTOR]: 'file_extractor_node',
    [NodeType.AUDIO_TO_TEXT]: 'audio_transcription_node',
};

const NO_NODES: readonly FlowStorageAccessSummaryNodeReference[] = [];
const NO_REQUESTS: readonly SurfaceFileRequest[] = [];

/**
 * The reader's file access in one saved flow, as the server's summary of it gives it
 * (`GET graphs/{id}/storage-access-summary/`); `null` when the summary is not held (not loaded, or its load failed).
 */
export class FlowFileAccess {
    private readonly rowByStorageFileId: ReadonlyMap<number, FlowStorageAccessSummaryRow>;
    private readonly nodeByKey: ReadonlyMap<string, FlowStorageAccessSummaryNode>;

    constructor(private readonly summary: FlowStorageAccessSummary | null) {
        this.rowByStorageFileId = new Map(
            (summary?.storage_file_permissions ?? []).flatMap((row): [number, FlowStorageAccessSummaryRow][] =>
                row.storage_file === null ? [] : [[row.storage_file, row]]
            )
        );
        this.nodeByKey = new Map(
            (summary?.nodes ?? []).map((node): [string, FlowStorageAccessSummaryNode] => [
                nodeKey(node.node_type, node.id),
                node,
            ])
        );
    }

    /** A summary with no rows and no nodes: of a flow made by a move, or of nodes that use no files. */
    public static empty(): FlowFileAccess {
        return new FlowFileAccess({ storage_file_permissions: [], nodes: [] });
    }

    /** Whether the summary is held. Without it nothing is known of the reader's actions on saved rows. */
    public isLoaded(): boolean {
        return this.summary !== null;
    }

    /** Every node with file access the summary lists; empty without a summary. */
    public nodes(): readonly FlowStorageAccessSummaryNode[] {
        return this.summary?.nodes ?? [];
    }

    /**
     * The actions the reader holds on the saved row of `storageFileId` (a folder: on everything inside it); null when
     * the summary has no such row: a row added since the last save, or, when `isLoaded` is false, unknown.
     */
    public heldActions(storageFileId: number): FlowFileAction[] | null {
        return this.rowByStorageFileId.get(storageFileId)?.entity_actions_allowed ?? null;
    }

    /** The nodes that use the saved row of `storageFileId`, as of the last save. */
    public nodesUsing(storageFileId: number): readonly FlowStorageAccessSummaryNodeReference[] {
        return this.rowByStorageFileId.get(storageFileId)?.used_by ?? NO_NODES;
    }

    /** Whether the saved node `id` of `nodeType` uses files the reader does not hold in full. */
    public isNodeLocked(nodeType: NodeType, id: number): boolean {
        return this.summaryNode(nodeType, id)?.is_file_access_locked ?? false;
    }

    /** What the surfaces of the saved agent or task node `id` ask for, on files the reader may view. */
    public surfaceFileRequests(nodeType: NodeType, id: number): readonly SurfaceFileRequest[] {
        return this.summaryNode(nodeType, id)?.surface_file_requests ?? NO_REQUESTS;
    }

    private summaryNode(nodeType: NodeType, id: number): FlowStorageAccessSummaryNode | undefined {
        const summaryNodeType = SUMMARY_NODE_TYPE[nodeType];
        return summaryNodeType ? this.nodeByKey.get(nodeKey(summaryNodeType, id)) : undefined;
    }
}

/** Whether `reference` (from `nodesUsing` or `nodes`) is the saved node `id` of `nodeType`. */
export function isSummaryNodeOf(
    reference: FlowStorageAccessSummaryNodeReference,
    nodeType: NodeType,
    id: number
): boolean {
    return reference.id === id && reference.node_type === SUMMARY_NODE_TYPE[nodeType];
}

function nodeKey(summaryNodeType: string, id: number): string {
    return `${summaryNodeType}:${id}`;
}
