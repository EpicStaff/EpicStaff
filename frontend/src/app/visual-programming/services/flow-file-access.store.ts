import { computed, inject, Injectable, signal } from '@angular/core';
import { NodeType } from '@shared/models';
import { Subscription } from 'rxjs';

import { FlowFileAction } from '../core/models/flow-files.model';
import {
    FlowStorageAccessSummary,
    FlowStorageAccessSummaryNode,
    FlowStorageAccessSummaryNodeReference,
    FlowStorageAccessSummaryRow,
    SurfaceFileRequest,
} from '../core/models/flow-storage-access-summary.model';
import { FlowStorageAccessSummaryApiService } from './flow-storage-access-summary-api.service';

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
 * The server's summary of the open flow's file access as the reader sees it (`GET graphs/{id}/storage-access-summary/`),
 * as of the last save: loaded when the editor opens a flow and after each save. It holds only what the reader may view.
 */
@Injectable({ providedIn: 'root' })
export class FlowFileAccessStore {
    private readonly api = inject(FlowStorageAccessSummaryApiService);

    private readonly summarySignal = signal<FlowStorageAccessSummary | null>(null);
    private readonly loadingSignal = signal<boolean>(false);
    private loadedFlowId: number | null = null;
    private loading: Subscription | null = null;

    private readonly rowByStorageFileId = computed(
        () =>
            new Map(
                (this.summarySignal()?.storage_file_permissions ?? []).flatMap(
                    (row): [number, FlowStorageAccessSummaryRow][] =>
                        row.storage_file === null ? [] : [[row.storage_file, row]]
                )
            )
    );

    private readonly nodeByKey = computed(
        () =>
            new Map(
                (this.summarySignal()?.nodes ?? []).map((node): [string, FlowStorageAccessSummaryNode] => [
                    nodeKey(node.node_type, node.id),
                    node,
                ])
            )
    );

    /**
     * Whether the summary of the open flow is held. Without it nothing is known of the reader's actions on saved rows
     * (`heldActions` is null for every file): not loaded yet, or its load failed.
     */
    public readonly isLoaded = computed(() => this.summarySignal() !== null);
    /** A load is under way; a summary of the same flow loaded before stays until it answers. */
    public readonly isLoading = this.loadingSignal.asReadonly();

    /** Every node with file access the summary lists; empty until it is loaded. */
    public readonly nodes = computed(() => this.summarySignal()?.nodes ?? []);

    /** Loads the summary of flow `flowId`; a summary of another flow is dropped at once, one of the same flow on answer. */
    public load(flowId: number): void {
        this.loading?.unsubscribe();
        if (this.loadedFlowId !== flowId) this.summarySignal.set(null);
        this.loadedFlowId = flowId;
        this.loadingSignal.set(true);
        this.loading = this.api.getSummary(flowId).subscribe({
            next: (summary) => {
                this.summarySignal.set(summary);
                this.loadingSignal.set(false);
            },
            // Without a summary nothing is known of the reader's actions on saved rows: `isLoaded` says so.
            error: () => {
                this.summarySignal.set(null);
                this.loadingSignal.set(false);
            },
        });
    }

    /** The editor left the flow. */
    public clear(): void {
        this.loading?.unsubscribe();
        this.loading = null;
        this.loadingSignal.set(false);
        this.loadedFlowId = null;
        this.summarySignal.set(null);
    }

    /**
     * The actions the reader holds on the saved row of `storageFileId` (a folder: on everything inside it); null when
     * the summary has no such row: a row added since the last save, or, when `isLoaded` is false, unknown.
     */
    public heldActions(storageFileId: number): FlowFileAction[] | null {
        return this.rowByStorageFileId().get(storageFileId)?.entity_actions_allowed ?? null;
    }

    /** The nodes that use the saved row of `storageFileId`, as of the last save. */
    public nodesUsing(storageFileId: number): readonly FlowStorageAccessSummaryNodeReference[] {
        return this.rowByStorageFileId().get(storageFileId)?.used_by ?? NO_NODES;
    }

    /** Whether the saved node `id` of `nodeType` uses files the reader does not hold in full. */
    public isNodeLocked(nodeType: NodeType, id: number): boolean {
        return this.summaryNode(nodeType, id)?.is_file_access_locked ?? false;
    }

    /** What the surfaces of the saved agent or task node `id` ask for, on files the reader may view. */
    public surfaceFileRequests(nodeType: NodeType, id: number): readonly SurfaceFileRequest[] {
        return this.summaryNode(nodeType, id)?.surface_file_requests ?? NO_REQUESTS;
    }

    /** Whether `reference` (from `nodesUsing` or `nodes`) is the saved node `id` of `nodeType`. */
    public isSummaryNodeOf(reference: FlowStorageAccessSummaryNodeReference, nodeType: NodeType, id: number): boolean {
        return reference.id === id && reference.node_type === SUMMARY_NODE_TYPE[nodeType];
    }

    private summaryNode(nodeType: NodeType, id: number): FlowStorageAccessSummaryNode | undefined {
        const summaryNodeType = SUMMARY_NODE_TYPE[nodeType];
        return summaryNodeType ? this.nodeByKey().get(nodeKey(summaryNodeType, id)) : undefined;
    }
}

function nodeKey(summaryNodeType: string, id: number): string {
    return `${summaryNodeType}:${id}`;
}
