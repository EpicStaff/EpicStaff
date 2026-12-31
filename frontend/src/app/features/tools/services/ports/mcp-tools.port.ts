import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { DestroyRef, inject, Injectable } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { dialogShellConfig } from '@shared/components';
import { FileAccessDroppedWarning, GetMcpToolRequest } from '@shared/models';
import { Observable } from 'rxjs';

import { InspectResult } from '../../../../core/models/review-item.model';
import { StartedTransferJob, TransferJobsService } from '../../../../core/services/transfer-jobs.service';
import { McpToolDialogComponent } from '../../components/mcp-tool-dialog/mcp-tool-dialog.component';
import { ToolKind } from '../../models/tool-card.model';
import { BulkDeleteToolsResponse, GetBulkToolUsageItem, GetToolUsage } from '../../models/tool-config.model';
import { McpToolsService } from '../mcp-tools/mcp-tools.service';
import { ToolsEventsService } from '../tools-events.service';
import { ToolsListPort } from './tools-list-port';

@Injectable()
export class McpToolsPort implements ToolsListPort<GetMcpToolRequest> {
    private readonly service = inject(McpToolsService);
    private readonly events = inject(ToolsEventsService);
    private readonly transferJobs = inject(TransferJobsService);
    private readonly destroyRef = inject(DestroyRef);

    public readonly kind: ToolKind = 'mcp';
    public readonly entityLabel = 'MCP tool';
    public readonly entityLabelPlural = 'MCP tools';

    public readonly createdEvent$: Observable<GetMcpToolRequest> = this.events.mcpToolCreated$;

    public isBuiltIn(_t: GetMcpToolRequest): boolean {
        void _t;
        return false;
    }
    public descriptionOf(t: GetMcpToolRequest): string {
        return `${t.tool_name} · ${t.transport}${t.timeout ? ` · ${t.timeout}s` : ''}`;
    }

    public getAll(): Observable<GetMcpToolRequest[]> {
        return this.service.getMcpTools();
    }
    public copy(id: number): Observable<GetMcpToolRequest & { warnings?: FileAccessDroppedWarning[] }> {
        return this.service.copyMcpTool(id);
    }
    public startExport(ids: number[]): Observable<StartedTransferJob> {
        return this.transferJobs.startExport('mcpTools', { ids });
    }
    public patchLabels(id: number, labelIds: number[]): Observable<GetMcpToolRequest> {
        return this.service.patchMcpTool(id, { labels: labelIds });
    }
    public delete(id: number): Observable<void> {
        return this.service.deleteMcpTool(id);
    }
    public bulkDelete(ids: number[]): Observable<BulkDeleteToolsResponse> {
        return this.service.bulkDeleteMcpTool(ids);
    }
    public importFile(file: File): Observable<unknown> {
        return this.service.importMcpTool(file);
    }
    public inspectFile(file: File): Observable<InspectResult> {
        return this.service.inspectMcpTool(file);
    }
    public getBulkUsage(ids: number[]): Observable<GetBulkToolUsageItem[]> {
        return this.service.getBulkUsageDetailById(ids);
    }
    public getUsageDetail(id: number): Observable<GetToolUsage> {
        return this.service.getUsageDetailById(id);
    }

    public openConfigureDialog(dialog: Dialog, tool: GetMcpToolRequest): DialogRef<GetMcpToolRequest> {
        return dialog.open<GetMcpToolRequest>(
            McpToolDialogComponent,
            dialogShellConfig({ data: { selectedTool: tool } })
        );
    }

    public openCreateDialog(dialog: Dialog): void {
        const ref = dialog.open<GetMcpToolRequest>(
            McpToolDialogComponent,
            dialogShellConfig({ data: {}, autoFocus: false })
        );
        ref.closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((result) => {
            if (result) this.events.emitMcpToolCreated(result);
        });
    }
}
