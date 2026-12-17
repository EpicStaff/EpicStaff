import { Dialog } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { DestroyRef, inject, Injectable } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { AuthorshipDetailsDialogService, AuthorshipDetailsSource, ConfirmationDialogService } from '@shared/components';
import { GetMcpToolRequest, GetPythonCodeToolRequest } from '@shared/models';
import { extractServerMessage, movedToRecycleBinMessage } from '@shared/utils';
import { forkJoin, Observable, of } from 'rxjs';
import { catchError, finalize, map, switchMap, tap } from 'rxjs/operators';

import { TransferExportService } from '../../../core/services/transfer-export.service';
import { StartedTransferJob, TransferJobsService } from '../../../core/services/transfer-jobs.service';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ToastService } from '../../../services/notifications';
import { RecycleBinSettingsService } from '../../../services/recycle-bin';
import { ImportWithReviewService } from '../../flows/components/import-review-dialog/import-with-review.service';
import { ToolUsageDialogComponent } from '../../tools/components/tool-usage-dialog/tool-usage-dialog.component';
import { GetBulkToolUsageItem } from '../../tools/models/tool-config.model';
import { ToolCardMenuAction, ToolKind } from '../../tools/pages/tools-list-page/components/tool-card/tool-card.model';
import { CustomToolsPort } from '../../tools/pages/tools-list-page/components/tools-list/custom-tools.port';
import { McpToolsPort } from '../../tools/pages/tools-list-page/components/tools-list/mcp-tools.port';
import { ToolsListPort } from '../../tools/pages/tools-list-page/components/tools-list/tools-list-port';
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

    /** The server has not answered the last export start yet: a second click would only repeat the job. */
    private exportStarting = false;

    /** The tool's ⋮ menu, on its row and on its open page: the items this user may pick. */
    menuItems(kind: ToolKind, id: number): ExplorerMenuItem[] {
        const tool = this.tools.findTool(kind, id);
        const dto = tool?.pythonTool ?? tool?.mcpTool;
        if (!tool || !dto) return [];
        return toolMenuItems(tool.builtIn, this.copyBlockedReason(kind, dto)).filter((item) =>
            this.permissions.can(item.resource, item.action)
        );
    }

    /** Why this user cannot copy the tool (a custom tool reading secrets they may not use); null when they can. */
    private copyBlockedReason(kind: ToolKind, tool: ExplorerToolDto): string | null {
        return kind === 'custom' ? (this.customPort.copyBlockedReason(tool as GetPythonCodeToolRequest) ?? null) : null;
    }

    run(kind: ToolKind, tool: ExplorerToolDto, action: ToolCardMenuAction, trigger?: HTMLElement): void {
        switch (action) {
            case 'duplicate':
                this.copy(kind, tool);
                return;
            case 'export':
                this.transferExport.export(this.port(kind).startExport([tool.id])).subscribe();
                return;
            case 'view_details':
                this.authorshipDetailsDialog.open('Tool Details', tool as AuthorshipDetailsSource, trigger);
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
                    const remove$ = (kind: ToolKind): Observable<number> => {
                        const ids = byKind(kind);
                        if (!ids.length) return of(0);
                        return this.port(kind)
                            .bulkDelete(ids)
                            .pipe(
                                map((response) => response.deleted),
                                catchError((err: unknown) => {
                                    this.toast.error(extractServerMessage(err) ?? 'Failed to delete some tools.');
                                    return of(0);
                                })
                            );
                    };
                    forkJoin([remove$('custom'), remove$('mcp')]).subscribe(([custom, mcp]) => {
                        if (custom + mcp > 0)
                            this.toast.success(movedToRecycleBinMessage(custom + mcp, 'tool', 'tools'));
                        this.tools.afterToolsDeleted(deletable);
                    });
                },
                error: (err: HttpErrorResponse) =>
                    this.toast.error(extractServerMessage(err) ?? 'Failed to load usage data.'),
            });
    }

    /**
     * The Tools page's "Delete all unused": of the tools shown, those with no agent, shared or inline usage (built-in
     * tools left out) go to the recycle bin after its confirm. Afterwards the explorer reloads.
     */
    deleteUnused(tools: ExplorerTool[]): void {
        const byKind = (kind: ToolKind) => tools.filter((tool) => tool.kind === kind).map((tool) => tool.id);
        const usage$ = (kind: ToolKind): Observable<GetBulkToolUsageItem[]> => {
            const ids = byKind(kind);
            return ids.length ? this.port(kind).getBulkUsage(ids) : of([]);
        };
        const unused = (items: GetBulkToolUsageItem[]) =>
            items
                .filter(
                    (item) =>
                        item.agent_surface_count === 0 &&
                        item.shared_surface_count === 0 &&
                        item.inline_surface_count === 0 &&
                        !item.is_built_in
                )
                .map((item) => item.id);
        forkJoin([usage$('custom'), usage$('mcp')])
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: ([customUsage, mcpUsage]) => {
                    const customIds = unused(customUsage);
                    const mcpIds = unused(mcpUsage);
                    const count = customIds.length + mcpIds.length;
                    if (count === 0) {
                        this.toast.success('No unused tools to delete.');
                        return;
                    }
                    this.confirmationDialog
                        .confirm(
                            buildUnusedDeleteDialog(count, 'tool', 'tools', this.recycleBinSettings.retentionDays())
                        )
                        .subscribe((result) => {
                            if (result !== true) return;
                            const remove$ = (kind: ToolKind, ids: number[]): Observable<number> =>
                                ids.length
                                    ? this.port(kind)
                                          .bulkDelete(ids)
                                          .pipe(
                                              map((response) => response.deleted),
                                              catchError((err: unknown) => {
                                                  this.toast.error(
                                                      extractServerMessage(err) ?? 'Failed to delete unused tools.'
                                                  );
                                                  return of(0);
                                              })
                                          )
                                    : of(0);
                            forkJoin([remove$('custom', customIds), remove$('mcp', mcpIds)]).subscribe(
                                ([custom, mcp]) => {
                                    if (custom + mcp > 0) {
                                        this.toast.success(movedToRecycleBinMessage(custom + mcp, 'tool', 'tools'));
                                    }
                                    this.tools.afterToolsDeleted([
                                        ...customIds.map((id) => ({ kind: 'custom' as const, id })),
                                        ...mcpIds.map((id) => ({ kind: 'mcp' as const, id })),
                                    ]);
                                }
                            );
                        });
                },
                error: (err: HttpErrorResponse) =>
                    this.toast.error(extractServerMessage(err) ?? 'Failed to load usage data.'),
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

    private port(kind: ToolKind): ToolPort {
        return kind === 'mcp' ? this.mcpPort : this.customPort;
    }

    private copy(kind: ToolKind, tool: ExplorerToolDto): void {
        if (this.copyBlockedReason(kind, tool)) return;
        this.port(kind)
            .copy(tool.id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (created) => {
                    this.toast.success(`Tool copied as "${created.name}"`);
                    this.tools.showNewTool(kind, created);
                },
                error: (err: HttpErrorResponse) =>
                    this.toast.error(extractServerMessage(err) ?? `Failed to duplicate "${tool.name}".`),
            });
    }

    /** The Tools page's single delete: its usage-aware confirm, then the move to the recycle bin. */
    private moveToRecycleBin(kind: ToolKind, tool: ExplorerToolDto): void {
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
