import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { AuthorshipDetailsSource } from '@shared/components';
import { ActionCode, FileAccessDroppedWarning } from '@shared/models';
import { Observable } from 'rxjs';

import { InspectResult } from '../../../../core/models/review-item.model';
import { StartedTransferJob } from '../../../../core/services/transfer-jobs.service';
import { ToolKind } from '../../models/tool-card.model';
import { BulkDeleteToolsResponse, GetBulkToolUsageItem, GetToolUsage } from '../../models/tool-config.model';

/**
 * Adapter object that abstracts a single tool "kind" (custom python code tools
 * or MCP tools). The Agents page Tools section calls only into these methods
 * so it stays kind-agnostic.
 */
export interface ToolsListPort<
    T extends AuthorshipDetailsSource & {
        id: number;
        name: string;
        labels: number[];
        updated_at?: string;
        entity_actions_allowed?: ActionCode[];
    },
> {
    // discriminators / labels
    readonly kind: ToolKind;
    readonly entityLabel: string;
    readonly entityLabelPlural: string;

    // per-tool projections
    isBuiltIn(t: T): boolean;
    /** Why this user cannot copy the tool, for a kind whose copy can be refused; undefined when it can. */
    copyBlockedReason?(t: T): string | undefined;
    descriptionOf(t: T): string;

    // service delegates
    getAll(): Observable<T[]>;
    /** The copy, with the file access it did not keep (`warnings`). */
    copy(id: number): Observable<T & { warnings?: FileAccessDroppedWarning[] }>;
    /** Starts a background export of the tools; TransferExportService follows it to the download. */
    startExport(ids: number[]): Observable<StartedTransferJob>;
    patchLabels(id: number, labelIds: number[]): Observable<T>;
    delete(id: number): Observable<void>;
    bulkDelete(ids: number[]): Observable<BulkDeleteToolsResponse>;
    importFile(file: File): Observable<unknown>;
    inspectFile(file: File): Observable<InspectResult>;
    getBulkUsage(ids: number[]): Observable<GetBulkToolUsageItem[]>;
    getUsageDetail(id: number): Observable<GetToolUsage>;

    // configure/edit dialog
    openConfigureDialog(dialog: Dialog, tool: T): DialogRef<T>;

    /**
     * Opens the kind-specific "create tool" dialog. On confirm, the port
     * publishes the new tool via {@link ToolsEventsService} so the Agents page
     * Tools section picks it up through {@link createdEvent$}.
     */
    openCreateDialog(dialog: Dialog): void;

    // creation event stream (from ToolsEventsService)
    readonly createdEvent$: Observable<T>;
}
