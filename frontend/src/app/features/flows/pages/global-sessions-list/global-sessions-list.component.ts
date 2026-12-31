import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    HostListener,
    inject,
    signal,
    ViewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { Router, RouterModule } from '@angular/router';
import {
    ActionDropdownButtonComponent,
    ActionDropdownItem,
    AppSvgIconComponent,
    PaginationControlsComponent,
    SelectComponent,
    SelectItem,
    StatusBadgeComponent,
    StopButtonComponent,
} from '@shared/components';
import { SESSION_LIST_DEFAULT_PAGE_SIZE } from '@shared/constants';
import { HasEntityActionDirective, HasPermissionDirective } from '@shared/directives';
import { ActionCode, DateRangeFilter, GraphSessionStatus, isTerminalSessionStatus, ResourceCode } from '@shared/models';
import { catchError, EMPTY, filter, finalize, interval, Subject, switchMap, takeUntil } from 'rxjs';
import { GraphMessagesComponent } from 'src/app/pages/running-graph/components/graph-messages/graph-messages.component';

import { ExportFormat } from '../../../../core/models/transfer-job.model';
import { TransferExportService } from '../../../../core/services/transfer-export.service';
import { TransferJobsService } from '../../../../core/services/transfer-jobs.service';
import { ListPreferencesService } from '../../../../services/list-preferences.service';
import { ToastService } from '../../../../services/notifications';
import { FlowSessionsTableComponent } from '../../components/flow-sessions-dialog/flow-sessions-table.component';
import { SessionRef } from '../../components/flow-sessions-dialog/trigger-display.constants';
import { GetGraphLightRequest } from '../../models/graph.model';
import { FlowsApiService } from '../../services/flows-api.service';
import {
    DurationFilter,
    GraphSessionLight,
    GraphSessionService,
    SessionRunType,
    TriggerType,
} from '../../services/flows-sessions.service';
import { SessionDeletionService } from '../../services/session-deletion.service';
import { sessionExportRequest } from '../../utils/session-export-request.util';

const PAGE_SIZE_CHOICES: readonly number[] = [10, 20, 50];

// The preferred size is offered too, so the picker shows it even when it is not one of the usual choices.
function pageSizeItems(preferredSize: number): SelectItem[] {
    const sizes = [...new Set([...PAGE_SIZE_CHOICES, preferredSize])].sort((left, right) => left - right);
    return sizes.map((size) => ({ name: String(size), value: size }));
}

