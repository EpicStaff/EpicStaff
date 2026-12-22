import { Dialog } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { DestroyRef, inject, Injectable } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { AuthorshipDetailsDialogService, AuthorshipDetailsSource, ConfirmationDialogService } from '@shared/components';
import { ActionCode, GetMcpToolRequest, GetPythonCodeToolRequest, ResourceCode } from '@shared/models';
import {
    canOnEntity,
    extractServerMessage,
    movedToRecycleBinMessage,
    SECRET_CODE_COPY_NEEDS_USE_MESSAGE,
    showCopyWarnings,
} from '@shared/utils';
import { forkJoin, Observable, of } from 'rxjs';
import { catchError, finalize, map, switchMap, tap } from 'rxjs/operators';

import { TransferExportService } from '../../../core/services/transfer-export.service';
import { StartedTransferJob, TransferJobsService } from '../../../core/services/transfer-jobs.service';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ToastService } from '../../../services/notifications';
import { RecycleBinSettingsService } from '../../../services/recycle-bin';
import { ImportWithReviewService } from '../../flows/components/import-review-dialog/import-with-review.service';
import { ToolUsageDialogComponent } from '../../tools/components/tool-usage-dialog/tool-usage-dialog.component';
import { ToolCardMenuAction, ToolKind } from '../../tools/models/tool-card.model';
import { GetBulkToolUsageItem } from '../../tools/models/tool-config.model';
import { CustomToolsService } from '../../tools/services/custom-tools/custom-tools.service';
import { McpToolsService } from '../../tools/services/mcp-tools/mcp-tools.service';
import { CustomToolsPort } from '../../tools/services/ports/custom-tools.port';
import { McpToolsPort } from '../../tools/services/ports/mcp-tools.port';
import { ToolsListPort } from '../../tools/services/ports/tools-list-port';
import { ToolsImportApiService } from '../../tools/services/tools-import-api.service';
import { ToolsLabelsStorageService } from '../../tools/services/tools-labels-storage.service';
import {
    buildBulkSelectedDeleteDialog,
    buildSingleDeleteWithUsageDialog,
    buildUnusedDeleteDialog,
} from '../../tools/utils/bulk-tool-op.util';
import { ExplorerMenuItem } from '../pages/agent-definitions-page/components/explorer/explorer-context-menu/explorer-menu.model';
import { toolMenuItems } from '../pages/agent-definitions-page/components/explorer/explorer-menu.util';
import { ExplorerTool, ExplorerToolsStore } from './explorer-tools-store.service';

export type ExplorerToolDto = GetPythonCodeToolRequest | GetMcpToolRequest;

interface DeletedTool {
    kind: ToolKind;
    id: number;
}

/** The Tools page port methods the actions run through. */
type ToolPort = Pick<
    ToolsListPort<ExplorerToolDto>,
    | 'entityLabel'
    | 'entityLabelPlural'
    | 'copy'
    | 'startExport'
    | 'delete'
    | 'bulkDelete'
    | 'getBulkUsage'
    | 'getUsageDetail'
>;

/**
 * The Tools page's tool actions (copy, export, usage, details, delete), run through its ports for the Agents
 * page: the tool pane's ⋮, a tool row's ⋮ in the explorer, and the Tools section's "Delete selected". Afterwards the
 * explorer tree is reloaded. Page-scoped: needs `CustomToolsPort` and `McpToolsPort` provided beside it.
 */
