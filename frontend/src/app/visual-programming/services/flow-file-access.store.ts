import { computed, inject, Injectable, signal } from '@angular/core';
import { NodeType } from '@shared/models';
import { Observable, Subscription, throwError } from 'rxjs';

import { FlowFileAccess, isSummaryNodeOf } from '../core/helpers/flow-file-access.util';
import { FlowFileAction, FlowFilePermission } from '../core/models/flow-files.model';
import {
    FlowStorageAccessPreview,
    FlowStorageAccessSummary,
    FlowStorageAccessSummaryNodeReference,
    SurfaceFileRequest,
} from '../core/models/flow-storage-access-summary.model';
import { FlowStorageAccessSummaryApiService } from './flow-storage-access-summary-api.service';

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

    /** The reader's file access in the open flow, as the summary held now gives it. */
    public readonly access = computed(() => new FlowFileAccess(this.summarySignal()));

    /**
     * Whether the summary of the open flow is held. Without it nothing is known of the reader's actions on saved rows
     * (`heldActions` is null for every file): not loaded yet, or its load failed.
     */
    public readonly isLoaded = computed(() => this.access().isLoaded());
    /** A load is under way; a summary of the same flow loaded before stays until it answers. */
    public readonly isLoading = this.loadingSignal.asReadonly();

    /** Every node with file access the summary lists; empty until it is loaded. */
    public readonly nodes = computed(() => this.access().nodes());

    /** The storage limits the summary tells of; empty until it is loaded. */
    public readonly accessNotes = computed(() => this.access().accessNotes());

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

    /**
     * Loads the summary of the open flow again when it is not held and no load is under way: its last load failed.
     * Called when a view that judges by it opens (the Flow files dialog, a node's Files picker).
     */
    public reloadIfMissing(): void {
        if (this.loadedFlowId !== null && !this.isLoaded() && !this.isLoading()) this.load(this.loadedFlowId);
    }

    /** What saving `rows` as the open flow's Flow files would change for its nodes; an error when no flow is open. */
    public previewAccess(rows: readonly FlowFilePermission[]): Observable<FlowStorageAccessPreview> {
        if (this.loadedFlowId === null) return throwError(() => new Error('No flow is open.'));
        return this.api.previewAccess(this.loadedFlowId, rows);
    }

    /** The editor left the flow. */
    public clear(): void {
        this.loading?.unsubscribe();
        this.loading = null;
        this.loadingSignal.set(false);
        this.loadedFlowId = null;
        this.summarySignal.set(null);
    }

    /** See `FlowFileAccess.heldActions`. */
    public heldActions(storageFileId: number): FlowFileAction[] | null {
        return this.access().heldActions(storageFileId);
    }

    /** See `FlowFileAccess.summarizesRows`. */
    public summarizesRows(rows: readonly FlowFilePermission[]): boolean {
        return this.access().summarizesRows(rows);
    }

    /** The nodes that use the saved row of `storageFileId`, as of the last save. */
    public nodesUsing(storageFileId: number): readonly FlowStorageAccessSummaryNodeReference[] {
        return this.access().nodesUsing(storageFileId);
    }

    /** Whether the saved node `id` of `nodeType` uses files the reader does not hold in full. */
    public isNodeLocked(nodeType: NodeType, id: number): boolean {
        return this.access().isNodeLocked(nodeType, id);
    }

    /** What the surfaces of the saved agent or task node `id` ask for, on files the reader may view. */
    public surfaceFileRequests(nodeType: NodeType, id: number): readonly SurfaceFileRequest[] {
        return this.access().surfaceFileRequests(nodeType, id);
    }

    /** Whether `reference` (from `nodesUsing` or `nodes`) is the saved node `id` of `nodeType`. */
    public isSummaryNodeOf(reference: FlowStorageAccessSummaryNodeReference, nodeType: NodeType, id: number): boolean {
        return isSummaryNodeOf(reference, nodeType, id);
    }
}
