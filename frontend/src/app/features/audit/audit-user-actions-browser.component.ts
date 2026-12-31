import { NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import {
    ActionDropdownButtonComponent,
    ActionDropdownItem,
    AppSvgIconComponent,
    NumberStepperComponent,
} from '@shared/components';
import {
    AUDIT_TABLE_DEFAULT_PAGE_SIZE,
    MAX_TABLE_PAGE_SIZE,
    MIN_TABLE_PAGE_SIZE,
    TABLE_PAGE_SIZE_STEP,
} from '@shared/constants';
import { HasPermissionDirective, ResizableSidebarDirective } from '@shared/directives';
import { ActionCode, AdminMembershipUser, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import { SidebarWidthOptions, SidebarWidthService } from '@shared/services';
import { downloadBlob, extractServerMessage } from '@shared/utils';
import { debounceTime, finalize, Subject, Subscription } from 'rxjs';

import { ExportFormat } from '../../core/services/import-export.service';
import { ActiveOrgService } from '../../services/auth/active-org.service';
import { PermissionsService } from '../../services/auth/permissions.service';
import { UserPreferencesService } from '../../services/auth/user-preferences.service';
import { ConfigService } from '../../services/config';
import { ListPreferencesService } from '../../services/list-preferences.service';
import { ToastService } from '../../services/notifications';
import { FlowsApiService } from '../flows/services/flows-api.service';
import { MembershipsService } from '../role-base-access/services/admin/memberships.service';
import { AuditFilterChipsComponent } from './components/audit-filter-chips/audit-filter-chips.component';
import { AuditFiltersPanelComponent } from './components/audit-filters-panel/audit-filters-panel.component';
import { AuditHighlightComponent } from './components/audit-highlight/audit-highlight.component';
import { AUDIT_FIELD_CATALOG, AuditLookupOptions, AuditLookupSource } from './models/audit-domain.models';
import { AuditEnumOption, AuditFilterState, EMPTY_AUDIT_FILTER } from './models/audit-filter.models';
import { AuditUserAction, UserActionSearchRequest, UserActionSearchResponse } from './models/audit-user-action.models';
import { USER_ACTION_FIELD_CATALOG } from './models/audit-user-action-filter-options';
import { AuditApiService } from './services/audit-api.service';
import { AuditPresetsApiService } from './services/audit-presets-api.service';
import { loadAuditPresetState } from './utils/audit-default-preset.util';
import { AuditResizableColumns } from './utils/audit-resizable-columns.util';
import { buildTimeZoneLabel } from './utils/audit-time-zone-label.util';
import { compileAuditFilter } from './utils/compile-audit-filter.util';
import { clearAuditFilterField, describeAuditFilter } from './utils/describe-audit-filter.util';
import {
    userActionActorLabel,
    userActionLabel,
    userActionParentName,
    userActionTargetName,
    UserActionTone,
    userActionTone,
    userActionTypeLabel,
} from './utils/describe-user-action.util';
import {
    isMovedToRecycleBin,
    PageAccess,
    userActionParentUrl,
    userActionTargetUrl,
} from './utils/user-action-links.util';

const SEARCH_DEBOUNCE_MS = 400;
// the same side panel width as the Sessions tab, so switching tabs keeps it
const PANEL_WIDTH_KEY = 'audit-side-panel';
const PANEL_WIDTH_OPTIONS = { defaultWidth: 480, minWidth: 360, maxWidth: 960 } satisfies SidebarWidthOptions;
// shortcut: one page of the backend's largest size, so members past 200 are not offered; page through or
// search instead once an org outgrows it
const MEMBERS_PAGE_SIZE = 200;

function memberLabel({ display_name, email }: AdminMembershipUser): string {
    return display_name ? `${display_name} (${email})` : email;
}

// read after a link's visible text, so its accessible name starts with what it shows
const NEW_TAB_HINT = '(opens in a new tab)';
const RECYCLE_BIN_HINT = `in the recycle bin ${NEW_TAB_HINT}`;

function byLabel(options: AuditEnumOption[]): AuditEnumOption[] {
    return [...options].sort((left, right) => left.label.localeCompare(right.label));
}

interface UserActionColumn {
    label: string;
    defaultWidth: number;
}

// the same resizable column approach as the Sessions tab: the last column absorbs any spare width
const USER_ACTION_COLUMNS: UserActionColumn[] = [
    { label: 'ID', defaultWidth: 100 },
    { label: 'Date', defaultWidth: 150 },
    { label: 'User', defaultWidth: 240 },
    { label: 'Action', defaultWidth: 140 },
    { label: 'Target Type', defaultWidth: 140 },
    { label: 'Target Name', defaultWidth: 240 },
    { label: 'Target ID', defaultWidth: 110 },
    { label: 'Target Parent', defaultWidth: 220 },
    { label: 'Parent ID', defaultWidth: 110 },
];

interface UserActionRow {
    event: AuditUserAction;
    actorLabel: string;
    actionLabel: string;
    actionTone: UserActionTone;
    targetType: string;
    targetName: string;
    parentName: string;
    parentType: string;
    // the page that opens the target or the parent, or null when none does or the viewer may not open it
    targetUrl: string | null;
    parentUrl: string | null;
    targetLinkHint: string;
    // plain text lines the action carries (e.g. a role's permission changes); empty for most actions
    details: string[];
    detailsId: string;
}

@Component({
    selector: 'app-audit-user-actions-browser',
    imports: [
        AppSvgIconComponent,
        ActionDropdownButtonComponent,
        AuditFilterChipsComponent,
        AuditFiltersPanelComponent,
        AuditHighlightComponent,
        UserDatePipe,
        HasPermissionDirective,
        MatTooltip,
        NgTemplateOutlet,
        NumberStepperComponent,
        ResizableSidebarDirective,
    ],
    providers: [{ provide: AUDIT_FIELD_CATALOG, useValue: USER_ACTION_FIELD_CATALOG }],
    templateUrl: './audit-user-actions-browser.component.html',
    // the toolbar, table, pager and side panel look the same as on the Sessions tab
    styleUrls: ['./audit-sessions-browser.component.scss', './audit-user-actions-browser.component.scss'],
})
export class AuditUserActionsBrowserComponent implements OnInit {
    protected readonly isLoading = signal(false);
    protected readonly loadError = signal(false);
    protected readonly loadErrorMessage = signal<string | null>(null);
    protected readonly isPartial = signal(false);
    // The table's own control changes it for this visit only; the next visit opens with the preference again.
    protected readonly pageSize = signal(inject(ListPreferencesService).pageSize() ?? AUDIT_TABLE_DEFAULT_PAGE_SIZE);
    protected readonly isFiltersPanelOpen = signal(false);
    protected readonly draftFilter = signal<AuditFilterState>(EMPTY_AUDIT_FILTER);
    protected readonly exportingFormat = signal<ExportFormat | null>(null);
    // the org's flows and members and the recorded target types the Flow, User and Target type filters pick from
    protected readonly lookupOptions = signal<AuditLookupOptions>({});
    protected readonly areColumnsExpanded = signal(false);
    protected readonly resizableColumns = new AuditResizableColumns(
        USER_ACTION_COLUMNS.map((column) => column.defaultWidth)
    );
    // the actions whose details are shown under their row, by id
    protected readonly expandedActionIds = signal<ReadonlySet<string>>(new Set());
    private readonly events = signal<AuditUserAction[]>([]);
    private readonly cursorStack = signal<(string | null)[]>([null]);
    private readonly nextCursor = signal<string | null>(null);
    private readonly appliedFilter = signal<AuditFilterState>(EMPTY_AUDIT_FILTER);

    protected readonly rows = computed<UserActionRow[]>(() => {
        // what the linked pages' route guards check
        const access: PageAccess = {
            permissions: this.permissionsService,
            isChatEnabled: this.configService.isChatEnabled,
            isRealtimeEnabled: this.configService.isRealtimeEnabled,
        };
        return this.events().map((event) => ({
            event,
            actorLabel: userActionActorLabel(event),
            actionLabel: userActionLabel(event.action),
            actionTone: userActionTone(event.action),
            targetType: userActionTypeLabel(event.target_type),
            targetName: userActionTargetName(event),
            parentName: userActionParentName(event),
            parentType: userActionTypeLabel(event.parent_type),
            targetUrl: userActionTargetUrl(event, access),
            parentUrl: userActionParentUrl(event, access),
            targetLinkHint: isMovedToRecycleBin(event) ? RECYCLE_BIN_HINT : NEW_TAB_HINT,
            details: event.details ?? [],
            detailsId: `audit-action-details-${event.id}`,
        }));
    });
    protected readonly appliedChips = computed(() =>
        describeAuditFilter(this.appliedFilter(), this.catalog, this.lookupOptions(), this.displayZone())
    );
    protected readonly appliedSearchText = computed(() => this.appliedFilter().searchText);
    protected readonly highlightTerm = computed(() => this.appliedSearchText().trim());
    protected readonly queryError = computed(() =>
        this.appliedFilter().mode === 'query' ? this.loadErrorMessage() : null
    );
    protected readonly canGoNewer = computed(() => this.cursorStack().length > 1);
    protected readonly canGoOlder = computed(() => this.nextCursor() !== null);
    protected readonly exportLabel = computed(() => {
        const format = this.exportingFormat();
        return format ? `Generating ${format.toUpperCase()}...` : 'Export';
    });

    protected readonly columns = USER_ACTION_COLUMNS;
    protected readonly newTabHint = NEW_TAB_HINT;
    protected readonly timeZoneLabel = computed(() => buildTimeZoneLabel(this.displayZone()));
    protected readonly exportItems: ActionDropdownItem[] = [
        { label: 'Export as JSON', value: 'json' },
        { label: 'Export as CSV', value: 'csv' },
    ];
    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
    protected readonly minPageSize = MIN_TABLE_PAGE_SIZE;
    protected readonly maxPageSize = MAX_TABLE_PAGE_SIZE;
    protected readonly pageSizeStep = TABLE_PAGE_SIZE_STEP;
    protected readonly panelWidthKey = PANEL_WIDTH_KEY;
    protected readonly panelWidthOptions = PANEL_WIDTH_OPTIONS;
    protected readonly panelWidth = inject(SidebarWidthService).getWidth(PANEL_WIDTH_KEY, PANEL_WIDTH_OPTIONS);

    private readonly catalog = inject(AUDIT_FIELD_CATALOG);
    private readonly auditApiService = inject(AuditApiService);
    private readonly presetsApiService = inject(AuditPresetsApiService);
    private readonly listPreferences = inject(ListPreferencesService);
    private readonly flowsApiService = inject(FlowsApiService);
    private readonly membershipsService = inject(MembershipsService);
    private readonly activeOrgId = inject(ActiveOrgService).activeOrgId();
    private readonly toastService = inject(ToastService);
    private readonly displayZone = inject(UserPreferencesService).displayZone;
    private readonly permissionsService = inject(PermissionsService);
    private readonly configService = inject(ConfigService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly searchInput = new Subject<string>();
    private searchSubscription: Subscription | null = null;

    public ngOnInit(): void {
        this.loadFirstPage();
        this.loadFlows();
        this.loadMembers();
        this.loadTargetTypes();
        this.searchInput
            .pipe(debounceTime(SEARCH_DEBOUNCE_MS), takeUntilDestroyed(this.destroyRef))
            .subscribe((text) => this.applySearch(text));
    }

    protected toggleDetails(actionId: string): void {
        this.expandedActionIds.update((expanded) => {
            const next = new Set(expanded);
            if (!next.delete(actionId)) next.add(actionId);
            return next;
        });
    }

    protected onSearchInput(text: string): void {
        this.searchInput.next(text);
    }

    protected applySearch(text: string): void {
        if (text.trim() === this.appliedFilter().searchText.trim()) {
            return;
        }
        const searchText = text.trim() === '' ? '' : text;
        this.draftFilter.update((state) => ({ ...state, searchText }));
        this.runFilter({ ...this.appliedFilter(), searchText });
    }

    // the stepper emits on every keystroke, so a half-typed or out-of-range number is ignored until it is valid
    protected setPageSize(size: number | null): void {
        if (size === null || size < MIN_TABLE_PAGE_SIZE || size > MAX_TABLE_PAGE_SIZE || size === this.pageSize()) {
            return;
        }
        this.pageSize.set(size);
        this.reloadFromFirstPage();
    }

    protected goToFirstPage(): void {
        if (this.canGoNewer()) {
            this.reloadFromFirstPage();
        }
    }

    protected goToNewerPage(): void {
        if (this.canGoNewer()) {
            this.cursorStack.update((stack) => stack.slice(0, -1));
            this.loadActions();
        }
    }

    protected goToOlderPage(): void {
        const cursor = this.nextCursor();
        if (cursor !== null) {
            this.cursorStack.update((stack) => [...stack, cursor]);
            this.loadActions();
        }
    }

    protected toggleFiltersPanel(): void {
        this.isFiltersPanelOpen.update((isOpen) => !isOpen);
    }

    protected closeFiltersPanel(): void {
        this.draftFilter.set(this.appliedFilter());
        this.isFiltersPanelOpen.set(false);
    }

    protected applyFilters(state: AuditFilterState = this.draftFilter()): void {
        this.draftFilter.set(state);
        this.isFiltersPanelOpen.set(false);
        this.runFilter(state);
    }

    protected removeFilter(key: string): void {
        const next = clearAuditFilterField(this.appliedFilter(), key);
        this.draftFilter.set(next);
        this.runFilter(next);
    }

    protected clearFilters(): void {
        this.draftFilter.set(EMPTY_AUDIT_FILTER);
        this.runFilter(EMPTY_AUDIT_FILTER);
    }

    protected exportFiltered(format: ExportFormat): void {
        const { filters, query } = compileAuditFilter(this.appliedFilter(), this.catalog);
        this.exportingFormat.set(format);

        // The file writes its dates in the display timezone, so it shows the same times as this table.
        this.auditApiService
            .downloadExport('user_actions', { format, filters, query, time_zone: this.displayZone() })
            .pipe(
                finalize(() => this.exportingFormat.set(null)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (response) => {
                    if (response.body) {
                        downloadBlob(response.body, `audit_user_actions_export_${Date.now()}.${format}`);
                    }
                },
                error: (error: HttpErrorResponse) =>
                    this.toastService.error(extractServerMessage(error) ?? 'Failed to export user actions'),
            });
    }

    protected onExportItemSelected(item: ActionDropdownItem): void {
        this.exportFiltered(item.value as ExportFormat);
    }

    private loadFlows(): void {
        this.flowsApiService
            .getGraphsLight()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (flows) =>
                    this.setLookupOptions(
                        'flows',
                        flows.map((flow) => ({ value: String(flow.id), label: flow.name }))
                    ),
                error: () => this.setLookupOptions('flows', []),
            });
    }

    // The members list is an admin endpoint gated by Members read; without it the list is empty and the
    // query language still finds a user by email.
    private loadMembers(): void {
        if (this.activeOrgId === null) {
            return;
        }
        this.membershipsService
            .list({ org_ids: [this.activeOrgId], page_size: MEMBERS_PAGE_SIZE })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (page) =>
                    this.setLookupOptions(
                        'members',
                        page.results.map(({ user }) => ({ value: String(user.id), label: memberLabel(user) }))
                    ),
                error: () => this.setLookupOptions('members', []),
            });
    }

    // labelled as the table shows them, while each option keeps the raw value the auditor matches
    private loadTargetTypes(): void {
        this.auditApiService
            .getFieldValues('user_actions', 'target_type')
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: ({ values }) =>
                    this.setLookupOptions(
                        'targetTypes',
                        values.map((value) => ({ value, label: userActionTypeLabel(value) }))
                    ),
                error: () => this.setLookupOptions('targetTypes', []),
            });
    }

    private setLookupOptions(source: AuditLookupSource, options: AuditEnumOption[]): void {
        this.lookupOptions.update((current) => ({ ...current, [source]: byLabel(options) }));
    }

    // The page always opens with no filter, so it opens with the user's default preset, as if they picked it in the
    // presets panel. A preset that is gone (deleted, unshared) or a failed lookup leaves the filter empty.
    private loadFirstPage(): void {
        const presetId = this.listPreferences.defaultPresetId('audit_user_actions');
        if (presetId === null) {
            this.loadActions();
            return;
        }
        this.isLoading.set(true);
        loadAuditPresetState(this.presetsApiService, this.catalog, presetId)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((state) => {
                // A filter the user applied meanwhile has loaded its own page and is kept.
                if (this.appliedChips().length > 0) return;
                if (state === null) {
                    this.loadActions();
                    return;
                }
                this.draftFilter.set(state);
                this.runFilter(state);
            });
    }

    private runFilter(state: AuditFilterState): void {
        this.appliedFilter.set(state);
        this.reloadFromFirstPage();
    }

    private reloadFromFirstPage(): void {
        this.cursorStack.set([null]);
        this.loadActions();
    }

    private loadActions(): void {
        this.searchSubscription?.unsubscribe();
        const stack = this.cursorStack();
        const { filters, query } = compileAuditFilter(this.appliedFilter(), this.catalog);
        this.isLoading.set(true);
        this.loadError.set(false);
        this.loadErrorMessage.set(null);

        this.searchSubscription = this.auditApiService
            .search<UserActionSearchRequest, UserActionSearchResponse>('user_actions', {
                filters,
                query,
                cursor: stack[stack.length - 1],
                size: this.pageSize(),
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (response) => {
                    this.events.set(response.items);
                    this.nextCursor.set(response.next_cursor);
                    this.isPartial.set(response.partial);
                    this.isLoading.set(false);
                },
                error: (error: HttpErrorResponse) => {
                    this.loadErrorMessage.set(error.status === 400 ? extractServerMessage(error) : null);
                    this.events.set([]);
                    this.nextCursor.set(null);
                    this.isPartial.set(false);
                    this.loadError.set(true);
                    this.isLoading.set(false);
                },
            });
    }
}