@Injectable()
export class ExplorerToolActionsService {
    private readonly customPort = inject(CustomToolsPort);
    private readonly mcpPort = inject(McpToolsPort);
    private readonly tools = inject(ExplorerToolsStore);
    private readonly permissions = inject(PermissionsService);
    private readonly dialog = inject(Dialog);
    private readonly toast = inject(ToastService);
    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly recycleBinSettings = inject(RecycleBinSettingsService);
    private readonly authorshipDetailsDialog = inject(AuthorshipDetailsDialogService);
    private readonly transferExport = inject(TransferExportService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly importWithReview = inject(ImportWithReviewService);
    private readonly labelsStorage = inject(ToolsLabelsStorageService);
    private readonly transferJobs = inject(TransferJobsService);
    private readonly importApi = inject(ToolsImportApiService);
    private readonly customTools = inject(CustomToolsService);
    private readonly mcpTools = inject(McpToolsService);

    /** The server has not answered the last export start yet: a second click would only repeat the job. */
    private exportStarting = false;

    /**
     * The tool's ⋮ menu, on its row and on its open page: the items this user may pick. An action on the tool is judged
     * on its own actions; a copy creates a tool, a type-level question.
     */
    menuItems(kind: ToolKind, id: number): ExplorerMenuItem[] {
        const tool = this.tools.findTool(kind, id);
        if (!tool) return [];
        return toolMenuItems(tool.builtIn, this.copyBlockedReason(tool)).filter((item) =>
            item.action === ActionCode.Create
                ? this.permissions.can(item.resource, item.action)
                : canOnEntity(tool, item.action, this.permissions, item.resource)
        );
    }

    /** Why this user cannot copy the tool (a custom tool reading secrets they may not use); null when they can. */
    private copyBlockedReason(tool: ExplorerTool): string | null {
        const locked = tool.usesSecrets && !this.permissions.can(ResourceCode.Secrets, ActionCode.Use);
        return tool.kind === 'custom' && locked ? SECRET_CODE_COPY_NEEDS_USE_MESSAGE : null;
    }

    run(kind: ToolKind, tool: ExplorerTool, action: ToolCardMenuAction, trigger?: HTMLElement): void {
        switch (action) {
            case 'duplicate':
                this.copy(kind, tool);
                return;
            case 'export':
                this.transferExport.export(this.port(kind).startExport([tool.id])).subscribe();
                return;
            case 'view_details':
                this.openDetails(kind, tool, trigger);
                return;
            case 'show_used_places':
                this.port(kind)
                    .getUsageDetail(tool.id)
                    .pipe(takeUntilDestroyed(this.destroyRef))
                    .subscribe({
                        next: (usage) =>
                            this.dialog.open<void>(ToolUsageDialogComponent, {
                                data: { toolName: tool.name, usage },
                                width: 'calc(100vw - 2rem)',
                                height: 'calc(100vh - 2rem)',
                                hasBackdrop: true,
                            }),
                        error: (err: HttpErrorResponse) =>
                            this.toast.error(extractServerMessage(err) ?? `Failed to load usage for "${tool.name}".`),
                    });
                return;
            case 'delete':
                this.moveToRecycleBin(kind, tool);
                return;
        }
    }

    /**
     * Moves the tools to the recycle bin after the Tools page's usage-aware bulk confirm ("Delete 3 tools?").
     * Built-in tools are left out. Afterwards the selection clears, the pane closes if it showed a deleted tool, and
     * the tree reloads.
     */
    deleteMany(tools: ExplorerTool[]): void {
        const deletable = tools.filter((tool) => !tool.builtIn);
        if (deletable.length === 0) {
            this.toast.info('Built-in tools cannot be deleted.');
            return;
        }
        const byKind = (kind: ToolKind) => deletable.filter((tool) => tool.kind === kind).map((tool) => tool.id);
        const usage$ = (kind: ToolKind): Observable<GetBulkToolUsageItem[]> => {
            const ids = byKind(kind);
            return ids.length ? this.port(kind).getBulkUsage(ids) : of([]);
        };
        forkJoin([usage$('custom'), usage$('mcp')])
            .pipe(
                switchMap(([customUsage, mcpUsage]) => {
                    const usageOf = (tool: ExplorerTool) =>
                        (tool.kind === 'mcp' ? mcpUsage : customUsage).find((item) => item.id === tool.id);
                    const rows = deletable.map((tool) => ({
                        id: tool.id,
                        name: tool.name,
                        agentSurfaceCount: usageOf(tool)?.agent_surface_count ?? 0,
                        sharedSurfaceCount: usageOf(tool)?.shared_surface_count ?? 0,
                        inlineSurfaceCount: usageOf(tool)?.inline_surface_count ?? 0,
                    }));
                    const dialog = buildBulkSelectedDeleteDialog(rows, this.recycleBinSettings.retentionDays());
                    const count = deletable.length;
                    return this.confirmationDialog.confirm({
                        ...dialog,
                        title: count === 1 ? 'Delete tool?' : `Delete ${count} tools?`,
                    });
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (result) => {
                    if (result !== true) return;
                    this.bulkDelete(byKind('custom'), byKind('mcp'), 'Failed to delete some tools.');
                },
                error: (err: HttpErrorResponse) =>
                    this.toast.error(extractServerMessage(err) ?? 'Failed to load usage data.'),
            });
    }

    /**
     * The Tools page's "Delete all unused": of the tools the filters and search match, those with no agent, shared or
     * inline usage (built-in tools left out) go to the recycle bin after its confirm. Afterwards the explorer reloads.
     */
    deleteUnused(): void {
        const query = this.tools.listQuery();
        // A ticked usage bucket matches only used tools: none of them is unused.
        const unused$ = query.usage.some((usage) => usage !== 'unused')
            ? of([])
            : this.tools.fetchAllMatching({ ...query, usage: ['unused'] });
        unused$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
            next: (tools) => {
                const deletable = tools.filter((tool) => !tool.builtIn);
                const idsOf = (kind: ToolKind) => deletable.filter((tool) => tool.kind === kind).map((tool) => tool.id);
                if (deletable.length === 0) {
                    this.toast.success('No unused tools to delete.');
                    return;
                }
                this.confirmationDialog
                    .confirm(
                        buildUnusedDeleteDialog(
                            deletable.length,
                            'tool',
                            'tools',
                            this.recycleBinSettings.retentionDays()
                        )
                    )
                    .subscribe((result) => {
                        if (result !== true) return;
                        this.bulkDelete(idsOf('custom'), idsOf('mcp'), 'Failed to delete unused tools.');
                    });
            },
            error: (err: HttpErrorResponse) =>
                this.toast.error(extractServerMessage(err) ?? 'Failed to load the unused tools.'),
        });
    }