@Component({
    selector: 'app-global-sessions-list',
    imports: [
        FlowSessionsTableComponent,
        PaginationControlsComponent,
        AppSvgIconComponent,
        RouterModule,
        GraphMessagesComponent,
        ActionDropdownButtonComponent,
        SelectComponent,
        HasPermissionDirective,
        HasEntityActionDirective,
        StopButtonComponent,
        StatusBadgeComponent,
        MatTooltip,
    ],
    templateUrl: './global-sessions-list.component.html',
    styleUrls: ['./global-sessions-list.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GlobalSessionsListComponent {
    @ViewChild('contentRef') contentRef!: ElementRef<HTMLElement>;

    public sessions = signal<GraphSessionLight[]>([]);
    public isLoaded = signal<boolean>(false);
    public currentPage = signal(1);
    // What the page opens with and falls back to after a failed load. The picker below changes the size for this
    // visit only.
    private readonly preferredPageSize = inject(ListPreferencesService).pageSize() ?? SESSION_LIST_DEFAULT_PAGE_SIZE;
    public pageSize = signal(this.preferredPageSize);
    public readonly pageSizeItems: SelectItem[] = pageSizeItems(this.preferredPageSize);
    public statusFilter = signal<string[]>(['all']);
    public sortOrder = signal<'asc' | 'desc'>('desc');
    public flowFilter = signal<string[]>([]);
    public triggerFilter = signal<TriggerType[]>([]);
    public runTypeFilter = signal<SessionRunType[]>([]);
    public isErrorCauseFilter = signal<boolean>(false);
    public durationFilter = signal<DurationFilter | null>(null);
    public dateFilter = signal<DateRangeFilter | null>(null);
    public selectedIds = signal<Set<number>>(new Set());
    public availableFlows = signal<GetGraphLightRequest[]>([]);
    public totalCount = signal(0);
    public isPanelOpen = signal(false);
    public rightPanelWidth = signal(35);
    private isResizing = false;
    private resizeStartX = 0;
    private resizeStartWidth = 0;
    public previewSession = signal<GraphSessionLight | null>(null);
    /** The previewed session's flow, for its own actions; an empty item (the role's answer) until the flows load. */
    protected readonly previewSessionFlow = computed(
        () => this.availableFlows().find((flow) => flow.id === this.previewSession()?.graph_id) ?? {}
    );
    public isExporting = signal(false);
    public isDeleting = signal(false);
    private reloadTrigger = signal(0);
    private cancelLoad$ = new Subject<void>();
    private cancelPolling$ = new Subject<void>();
    private static readonly POLL_INTERVAL_MS = 5000;
    private destroyRef = inject(DestroyRef);
    private readonly sessionDeletionService = inject(SessionDeletionService);
    private readonly transferJobs = inject(TransferJobsService);
    private readonly transferExport = inject(TransferExportService);

    readonly exportItems: ActionDropdownItem[] = [
        { label: 'Export as JSON', value: 'json' },
        { label: 'Export as CSV', value: 'csv' },
    ];

    constructor(
        private graphSessionService: GraphSessionService,
        private flowsApiService: FlowsApiService,
        private router: Router,
        private toastService: ToastService
    ) {
        effect(() => {
            const page = this.currentPage();
            const size = this.pageSize();
            const status = this.statusFilter();
            const sort = this.sortOrder();
            const flowName = this.flowFilter();
            const triggerName = this.triggerFilter();
            const isErrorCause = this.isErrorCauseFilter();
            const durationFilter = this.durationFilter();
            const dateFilter = this.dateFilter();
            const runType = this.runTypeFilter();
            this.reloadTrigger();
            this.loadGlobalSessions(
                size,
                (page - 1) * size,
                status,
                sort,
                flowName,
                triggerName,
                isErrorCause,
                durationFilter,
                dateFilter,
                runType
            );
        });

        this.flowsApiService
            .getGraphsLight()
            .pipe(takeUntilDestroyed())
            .subscribe({
                next: (flows) => {
                    this.availableFlows.set(flows);
                },
            });
    }

    public togglePanel(): void {
        const closing = this.isPanelOpen();
        this.isPanelOpen.update((v) => !v);
        if (closing) {
            this.previewSession.set(null);
        }
    }

    public startResize(event: MouseEvent): void {
        event.preventDefault();
        event.stopPropagation();
        this.isResizing = true;
        this.resizeStartX = event.clientX;
        this.resizeStartWidth = this.rightPanelWidth();
    }

    @HostListener('document:mousemove', ['$event'])
    public onMouseMove(event: MouseEvent): void {
        if (!this.isResizing) return;
        const containerWidth = this.contentRef.nativeElement.getBoundingClientRect().width;
        const dx = this.resizeStartX - event.clientX;
        const dxPercent = (dx / containerWidth) * 100;
        const newWidth = Math.min(60, Math.max(15, this.resizeStartWidth + dxPercent));
        this.rightPanelWidth.set(newWidth);
    }

    @HostListener('document:mouseup')
    public onMouseUp(): void {
        this.isResizing = false;
    }

    public onPageChange(page: number): void {
        this.currentPage.set(page);
    }

    public onPageSizeChange(size: number): void {
        this.pageSize.set(size);
        this.currentPage.set(1);
    }

    public onViewSession(sessionId: number): void {
        const session = this.sessions().find((s) => s.id === sessionId);
        if (session) {
            this.router.navigate(['/graph', session.graph_id, 'session', sessionId]);
        }
    }

    public onViewStartingSession(session: SessionRef): void {
        this.router.navigate(['/graph', session.graphId, 'session', session.sessionId]);
    }

    public onIsErrorCauseChange(): void {
        this.isErrorCauseFilter.update((v) => !v);
        this.currentPage.set(1);
    }

    public onFlowFilterChange(names: string[]): void {
        this.flowFilter.set(names);
        this.currentPage.set(1);
    }

    public onTriggerFilterChange(types: TriggerType[]): void {
        this.triggerFilter.set(types);
        this.currentPage.set(1);
    }

    public onRunTypeFilterChange(runTypes: SessionRunType[]): void {
        this.runTypeFilter.set(runTypes);
        this.currentPage.set(1);
    }

    public onBulkDelete(): void {
        this.deleteSessions(Array.from(this.selectedIds()));
    }

    public onStatusFilterChange(values: string[]): void {
        this.statusFilter.set(values);
        this.currentPage.set(1);
    }

    public onSortChange(order: 'asc' | 'desc'): void {
        this.sortOrder.set(order);
        this.currentPage.set(1);
    }

    public onPreviewSession(sessionId: number | null): void {
        if (sessionId === null) {
            this.previewSession.set(null);
            this.isPanelOpen.set(false);
            return;
        }
        const session = this.sessions().find((s) => s.id === sessionId) ?? null;
        this.previewSession.set(session);
        if (session) {
            this.isPanelOpen.set(true);
        }
    }

    public canStopSession(status: GraphSessionStatus): boolean {
        return !isTerminalSessionStatus(status);
    }

    public onStopSession(sessionId: number): void {
        this.graphSessionService
            .stopSessionById(sessionId)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: () => {
                    this.sessions.update((list) =>
                        list.map((s) =>
                            s.id === sessionId
                                ? { ...s, status: GraphSessionStatus.STOP, finished_at: new Date().toISOString() }
                                : s
                        )
                    );
                },
                error: (err) => {
                    console.error('Failed to stop session', err);
                },
            });
    }

    public onDeleteSelected(ids: number[]): void {
        this.deleteSessions(ids);
    }

    public onDurationFilterChange(filter: DurationFilter | null): void {
        this.durationFilter.set(filter);
        this.currentPage.set(1);
    }

    public onDateFilterChange(filter: DateRangeFilter | null): void {
        this.dateFilter.set(filter);
        this.currentPage.set(1);
    }

    /** Exports the selected sessions, or every one the filters match, as a background job that outlives the page. */
    public onExport(format: ExportFormat): void {
        if (this.selectedIds().size === 0 && this.totalCount() === 0) {
            return;
        }
        this.isExporting.set(true);
        const activeStatuses = this.statusFilter().filter((s) => s !== 'all');
        const selectedFlowNames = this.flowFilter();
        const request = sessionExportRequest(
            this.selectedIds(),
            {
                graphNames: selectedFlowNames,
                statuses: activeStatuses,
                triggerTypes: this.triggerFilter(),
                runTypes: this.runTypeFilter(),
                errorCauseOnly: this.isErrorCauseFilter(),
                durationFilter: this.durationFilter(),
                dateFilter: this.dateFilter(),
            },
            format
        );
        const start = this.transferJobs
            .startExport('sessions', request)
            .pipe(finalize(() => this.isExporting.set(false)));
        this.transferExport.export(start).subscribe();
    }

    public onExportItemSelected(item: ActionDropdownItem): void {
        this.onExport(item.value as ExportFormat);
    }

    // isDeleting covers only the request: the open confirmation dialog already blocks the page
    private deleteSessions(ids: number[]): void {
        if (ids.length === 0 || this.isDeleting()) return;

        this.sessionDeletionService
            .confirmDeletion(ids)
            .pipe(
                filter((confirmed) => confirmed),
                switchMap(() => {
                    this.isDeleting.set(true);
                    return this.sessionDeletionService.delete(ids).pipe(finalize(() => this.isDeleting.set(false)));
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => {
                this.selectedIds.update((prev) => {
                    const next = new Set(prev);
                    ids.forEach((id) => next.delete(id));
                    return next;
                });
                const previewedSession = this.previewSession();
                if (previewedSession && ids.includes(previewedSession.id)) {
                    this.previewSession.set(null);
                    this.isPanelOpen.set(false);
                }

                const remaining = this.sessions().filter((s) => !ids.includes(s.id));
                if (remaining.length === 0 && this.currentPage() > 1) {
                    this.currentPage.set(this.currentPage() - 1);
                } else {
                    this.reloadTrigger.update((val) => val + 1);
                }
            });
    }

    private loadGlobalSessions(
        limit: number,
        offset: number,
        status: string[],
        sort: 'asc' | 'desc' = 'desc',
        graphName?: string[],
        triggerType?: TriggerType[],
        isErrorCause?: boolean,
        durationFilter?: DurationFilter | null,
        dateFilter?: DateRangeFilter | null,
        runType?: SessionRunType[]
    ): void {
        this.cancelLoad$.next();
        this.cancelPolling$.next();
        this.isLoaded.set(false);
        const ordering = sort === 'asc' ? 'created_at' : '-created_at';
        this.graphSessionService
            .getGlobalSessions(
                limit,
                offset,
                status,
                ordering,
                graphName,
                triggerType,
                isErrorCause,
                durationFilter,
                dateFilter,
                runType
            )
            .pipe(takeUntil(this.cancelLoad$), takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (response) => {
                    this.sessions.set(response.results);
                    this.syncPreviewSession(response.results);
                    this.totalCount.set(response.count);
                    this.isLoaded.set(true);
                    this.startBackgroundRefresh();
                },
                error: () => {
                    this.totalCount.set(0);
                    this.sessions.set([]);
                    this.isLoaded.set(true);
                    this.pageSize.set(this.preferredPageSize);
                    this.currentPage.set(1);
                },
            });
    }

    private startBackgroundRefresh(): void {
        interval(GlobalSessionsListComponent.POLL_INTERVAL_MS)
            .pipe(
                switchMap(() => {
                    const ordering = this.sortOrder() === 'asc' ? 'created_at' : '-created_at';
                    return this.graphSessionService
                        .getGlobalSessions(
                            this.pageSize(),
                            (this.currentPage() - 1) * this.pageSize(),
                            this.statusFilter(),
                            ordering,
                            this.flowFilter(),
                            this.triggerFilter(),
                            this.isErrorCauseFilter(),
                            this.durationFilter(),
                            this.dateFilter(),
                            this.runTypeFilter()
                        )
                        .pipe(catchError(() => EMPTY));
                }),
                takeUntil(this.cancelPolling$),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((response) => {
                this.sessions.set(response.results);
                this.syncPreviewSession(response.results);
                this.totalCount.set(response.count);
            });
    }

    private syncPreviewSession(sessions: GraphSessionLight[]): void {
        const current = this.previewSession();
        if (!current) return;
        const updated = sessions.find((s) => s.id === current.id);
        if (updated) {
            this.previewSession.set(updated);
        }
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
}
