import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    DOCUMENT,
    effect,
    ElementRef,
    inject,
    Injector,
    OnInit,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import {
    ActionDropdownButtonComponent,
    ActionDropdownItem,
    AppSvgIconComponent,
    NumberStepperComponent,
    StatusBadgeComponent,
    StatusBadgeTone,
} from '@shared/components';
import {
    AUDIT_TABLE_DEFAULT_PAGE_SIZE,
    MAX_TABLE_PAGE_SIZE,
    MIN_TABLE_PAGE_SIZE,
    TABLE_PAGE_SIZE_STEP,
} from '@shared/constants';
import { HasPermissionDirective, ResizableSidebarDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import { SidebarWidthOptions, SidebarWidthService } from '@shared/services';
import { downloadBlob, extractServerMessage } from '@shared/utils';
import {
    catchError,
    debounceTime,
    filter,
    finalize,
    forkJoin,
    fromEvent,
    interval,
    merge,
    of,
    Subject,
    Subscription,
} from 'rxjs';

import { ExportFormat } from '../../core/services/import-export.service';
import { ActiveOrgService } from '../../services/auth/active-org.service';
import { ProfileService } from '../../services/auth/profile.service';
import { UserPreferencesService } from '../../services/auth/user-preferences.service';
import { ListPreferencesService } from '../../services/list-preferences.service';
import { ToastService } from '../../services/notifications';
import { AgentDefinitionsApiService } from '../agent-definitions/services/agent-definitions-api.service';
import { FlowsApiService } from '../flows/services/flows-api.service';
import { CustomToolsService } from '../tools/services/custom-tools/custom-tools.service';
import { McpToolsService } from '../tools/services/mcp-tools/mcp-tools.service';
import { AuditFilterChipsComponent } from './components/audit-filter-chips/audit-filter-chips.component';
import { AuditFiltersPanelComponent } from './components/audit-filters-panel/audit-filters-panel.component';
import { AuditHighlightComponent } from './components/audit-highlight/audit-highlight.component';
import { AuditValueViewerComponent } from './components/audit-value-viewer/audit-value-viewer.component';
import { AUDIT_FIELD_CATALOG } from './models/audit-domain.models';
import { AuditEnumOption, AuditFilterState, EMPTY_AUDIT_FILTER } from './models/audit-filter.models';
import { SESSION_FIELD_CATALOG } from './models/audit-filter-options';
import {
    AuditExportRequest,
    AuditSessionEvent,
    AuditSessionRowStatus,
    SessionSearchRequest,
    SessionSearchResponse,
} from './models/audit-session.models';
import { AuditJsonPipe } from './pipes/audit-json.pipe';
import { AuditApiService } from './services/audit-api.service';
import { AuditPresetsApiService } from './services/audit-presets-api.service';
import { loadAuditPresetState } from './utils/audit-default-preset.util';
import {
    auditFilterStorageKey,
    readStoredAuditFilter,
    writeStoredAuditFilter,
} from './utils/audit-filter-storage.util';
import { AuditResizableColumns } from './utils/audit-resizable-columns.util';
import { buildTimeZoneLabel } from './utils/audit-time-zone-label.util';
import { AuditRow, buildAuditRows } from './utils/build-audit-rows.util';
import { compileAuditFilter } from './utils/compile-audit-filter.util';
import { clearAuditFilterField, describeAuditFilter } from './utils/describe-audit-filter.util';
import { sanitizeToolName } from './utils/sanitize-tool-name.util';

const POLL_INTERVAL_MS = 10_000;
const SEARCH_DEBOUNCE_MS = 400;
const PANEL_WIDTH_KEY = 'audit-side-panel';
const PANEL_WIDTH_OPTIONS = { defaultWidth: 480, minWidth: 360, maxWidth: 960 } satisfies SidebarWidthOptions;

interface AuditTableColumn {
    label: string;
    className: string;
    defaultWidth: number;
}

const AUDIT_TABLE_COLUMNS: AuditTableColumn[] = [
    { label: '', className: 'audit-table__gutter', defaultWidth: 36 },
    { label: 'Kind', className: 'audit-table__kind', defaultWidth: 80 },
    { label: 'Session ID', className: '', defaultWidth: 100 },
    { label: 'Name', className: '', defaultWidth: 182 },
    { label: 'Flow', className: '', defaultWidth: 140 },
    { label: 'Started by', className: '', defaultWidth: 180 },
    { label: 'Node Type', className: '', defaultWidth: 120 },
    { label: 'Status', className: '', defaultWidth: 111 },
    { label: 'Date', className: '', defaultWidth: 150 },
    { label: 'Input', className: '', defaultWidth: 110 },
    { label: 'Output', className: '', defaultWidth: 110 },
    { label: 'Error', className: '', defaultWidth: 110 },
    { label: 'Details', className: '', defaultWidth: 96 },
];

interface AuditStatusBadge {
    tone: StatusBadgeTone;
    icon: string | null;
}

const AUDIT_STATUS_BADGES: Readonly<Record<AuditSessionRowStatus, AuditStatusBadge>> = {
    completed: { tone: 'accent', icon: 'check' },
    failed: { tone: 'error', icon: 'x' },
    running: { tone: 'info', icon: null },
};

// Green is the session's own "done": a completed node or event stays purple.
const COMPLETED_SESSION_BADGE: AuditStatusBadge = { tone: 'success', icon: 'check' };

/** A status the app does not know yet (a newer backend): shown, plain, rather than breaking the row. */
const UNKNOWN_AUDIT_STATUS_BADGE: AuditStatusBadge = { tone: 'neutral', icon: null };

interface ViewedValue {
    rowId: string;
    field: string;
    rowName: string;
    value: string;
    isPlainText: boolean;
}

@Component({
    selector: 'app-audit-sessions-browser',
    standalone: true,
    imports: [
        CommonModule,
        UserDatePipe,
        AppSvgIconComponent,
        NumberStepperComponent,
        AuditFiltersPanelComponent,
        AuditFilterChipsComponent,
        AuditHighlightComponent,
        AuditJsonPipe,
        AuditValueViewerComponent,
        ActionDropdownButtonComponent,
        HasPermissionDirective,
        ResizableSidebarDirective,
        MatTooltip,
        StatusBadgeComponent,
    ],
    providers: [{ provide: AUDIT_FIELD_CATALOG, useValue: SESSION_FIELD_CATALOG }],
    templateUrl: './audit-sessions-browser.component.html',
    styleUrls: ['./audit-sessions-browser.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AuditSessionsBrowserComponent implements OnInit {
    // The side panel comes after the table, so opening it moves the focus in and closing it hands it back.
    private readonly filtersToggle = viewChild.required<ElementRef<HTMLButtonElement>>('filtersToggle');
    private readonly filtersPanel = viewChild(AuditFiltersPanelComponent);
    private readonly valueViewer = viewChild(AuditValueViewerComponent);
    private readonly filterChips = viewChild(AuditFilterChipsComponent);

    private auditApiService = inject(AuditApiService);
    private flowApiService = inject(FlowsApiService);
    private agentService = inject(AgentDefinitionsApiService);
    private customToolsService = inject(CustomToolsService);
    private mcpToolsService = inject(McpToolsService);
    private destroyRef = inject(DestroyRef);
    private document = inject(DOCUMENT);
    private injector = inject(Injector);
    private toastService = inject(ToastService);
    private profileService = inject(ProfileService);
    private readonly presetsApiService = inject(AuditPresetsApiService);
    private readonly listPreferences = inject(ListPreferencesService);
    private readonly displayZone = inject(UserPreferencesService).displayZone;
    // Read once: an org switch remounts this page, so a later org change must not redirect writes.
    private readonly activeOrgId = inject(ActiveOrgService).activeOrgId();
    // Read once too, so the saved filter stays the opener's. Normally loaded by the bootstrap guard; when it is not
    // (a re-bootstrap still running), the id is null and this page neither reads nor saves a filter.
    private readonly openerUserId = this.profileService.currentUserSignal()?.id ?? null;
    private readonly appliedFilterStorageKey = auditFilterStorageKey(this.activeOrgId, this.openerUserId, 'applied');
    private readonly draftFilterStorageKey = auditFilterStorageKey(this.activeOrgId, this.openerUserId, 'draft');
    private searchSubscription: Subscription | null = null;
    private searchInput = new Subject<string>();

    public readonly timeZoneLabel = computed(() => buildTimeZoneLabel(this.displayZone()));
    public isLoading = signal<boolean>(false);
    public loadError = signal<boolean>(false);
    public loadErrorMessage = signal<string | null>(null);
    public isPartial = signal<boolean>(false);
    // The table's own control changes it for this visit only; the next visit opens with the preference again.
    public pageSize = signal<number>(this.listPreferences.pageSize() ?? AUDIT_TABLE_DEFAULT_PAGE_SIZE);
    public areColumnsExpanded = signal<boolean>(false);
    protected readonly columns = AUDIT_TABLE_COLUMNS;
    protected readonly resizableColumns = new AuditResizableColumns(
        AUDIT_TABLE_COLUMNS.map((column) => column.defaultWidth)
    );
    public isFiltersPanelOpen = signal<boolean>(false);
    protected readonly panelWidthKey = PANEL_WIDTH_KEY;
    protected readonly panelWidthOptions = PANEL_WIDTH_OPTIONS;
    protected readonly panelWidth = inject(SidebarWidthService).getWidth(PANEL_WIDTH_KEY, PANEL_WIDTH_OPTIONS);
    protected viewedValue = signal<ViewedValue | null>(null);
    private valueViewerTrigger: HTMLElement | null = null;
    private rawEvents = signal<AuditSessionEvent[]>([]);
    private cursorStack = signal<(string | null)[]>([null]);
    private nextCursor = signal<string | null>(null);
    private appliedFilter = signal<AuditFilterState>(readStoredAuditFilter(this.appliedFilterStorageKey));
    // a selection made in the panel but not applied yet also survives a reload
    protected draftFilter = signal<AuditFilterState>(
        readStoredAuditFilter(this.draftFilterStorageKey, this.appliedFilter())
    );
    private collapsedIds = signal<ReadonlySet<string>>(new Set());
    private readonly persistAppliedFilter = effect(() =>
        this.persistFilter(this.appliedFilterStorageKey, this.appliedFilter())
    );
    private readonly persistDraftFilter = effect(() =>
        this.persistFilter(this.draftFilterStorageKey, this.draftFilter())
    );
    public flowNames = signal<string[]>([]);
    public startedByValues = signal<string[]>([]);
    public exportingFormat = signal<ExportFormat | null>(null);
    public allRows = computed(() => buildAuditRows(this.rawEvents()));
    public isRowCollapsed(id: string): boolean {
        return this.collapsedIds().has(id);
    }
    protected exportLabel = computed(() => {
        const format = this.exportingFormat();
        return format ? `Generating ${format.toUpperCase()}...` : 'Export';
    });
    protected readonly exportItems: ActionDropdownItem[] = [
        { label: 'Export as JSON', value: 'json' },
        { label: 'Export as CSV', value: 'csv' },
    ];
    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
    protected readonly minPageSize = MIN_TABLE_PAGE_SIZE;
    protected readonly maxPageSize = MAX_TABLE_PAGE_SIZE;
    protected readonly pageSizeStep = TABLE_PAGE_SIZE_STEP;

    public hasCollapsibleRows = computed(() => this.allRows().some((row) => row.hasChildren));
    public areAllRowsExpanded = computed(() => this.collapsedIds().size === 0);

    public toggleAllRows(): void {
        if (this.areAllRowsExpanded()) {
            this.collapsedIds.set(
                new Set(
                    this.allRows()
                        .filter((row) => row.hasChildren)
                        .map((row) => row.event.id)
                )
            );
            return;
        }
        this.collapsedIds.set(new Set());
    }

    public rows = computed(() => {
        const collapsed = this.collapsedIds();
        if (collapsed.size === 0) {
            return this.allRows();
        }
        return this.allRows().filter((row) => !row.parentIds.some((id) => collapsed.has(id)));
    });

    public appliedChips = computed(() =>
        describeAuditFilter(
            this.appliedFilter(),
            SESSION_FIELD_CATALOG,
            {
                agents: this.agentOptions(),
                tools: this.toolOptions(),
            },
            this.displayZone()
        )
    );
    public activeFilterCount = computed(() => this.appliedChips().length);
    protected appliedSearchText = computed(() => this.appliedFilter().searchText);
    protected highlightTerm = computed(() => this.appliedSearchText().trim());
    public queryError = computed(() => (this.appliedFilter().mode === 'query' ? this.loadErrorMessage() : null));
    public canGoNewer = computed(() => this.cursorStack().length > 1);
    public canGoOlder = computed(() => this.nextCursor() !== null);

    public counts = computed(() => {
        const events = this.rawEvents();
        return {
            matches: events.filter((event) => event.filter_matched).length,
            rows: events.length,
            sessions: events.filter((event) => event.kind === 'session').length,
            nodes: events.filter((event) => event.kind === 'node').length,
            events: events.filter((event) => event.kind === 'event').length,
        };
    });

    public toggleRow(id: string): void {
        this.collapsedIds.update((current) => {
            const next = new Set(current);
            if (!next.delete(id)) {
                next.add(id);
            }
            return next;
        });
    }

    public ngOnInit(): void {
        this.loadFirstPage();
        this.loadFlowNames();
        this.loadStartedByValues();
        this.loadAgents();
        this.loadTools();
        this.startPolling();
        this.listenToSearchInput();
    }

    public onSearchInput(text: string): void {
        this.searchInput.next(text);
    }

    public applySearch(text: string): void {
        if (text.trim() === this.appliedFilter().searchText.trim()) {
            return;
        }
        const searchText = text.trim() === '' ? '' : text;
        this.appliedFilter.update((state) => ({ ...state, searchText }));
        this.draftFilter.update((state) => ({ ...state, searchText }));
        this.cursorStack.set([null]);
        this.loadSessions();
    }

    // the stepper emits on every keystroke, so a half-typed or out-of-range number is ignored until it is valid
    public setPageSize(size: number | null): void {
        if (size === null || size < MIN_TABLE_PAGE_SIZE || size > MAX_TABLE_PAGE_SIZE || size === this.pageSize()) {
            return;
        }
        this.pageSize.set(size);
        this.cursorStack.set([null]);
        this.loadSessions();
    }

    public goToFirstPage(): void {
        if (!this.canGoNewer()) {
            return;
        }
        this.cursorStack.set([null]);
        this.loadSessions();
    }

    public goToNewerPage(): void {
        if (!this.canGoNewer()) {
            return;
        }
        this.cursorStack.update((stack) => stack.slice(0, -1));
        this.loadSessions();
    }

    public goToOlderPage(): void {
        const cursor = this.nextCursor();
        if (cursor === null) {
            return;
        }
        this.cursorStack.update((stack) => [...stack, cursor]);
        this.loadSessions();
    }

    public setColumnsExpanded(expanded: boolean): void {
        this.areColumnsExpanded.set(expanded);
    }

    public toggleFiltersPanel(): void {
        if (this.viewedValue()) {
            this.viewedValue.set(null);
            this.valueViewerTrigger = null;
            this.isFiltersPanelOpen.set(true);
            this.focusAfterRender(() => this.filtersPanel()?.focus());
            return;
        }
        const opening = !this.isFiltersPanelOpen();
        this.isFiltersPanelOpen.set(opening);
        if (opening) this.focusAfterRender(() => this.filtersPanel()?.focus());
    }

    public closeFiltersPanel(): void {
        this.draftFilter.set(this.appliedFilter());
        this.isFiltersPanelOpen.set(false);
        this.filtersToggle().nativeElement.focus();
    }

    public applyFilters(state: AuditFilterState = this.draftFilter()): void {
        const wasPanelOpen = this.isFiltersPanelOpen();
        this.draftFilter.set(state);
        this.appliedFilter.set(state);
        this.cursorStack.set([null]);
        this.isFiltersPanelOpen.set(false);
        this.loadSessions();
        // the button that applied them goes with the panel
        if (wasPanelOpen) this.filtersToggle().nativeElement.focus();
    }

    public removeFilter(key: string): void {
        const next = clearAuditFilterField(this.appliedFilter(), key);
        this.appliedFilter.set(next);
        this.draftFilter.set(next);
        this.cursorStack.set([null]);
        this.loadSessions();
    }

    // A chip's remove button goes with its chip: the focus moves to the chip now in its place, or to Filters when
    // none is left.
    protected removeChip(key: string): void {
        const index = this.appliedChips().findIndex((chip) => chip.key === key);
        this.removeFilter(key);
        this.focusAfterRender(() => {
            const chips = this.filterChips();
            if (chips) chips.focusChip(index);
            else this.filtersToggle().nativeElement.focus();
        });
    }

    // Clear all goes with the chips it clears.
    protected clearChips(): void {
        this.clearFilters();
        this.filtersToggle().nativeElement.focus();
    }

    public clearFilters(): void {
        this.draftFilter.set(EMPTY_AUDIT_FILTER);
        this.appliedFilter.set(EMPTY_AUDIT_FILTER);
        this.cursorStack.set([null]);
        this.loadSessions();
    }

    public loadSessions(silent = false): void {
        this.searchSubscription?.unsubscribe();
        const stack = this.cursorStack();
        const { filters, query, matchScope } = compileAuditFilter(this.appliedFilter(), SESSION_FIELD_CATALOG);
        if (!silent) {
            this.isLoading.set(true);
            this.loadError.set(false);
            this.loadErrorMessage.set(null);
        }

        this.searchSubscription = this.auditApiService
            .search<SessionSearchRequest, SessionSearchResponse>('sessions', {
                filters,
                query,
                match_scope: matchScope,
                cursor: stack[stack.length - 1],
                size: this.pageSize(),
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (response) => {
                    this.rawEvents.set(response.items);
                    this.nextCursor.set(response.next_cursor);
                    this.isPartial.set(response.partial);
                    if (silent) {
                        return;
                    }
                    this.isLoading.set(false);
                    this.collapsedIds.set(new Set());
                },
                error: (error: HttpErrorResponse) => {
                    if (silent) {
                        return;
                    }
                    this.loadErrorMessage.set(error.status === 400 ? extractServerMessage(error) : null);
                    this.rawEvents.set([]);
                    this.nextCursor.set(null);
                    this.isPartial.set(false);
                    this.loadError.set(true);
                    this.isLoading.set(false);
                },
            });
    }

    public loadFlowNames(): void {
        this.flowApiService
            .getGraphsLight()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (flows) => {
                    const uniqueNames = new Set(flows.map((flow) => flow.name));
                    const sortedNames = Array.from(uniqueNames).sort((a, b) => a.localeCompare(b));
                    this.flowNames.set(sortedNames);
                },
                error: () => {
                    this.flowNames.set([]);
                },
            });
    }

    public loadStartedByValues(): void {
        this.auditApiService
            .getFieldValues('sessions', 'started_by')
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: ({ values }) => this.startedByValues.set(values),
                error: () => this.startedByValues.set([]),
            });
    }

    public agentOptions = signal<AuditEnumOption[]>([]);
    public toolOptions = signal<AuditEnumOption[]>([]);

    public loadTools(): void {
        forkJoin({
            python: this.customToolsService.getPythonCodeTools().pipe(catchError(() => of([]))),
            mcp: this.mcpToolsService.getMcpTools().pipe(catchError(() => of([]))),
        })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: ({ python, mcp }) => {
                    const names = [...python.map((tool) => tool.name), ...mcp.map((tool) => tool.name)];
                    const byValue = new Map(names.map((name) => [sanitizeToolName(name), name]));
                    this.toolOptions.set(
                        Array.from(byValue, ([value, label]) => ({ value, label })).sort((a, b) =>
                            a.label.localeCompare(b.label)
                        )
                    );
                },
                error: () => this.toolOptions.set([]),
            });
    }

    public loadAgents(): void {
        this.agentService
            .getAgentDefinitions()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (agents) => {
                    this.agentOptions.set(agents.map((agent) => ({ value: String(agent.id), label: agent.name })));
                },
                error: () => this.agentOptions.set([]),
            });
    }

    // Opens with the user's default preset when no filter is applied yet, as if they picked it in the presets panel.
    // A preset that is gone (deleted, unshared) or a failed lookup leaves the filter empty.
    private loadFirstPage(): void {
        const presetId = this.activeFilterCount() === 0 ? this.listPreferences.defaultPresetId('audit_sessions') : null;
        if (presetId === null) {
            this.loadSessions();
            return;
        }
        this.isLoading.set(true);
        loadAuditPresetState(this.presetsApiService, SESSION_FIELD_CATALOG, presetId)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((state) => {
                // A filter the user applied meanwhile has loaded its own page and is kept.
                if (this.activeFilterCount() > 0) return;
                if (state === null) {
                    this.loadSessions();
                    return;
                }
                this.draftFilter.set(state);
                this.appliedFilter.set(state);
                this.loadSessions();
            });
    }

    private startPolling(): void {
        merge(interval(POLL_INTERVAL_MS), fromEvent(this.document, 'visibilitychange'))
            .pipe(
                filter(() => this.canRefreshSilently()),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.loadSessions(true));
    }

    private listenToSearchInput(): void {
        this.searchInput
            .pipe(debounceTime(SEARCH_DEBOUNCE_MS), takeUntilDestroyed(this.destroyRef))
            .subscribe((text) => this.applySearch(text));
    }

    private canRefreshSilently(): boolean {
        return (
            this.cursorStack().length === 1 &&
            this.document.visibilityState === 'visible' &&
            !this.isLoading() &&
            !this.loadError() &&
            (this.searchSubscription?.closed ?? true)
        );
    }

    public exportFiltered(format: ExportFormat): void {
        const { filters, query, matchScope } = compileAuditFilter(this.appliedFilter(), SESSION_FIELD_CATALOG);
        // The file writes its dates in the display timezone, so it shows the same times as this table.
        const request: AuditExportRequest = {
            format,
            filters,
            query,
            match_scope: matchScope,
            time_zone: this.displayZone(),
        };
        this.exportingFormat.set(format);

        this.auditApiService
            .downloadExport('sessions', request)
            .pipe(
                finalize(() => this.exportingFormat.set(null)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (response) => {
                    if (response.body) {
                        downloadBlob(response.body, `audit_export_${Date.now()}.${format}`);
                    }
                },
                error: () => this.toastService.error('Failed to export audit records'),
            });
    }

    public onExportItemSelected(item: ActionDropdownItem): void {
        this.exportFiltered(item.value as ExportFormat);
    }

    protected openValue(trigger: HTMLElement, field: string, row: AuditRow, value: string, isPlainText = false): void {
        const rowName = row.event.name || row.nameLabel || '';
        this.valueViewerTrigger = trigger;
        this.viewedValue.set({ rowId: row.event.id, field, rowName, value, isPlainText });
        this.focusAfterRender(() => this.valueViewer()?.focus());
    }

    protected statusBadge(status: AuditSessionRowStatus, isSession: boolean): AuditStatusBadge {
        if (isSession && status === 'completed') {
            return COMPLETED_SESSION_BADGE;
        }
        return AUDIT_STATUS_BADGES[status] ?? UNKNOWN_AUDIT_STATUS_BADGE;
    }

    protected isValueViewed(field: string, row: AuditRow): boolean {
        const viewed = this.viewedValue();
        return viewed?.rowId === row.event.id && viewed.field === field;
    }

    // the panel is not a dialog, so focus is handed back to the cell by hand instead of falling to <body>
    protected closeValueViewer(): void {
        this.viewedValue.set(null);
        this.valueViewerTrigger?.focus();
        this.valueViewerTrigger = null;
    }

    // Escape in the value viewer is its own (it listens on the document); a dropdown that took this Escape marks it.
    protected onPanelEscape(event: Event): void {
        if (event.defaultPrevented || this.viewedValue() || !this.isFiltersPanelOpen()) return;
        this.closeFiltersPanel();
    }

    // Sign-out clears the stored filters at once but leaves this page only when the server answers; a search that
    // lands in between must not write the filter back for the next person. Untracked: the signed-in user only decides
    // whether a filter change is saved; reloading the user (as an org switch does after clearing) must not save again.
    private persistFilter(key: string | null, state: AuditFilterState): void {
        if (untracked(() => this.profileService.currentUserSignal()?.id) !== this.openerUserId) {
            return;
        }
        writeStoredAuditFilter(key, state);
    }

    private focusAfterRender(focus: () => void): void {
        afterNextRender(focus, { injector: this.injector });
    }
}