    /**
     * Exports the ticked tools as one job: tools of one kind through that kind's own export, whose files older
     * versions can import too. Leaves export mode once the server has accepted the job; a refused start keeps the
     * ticks to try again, and one for a tool that is gone (404) reloads the list.
     */
    exportTicked(): void {
        const tools = this.tools.toolsToExport();
        if (this.exportStarting || tools.length === 0) return;
        const idsOf = (kind: ToolKind) => tools.filter((tool) => tool.kind === kind).map((tool) => tool.id);
        const customIds = idsOf('custom');
        const mcpIds = idsOf('mcp');
        let start$: Observable<StartedTransferJob>;
        if (mcpIds.length === 0) start$ = this.customPort.startExport(customIds);
        else if (customIds.length === 0) start$ = this.mcpPort.startExport(mcpIds);
        else start$ = this.transferJobs.startExport('tools', { python_code_tools: customIds, mcp_tools: mcpIds });

        this.exportStarting = true;
        this.transferExport
            .export(
                start$.pipe(
                    tap({
                        next: () => this.tools.cancelExport(),
                        error: (error: unknown) => {
                            if (error instanceof HttpErrorResponse && error.status === 404) this.tools.reload();
                        },
                    }),
                    finalize(() => (this.exportStarting = false))
                )
            )
            .subscribe();
    }

