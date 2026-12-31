import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { CdkScrollable } from '@angular/cdk/scrolling';
import {
    ChangeDetectionStrategy,
    ChangeDetectorRef,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    HostListener,
    Inject,
    inject,
    linkedSignal,
    OnDestroy,
    OnInit,
    signal,
    ViewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { Router } from '@angular/router';
import {
    ActionDropdownButtonComponent,
    ActionDropdownItem,
    AppSvgIconComponent,
    DialogShellComponent,
    InputNumberComponent,
    PaginationControlsComponent,
    SearchComponent,
    StatusBadgeComponent,
    StopButtonComponent,
} from '@shared/components';
import {
    MAX_TABLE_PAGE_SIZE,
    MIN_TABLE_PAGE_SIZE,
    SESSION_LIST_DEFAULT_PAGE_SIZE,
    TABLE_PAGE_SIZE_STEP,
} from '@shared/constants';
import { HasEntityActionDirective } from '@shared/directives';
import { ActionCode, DateRangeFilter, GraphSessionStatus, isTerminalSessionStatus, ResourceCode } from '@shared/models';
import {
    catchError,
    debounceTime,
    distinctUntilChanged,
    EMPTY,
    filter,
    finalize,
    interval,
    map,
    merge,
    Subject,
    switchMap,
    takeUntil,
} from 'rxjs';
import { GraphMessagesComponent } from 'src/app/pages/running-graph/components/graph-messages/graph-messages.component';

import { ExportFormat } from '../../../../core/models/transfer-job.model';
import { TransferExportService } from '../../../../core/services/transfer-export.service';
import { TransferJobsService } from '../../../../core/services/transfer-jobs.service';
import { ListPreferencesService } from '../../../../services/list-preferences.service';
import { ToastService } from '../../../../services/notifications';
import { GraphDto } from '../../models/graph.model';
import {
    GraphSessionLight,
    GraphSessionService,
    SessionRunType,
    TriggerType,
} from '../../services/flows-sessions.service';
import { SessionDeletionService } from '../../services/session-deletion.service';
import { sessionExportRequest } from '../../utils/session-export-request.util';
import { FlowSessionsTableComponent } from './flow-sessions-table.component';
import { SessionRef } from './trigger-display.constants';

@Component({
    selector: 'app-flow-sessions-list',
    templateUrl: './flow-sessions-list.component.html',
    styleUrls: ['./flow-sessions-list.component.scss'],
    imports: [
        CdkScrollable,
        DialogShellComponent,
        FlowSessionsTableComponent,
        PaginationControlsComponent,
        SearchComponent,
        AppSvgIconComponent,
        MatTooltip,
        ActionDropdownButtonComponent,
        InputNumberComponent,
        HasEntityActionDirective,
        StopButtonComponent,
        StatusBadgeComponent,
        GraphMessagesComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowSessionsListComponent implements OnInit, OnDestroy {
    @ViewChild('bodyRef') bodyRef!: ElementRef<HTMLElement>;

    public flow!: GraphDto;
    // Set in the constructor with `flow`: a field initializer would run before the injected dialog data is assigned.
    protected readonly dialogTitle: string;
    public sessions = signal<GraphSessionLight[]>([]);
    public isLoaded = signal<boolean>(false);
    public currentPage = signal(1);
    // What the list opens with and falls back to after a failed load. The input below changes the size for this
    // visit only.
    private readonly preferredPageSize = inject(ListPreferencesService).pageSize() ?? SESSION_LIST_DEFAULT_PAGE_SIZE;
    public pageSize = signal(this.preferredPageSize);
    // what the input shows; may hold a half-typed value until it is committed on blur or Enter
    public pageSizeDraft = linkedSignal<number | null>(() => this.pageSize());
    public readonly pageSizeMin = MIN_TABLE_PAGE_SIZE;
    public readonly pageSizeStep = TABLE_PAGE_SIZE_STEP;
    public statusFilter = signal<string[]>(['all']);
    // the committed (debounced) search term sent to the API; partial match on the session id
    public idSearch = signal<string>('');
    public triggerFilter = signal<TriggerType[]>([]);
    public runTypeFilter = signal<SessionRunType[]>([]);
    public dateFilter = signal<DateRangeFilter | null>(null);
    public totalCount = signal(0);
    // Stops one step past the last session (35 sessions → 40). The current size is
    // always allowed, so a filter that shrinks the list does not mark it invalid.
    public readonly pageSizeMax = computed(() => {
        const sizeShowingAll = Math.ceil(this.totalCount() / this.pageSizeStep) * this.pageSizeStep;
        const allowed = Math.max(this.pageSizeMin, Math.min(sizeShowingAll, this.pageSizeLimit));
        return Math.max(allowed, this.pageSize());
    });
    private reloadTrigger = signal(0);
    public selectedIds = signal<Set<number>>(new Set());
    public previewSessionId = signal<number | null>(null);
    public previewSession = computed(() => this.sessions().find((s) => s.id === this.previewSessionId()) ?? null);
    public isPanelOpen = signal(false);
    public rightPanelWidth = signal(35);
    private isResizing = false;
    private resizeStartX = 0;
    private resizeStartWidth = 0;
    public isExporting = signal(false);
    public isDeleting = signal(false);
    private cancelLoad$ = new Subject<void>();
    private readonly destroyRef = inject(DestroyRef);
    private readonly transferJobs = inject(TransferJobsService);
    private readonly transferExport = inject(TransferExportService);
    private readonly toastService = inject(ToastService);
    private readonly sessionDeletionService = inject(SessionDeletionService);
    private readonly pageSizeLimit = MAX_TABLE_PAGE_SIZE;
    // valid page sizes typed or stepped to; null cancels a pending one (an invalid value was typed after it)
    private readonly pageSizeInput$ = new Subject<number | null>();
    private readonly idSearchInput$ = new Subject<string>();

    readonly exportItems: ActionDropdownItem[] = [
        { label: 'Export as JSON', value: 'json' },
        { label: 'Export as CSV', value: 'csv' },
    ];
    private cancelPolling$ = new Subject<void>();
    private destroy$ = new Subject<void>();
    private pendingIds = new Set<number>();
    private static readonly POLL_INTERVAL_MS = 5000;
    private static readonly PAGE_SIZE_INPUT_DEBOUNCE_MS = 300;
    private static readonly ID_SEARCH_DEBOUNCE_MS = 300;

    constructor(
        private graphSessionService: GraphSessionService,
        @Inject(DIALOG_DATA) public data: { flow: GraphDto },
        private router: Router,
        public dialogRef: DialogRef<unknown>,
        private cdr: ChangeDetectorRef
    ) {
        this.flow = data.flow;
        this.dialogTitle = `Sessions for ${data.flow.name}`;
        this.idSearchInput$
            .pipe(
                debounceTime(FlowSessionsListComponent.ID_SEARCH_DEBOUNCE_MS),
                distinctUntilChanged(),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((term) => {
                this.idSearch.set(term);
                this.currentPage.set(1);
            });
        this.pageSizeInput$
            .pipe(
                debounceTime(FlowSessionsListComponent.PAGE_SIZE_INPUT_DEBOUNCE_MS),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((size) => {
                if (size !== null) {
                    this.applyPageSize(size);
                }
            });
        effect(() => {
            const page = this.currentPage();
            const size = this.pageSize();
            const status = this.statusFilter();
            const idSearch = this.idSearch();
            const triggerType = this.triggerFilter();
            const dateFilter = this.dateFilter();
            const runType = this.runTypeFilter();
            this.reloadTrigger();
            this.loadSessions(size, (page - 1) * size, status, idSearch, triggerType, dateFilter, runType);
        });
    }

    public ngOnInit(): void {
        this.currentPage.set(1);
    }

    private loadSessions(
        limit: number,
        offset: number,
        status: string[],
        idSearch: string = '',
        triggerType: TriggerType[] = [],
        dateFilter: DateRangeFilter | null = null,
        runType: SessionRunType[] = []
    ): void {
        this.cancelLoad$.next();
        this.cancelPolling$.next();
        this.pendingIds.clear();
        this.isLoaded.set(false);
        if (this.flow && this.flow.id) {
            this.graphSessionService
                .getSessionsByGraphId(
                    this.flow.id,
                    false,
                    limit,
                    offset,
                    status,
                    null,
                    idSearch,
                    null,
                    triggerType,
                    dateFilter,
                    runType
                )
                .pipe(takeUntil(this.cancelLoad$))
                .subscribe({
                    next: (sessions) => {
                        this.sessions.set(sessions.results);
                        this.isLoaded.set(true);
                        this.totalCount.set(sessions.count);
                        this.cdr.markForCheck();
                        this.startStatusPolling();
                    },
                    error: () => {
                        this.totalCount.set(0);
                        this.sessions.set([]);
                        this.isLoaded.set(true);
                        this.pageSize.set(this.preferredPageSize);
                        this.currentPage.set(1);
                    },
                });
        } else {
            this.isLoaded.set(true);
        }
    }

    private startStatusPolling(): void {
        this.pendingIds = new Set(
            this.sessions()
                .filter((s) => !isTerminalSessionStatus(s.status))
                .map((s) => s.id)
        );
        if (this.pendingIds.size === 0) return;

        interval(FlowSessionsListComponent.POLL_INTERVAL_MS)
            .pipe(
                switchMap(() => {
                    const ids = Array.from(this.pendingIds);
                    if (ids.length === 0) {
                        this.cancelPolling$.next();
                        return EMPTY;
                    }
                    return merge(
                        ...ids.map((id) =>
                            this.graphSessionService.getSessionUpdates(String(id)).pipe(
                                map((update) => ({ id, status: update.status })),
                                catchError(() => EMPTY)
                            )
                        )
                    );
                }),
                takeUntil(this.cancelPolling$)
            )
            .subscribe(({ id, status }) => this.handleStatusUpdate(id, status));
    }

    private handleStatusUpdate(id: number, status: GraphSessionStatus): void {
        const currentSession = this.sessions().find((s) => s.id === id);
        if (!currentSession) {
            this.pendingIds.delete(id);
            return;
        }
        if (isTerminalSessionStatus(currentSession.status)) {
            this.pendingIds.delete(id);
            return;
        }
        if (currentSession.status === status) return;

        this.sessions.update((sessions) => sessions.map((s) => (s.id === id ? { ...s, status } : s)));

        if (isTerminalSessionStatus(status)) {
            this.pendingIds.delete(id);
            this.graphSessionService
                .getSessionById(id)
                .pipe(
                    takeUntil(this.destroy$),
                    catchError(() => EMPTY)
                )
                .subscribe((fullSession) => {
                    this.sessions.update((sessions) =>
                        sessions.map((s) =>
                            s.id === id ? { ...s, status: fullSession.status, finished_at: fullSession.finished_at } : s
                        )
                    );
                });
            if (this.pendingIds.size === 0) {
                this.cancelPolling$.next();
            }
        }
    }

    public onDeleteSelected(ids: number[]): void {
        this.deleteSessions(ids);
    }

    private reloadAfterDeletion(deletedIds: number[]): void {
        const currentSessions = this.sessions();
        const remainingSessionsOnPage = currentSessions.filter((session) => !deletedIds.includes(session.id));
        const currentPageNumber = this.currentPage();

        if (remainingSessionsOnPage.length === 0 && currentPageNumber > 1) {
            this.currentPage.set(currentPageNumber - 1);
        } else {
            this.reloadTrigger.update((val) => val + 1);
        }
    }

    public onViewSession(sessionId: number): void {
        this.router.navigate(['/graph', this.flow.id, 'session', sessionId]);
        this.dialogRef.close();
    }

    public onViewStartingSession(session: SessionRef): void {
        this.router.navigate(['/graph', session.graphId, 'session', session.sessionId]);
        this.dialogRef.close();
    }

    public onStopSession(sessionId: number): void {
        this.graphSessionService.stopSessionById(sessionId).subscribe({
            next: () => {
                this.sessions.update((sessions) =>
                    sessions.map((s) =>
                        s.id === sessionId
                            ? { ...s, status: GraphSessionStatus.STOP, finished_at: new Date().toISOString() }
                            : s
                    )
                );
                this.pendingIds.delete(sessionId);
                if (this.pendingIds.size === 0) {
                    this.cancelPolling$.next();
                }
            },
            error: (err) => {
                console.error('Failed to stop session', err);
            },
        });
    }

    public onPreviewSession(sessionId: number | null): void {
        this.previewSessionId.set(sessionId);
        this.isPanelOpen.set(sessionId !== null);
    }

    public togglePanel(): void {
        if (this.isPanelOpen()) {
            this.previewSessionId.set(null);
        }
        this.isPanelOpen.update((open) => !open);
    }

    public canStopSession(status: GraphSessionStatus): boolean {
        return !isTerminalSessionStatus(status);
    }

    public startResize(event: MouseEvent): void {
        event.preventDefault();
        this.isResizing = true;
        this.resizeStartX = event.clientX;
        this.resizeStartWidth = this.rightPanelWidth();
    }

    @HostListener('document:mousemove', ['$event'])
    public onMouseMove(event: MouseEvent): void {
        if (!this.isResizing) return;
        const containerWidth = this.bodyRef.nativeElement.getBoundingClientRect().width;
        const dxPercent = ((this.resizeStartX - event.clientX) / containerWidth) * 100;
        this.rightPanelWidth.set(Math.min(60, Math.max(15, this.resizeStartWidth + dxPercent)));
    }

    @HostListener('document:mouseup')
    public onMouseUp(): void {
        this.isResizing = false;
    }

    onPageChange(page: number) {
        this.currentPage.set(page);
    }

    onPageSizeChange(size: number | null) {
        // The input emits on every keystroke and step. Debouncing keeps "100" from fetching
        // a page of 10 on the way; invalid values wait for onPageSizeCommit.
        this.pageSizeInput$.next(size !== null && this.isValidPageSize(size) ? size : null);
    }

    onPageSizeCommit() {
        this.pageSizeInput$.next(null);
        const draft = this.pageSizeDraft();
        if (draft !== null && this.isValidPageSize(draft)) {
            this.applyPageSize(draft);
            return;
        }
        const corrected = this.nearestValidPageSize(draft);
        this.toastService.warning(
            `Sessions to display must be from ${this.pageSizeMin} to ${this.pageSizeMax()}. Set to ${corrected}.`
        );
        this.pageSizeDraft.set(corrected);
        this.applyPageSize(corrected);
    }

    onStatusFilterChange(values: string[]) {
        this.currentPage.set(1);
        this.statusFilter.set(values);
    }

    public ngOnDestroy() {
        this.destroy$.next();
        this.destroy$.complete();
        this.cancelLoad$.complete();
        this.cancelPolling$.next();
        this.cancelPolling$.complete();
        this.pendingIds.clear();
        this.sessions.set([]);
    }

    onIdSearchChange(value: string) {
        // ids are integers, so surrounding spaces can never be part of a match
        this.idSearchInput$.next(value.trim());
    }

    onTriggerFilterChange(types: TriggerType[]) {
        this.currentPage.set(1);
        this.triggerFilter.set(types);
    }

    onRunTypeFilterChange(runTypes: SessionRunType[]) {
        this.currentPage.set(1);
        this.runTypeFilter.set(runTypes);
    }

    onDateFilterChange(filter: DateRangeFilter | null) {
        this.currentPage.set(1);
        this.dateFilter.set(filter);
    }

    public onSelectedIdsChange(ids: Set<number>): void {
        this.selectedIds.set(ids);
    }

    public onBulkDelete(): void {
        this.deleteSessions(Array.from(this.selectedIds()));
    }

    /** Exports the selected sessions, or every one the filters match, as a background job that outlives the dialog. */
    public onExport(format: ExportFormat): void {
        if (this.selectedIds().size === 0 && this.totalCount() === 0) {
            return;
        }
        this.isExporting.set(true);
        const activeStatuses = this.statusFilter().filter((s) => s !== 'all');
        const request = sessionExportRequest(
            this.selectedIds(),
            { graphId: this.flow.id, statuses: activeStatuses, idSearch: this.idSearch() },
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

    // any whole number in range is valid; pageSizeStep only drives the +/- buttons
    private isValidPageSize(size: number): boolean {
        return Number.isInteger(size) && size >= this.pageSizeMin && size <= this.pageSizeMax();
    }

    private nearestValidPageSize(size: number | null): number {
        if (size === null) {
            return this.pageSize();
        }
        return Math.min(Math.max(Math.round(size), this.pageSizeMin), this.pageSizeMax());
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
                this.reloadAfterDeletion(ids);
            });
    }

    private applyPageSize(size: number): void {
        if (size === this.pageSize()) {
            return;
        }
        this.pageSize.set(size);
        this.currentPage.set(1);
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
}