    /** Imports a file of Python tools, MCP tools or both (file pick, review, import); afterwards the explorer reloads. */
    importTools(): void {
        this.importWithReview
            .pickAndImport({
                entityLabel: 'tool',
                entityLabelPlural: 'tools',
                inspect: (file) => this.importApi.inspectImport(file),
                importFile: (file) => this.importApi.importTools(file),
                accept: '.json,.zip',
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => {
                this.toast.success('Tools imported successfully.');
                this.labelsStorage.loadLabels(true).subscribe();
                this.tools.afterToolChanged();
            });
    }

    /** One request per kind; the tools of a kind whose request fails stay selected and open. */
    private bulkDelete(customIds: number[], mcpIds: number[], failureMessage: string): void {
        const remove = (kind: ToolKind, ids: number[]): Observable<{ count: number; tools: DeletedTool[] }> =>
            ids.length
                ? this.port(kind)
                      .bulkDelete(ids)
                      .pipe(
                          map(({ deleted }) => ({ count: deleted, tools: ids.map((id) => ({ kind, id })) })),
                          catchError((err: unknown) => {
                              this.toast.error(extractServerMessage(err) ?? failureMessage);
                              return of({ count: 0, tools: [] });
                          })
                      )
                : of({ count: 0, tools: [] });
        forkJoin([remove('custom', customIds), remove('mcp', mcpIds)]).subscribe(([custom, mcp]) => {
            const count = custom.count + mcp.count;
            if (count > 0) this.toast.success(movedToRecycleBinMessage(count, 'tool', 'tools'));
            this.tools.afterToolsDeleted([...custom.tools, ...mcp.tools]);
        });
    }

    private port(kind: ToolKind): ToolPort {
        return kind === 'mcp' ? this.mcpPort : this.customPort;
    }

    /** "View details": the tool's owner and last editor, which only its full record carries. */
    private openDetails(kind: ToolKind, tool: ExplorerTool, trigger?: HTMLElement): void {
        const dto = tool.pythonTool ?? tool.mcpTool;
        const detail$: Observable<ExplorerToolDto> = dto
            ? of(dto)
            : kind === 'mcp'
              ? this.mcpTools.getMcpToolById(tool.id)
              : this.customTools.getPythonCodeToolById(tool.id);
        detail$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
            next: (detail) =>
                this.authorshipDetailsDialog.open('Tool Details', detail as AuthorshipDetailsSource, trigger),
            error: (err: HttpErrorResponse) =>
                this.toast.error(extractServerMessage(err) ?? `Failed to load the details of "${tool.name}".`),
        });
    }

    private copy(kind: ToolKind, tool: ExplorerTool): void {
        if (this.copyBlockedReason(tool)) return;
        this.port(kind)
            .copy(tool.id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (created) => {
                    this.toast.success(`Tool copied as "${created.name}"`);
                    showCopyWarnings(this.toast, created.warnings);
                    this.tools.showNewTool(kind, created);
                },
                error: (err: HttpErrorResponse) =>
                    this.toast.error(extractServerMessage(err) ?? `Failed to duplicate "${tool.name}".`),
            });
    }

    /** The Tools page's single delete: its usage-aware confirm, then the move to the recycle bin. */
    private moveToRecycleBin(kind: ToolKind, tool: ExplorerTool): void {
        const port = this.port(kind);
        port.getBulkUsage([tool.id])
            .pipe(
                switchMap((items) => {
                    const usage = items.find((item) => item.id === tool.id);
                    const agentSurfaceCount = usage?.agent_surface_count ?? 0;
                    const sharedSurfaceCount = usage?.shared_surface_count ?? 0;
                    const inlineSurfaceCount = usage?.inline_surface_count ?? 0;
                    const retentionDays = this.recycleBinSettings.retentionDays();
                    return agentSurfaceCount + sharedSurfaceCount + inlineSurfaceCount > 0
                        ? this.confirmationDialog.confirm(
                              buildSingleDeleteWithUsageDialog(
                                  tool.name,
                                  agentSurfaceCount,
                                  sharedSurfaceCount,
                                  inlineSurfaceCount,
                                  retentionDays
                              )
                          )
                        : this.confirmationDialog.confirmMoveToRecycleBin(tool.name, retentionDays);
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (result) => {
                    if (result !== true) return;
                    port.delete(tool.id).subscribe({
                        next: () => {
                            this.toast.success(movedToRecycleBinMessage(1, port.entityLabel, port.entityLabelPlural));
                            this.tools.afterToolsDeleted([{ kind, id: tool.id }]);
                        },
                        error: (err: HttpErrorResponse) =>
                            this.toast.error(
                                extractServerMessage(err) ??
                                    `Failed to delete ${port.entityLabel} "${tool.name}". Please try again.`
                            ),
                    });
                },
                error: (err: HttpErrorResponse) =>
                    this.toast.error(extractServerMessage(err) ?? 'Failed to load usage data.'),
            });
    }
}
