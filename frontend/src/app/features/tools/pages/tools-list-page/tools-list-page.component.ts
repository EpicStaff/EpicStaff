import { OverlayModule } from '@angular/cdk/overlay';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    HostListener,
    inject,
    Injector,
    OnDestroy,
    OnInit,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import {
    AppSvgIconComponent,
    ButtonComponent,
    LabelSidebarComponent,
    SearchComponent,
    TabButtonComponent,
    ToggleSwitchComponent,
} from '@shared/components';
import {
    HasPermissionDirective,
    HideInlineSubtitleOnOverflowDirective,
    ResizableSidebarDirective,
} from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { LABELS_STORE, SidebarWidthOptions, SidebarWidthService } from '@shared/services';
import { canOnEntity, selectionDenialReason } from '@shared/utils';
import { of } from 'rxjs';
import { catchError, filter } from 'rxjs/operators';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ListPreferencesService } from '../../../../services/list-preferences.service';
import { ListSortMemoryService } from '../../../../services/list-sort-memory.service';
import { isUsableCondition } from '../../../audit/models/audit-filter.models';
import { CREATE_TOOL_TOUR_ANCHORS } from '../../../create-tool-tour/create-tool-tour-anchors';
import { EMPTY_TOOLS_FILTER, ToolSortOrder } from '../../models/tool-filter.model';
import { ToolFilterPresetsApiService } from '../../services/tool-filter-presets-api.service';
import { ToolsLabelsStorageService } from '../../services/tools-labels-storage.service';
import { ToolsSearchService } from '../../services/tools-search.service';
import { ToolsViewStorageService } from '../../services/tools-view-storage.service';
import { restorePresetState } from '../../utils/tool-filter-preset-body.util';
import {
    ToolsBulkAction,
    ToolsBulkActionsMenuComponent,
} from './components/tools-bulk-actions-menu/tools-bulk-actions-menu.component';
import { ToolsFilterSidebarComponent } from './components/tools-filter-sidebar/tools-filter-sidebar.component';
import { TOOLS_SORT_MENU_ITEMS, ToolsSortMenuComponent } from './components/tools-sort-menu/tools-sort-menu.component';

const FILTER_PANEL_WIDTH_KEY = 'tools-filter-panel';
const FILTER_PANEL_WIDTH_OPTIONS = { defaultWidth: 360, minWidth: 280, maxWidth: 640 } satisfies SidebarWidthOptions;

@Component({
    selector: 'app-tools-list-page',
    imports: [
        RouterOutlet,
        RouterLink,
        RouterLinkActive,
        TabButtonComponent,
        ButtonComponent,
        FormsModule,
        AppSvgIconComponent,
        HideInlineSubtitleOnOverflowDirective,
        MatTooltipModule,
        HasPermissionDirective,
        OverlayModule,
        LabelSidebarComponent,
        ToolsFilterSidebarComponent,
        ToolsSortMenuComponent,
        ResizableSidebarDirective,
        ToolsBulkActionsMenuComponent,
        ToggleSwitchComponent,
        SearchComponent,
    ],
    templateUrl: './tools-list-page.component.html',
    styleUrls: ['./tools-list-page.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    providers: [{ provide: LABELS_STORE, useExisting: ToolsLabelsStorageService }],
})
export class ToolsListPageComponent implements OnDestroy, OnInit {
    public tabs = [
        { label: 'Custom', link: 'custom' },
        { label: 'MCP', link: 'mcp' },
    ];

    public searchTerm: string = '';

    public showSidebar = signal<boolean>(true);
    public showFilterSidebar = signal<boolean>(false);
    public sortMenuOpen = signal<boolean>(false);
    public bulkMenuOpen = signal<boolean>(false);

    protected readonly filterPanelWidthKey = FILTER_PANEL_WIDTH_KEY;
    protected readonly filterPanelWidthOptions = FILTER_PANEL_WIDTH_OPTIONS;
    protected readonly filterPanelWidth = inject(SidebarWidthService).getWidth(
        FILTER_PANEL_WIDTH_KEY,
        FILTER_PANEL_WIDTH_OPTIONS
    );

    /** Tracks the active tab (Custom / MCP). Drives Source-filter visibility. */
    private readonly _currentTab = signal<'custom' | 'mcp' | null>(null);
    public readonly showSourceFilter = computed<boolean>(() => this._currentTab() === 'custom');

    /** Sort orders surfaced by the Sort dropdown (vs filter-side `used_in_*`). */
    private readonly sortDropdownOrders: readonly ToolSortOrder[] = TOOLS_SORT_MENU_ITEMS.map((i) => i.value);
    private readonly rememberedSortOrders: readonly ToolSortOrder[] = ['default', ...this.sortDropdownOrders];

    private readonly bulkTriggerButton = viewChild.required<ElementRef<HTMLButtonElement>>('bulkTriggerButton');
    private readonly filterToggle = viewChild.required<ElementRef<HTMLButtonElement>>('filterToggle');
    private readonly filterSidebar = viewChild(ToolsFilterSidebarComponent);
    private readonly injector = inject(Injector);

    private readonly isMouseOnBulkButton = signal<boolean>(false);
    private readonly isMouseOnBulkMenu = signal<boolean>(false);
    private readonly isBulkLabelsOpen = signal<boolean>(false);
    private bulkCloseTimeout: ReturnType<typeof setTimeout> | null = null;

    private readonly permissionService = inject(PermissionsService);
    private readonly router = inject(Router);
    private readonly destroyRef = inject(DestroyRef);
    private readonly toolsSearchService = inject(ToolsSearchService);
    private readonly labelsStorage = inject(ToolsLabelsStorageService);
    private readonly listSortMemory = inject(ListSortMemoryService);
    private readonly listPreferences = inject(ListPreferencesService);
    private readonly toolFilterPresetsApi = inject(ToolFilterPresetsApiService);
    public readonly viewState = inject(ToolsViewStorageService);

    private readonly noSelectionActions: ToolsBulkAction[] = [
        {
            label: 'Select all',
            kind: 'select-all',
            isPermitted: true,
        },
        {
            label: 'Delete All Unused',
            kind: 'delete-unused',
            isPermitted: this.permissionService.can(ResourceCode.Tools, ActionCode.Delete),
        },
    ];

    // "Add Label" is rendered by the bulk-actions-menu itself (label-dropdown trigger),
    // not as a plain action here.
    private readonly selectionActions = computed<ToolsBulkAction[]>(() => [
        {
            label: 'Select all',
            kind: 'select-all',
            isPermitted: true,
        },
        {
            label: 'Make favorite',
            kind: 'favorite',
            isPermitted: true,
        },
        {
            label: 'Duplicate',
            kind: 'duplicate',
            isPermitted: this.permissionService.can(ResourceCode.Tools, ActionCode.Create),
        },
        // Offered when the user may do it on every selected tool.
        {
            label: 'Export selected',
            kind: 'export-selected',
            isPermitted: this.selectionAllows(ActionCode.Export),
        },
        {
            label: 'Delete All Selected',
            kind: 'delete-selected',
            isPermitted: this.selectionAllows(ActionCode.Delete),
        },
    ]);

    public readonly hasSelection = this.viewState.hasSelection;
    /** Labels are part of each tool: managing them needs Edit on every selected tool. */
    public readonly canUpdateSelectedTools = computed(() => this.selectionAllows(ActionCode.Update));

    public readonly bulkActions = computed<ToolsBulkAction[]>(() =>
        this.hasSelection() ? this.selectionActions() : this.noSelectionActions
    );

    /**
     * Labels applied to *every* currently selected tool. Rendered as fully
     * checked in the bulk "Manage Labels" dropdown.
     */
    public readonly commonSelectedLabelIds = computed<number[]>(() => {
        const rows = this.viewState.selectedToolsMeta();
        if (rows.length === 0) return [];
        const iter = rows.map((r) => new Set<number>(r.labels));
        const intersection = new Set<number>(iter[0]);
        for (let i = 1; i < iter.length; i++) {
            for (const id of intersection) if (!iter[i].has(id)) intersection.delete(id);
        }
        return [...intersection];
    });

    /**
     * Labels applied to some (but not all) selected tools. Rendered as
     * indeterminate in the bulk "Manage Labels" dropdown.
     */
    public readonly partialSelectedLabelIds = computed<number[]>(() => {
        const rows = this.viewState.selectedToolsMeta();
        if (rows.length === 0) return [];
        const union = new Set<number>();
        for (const r of rows) for (const id of r.labels) union.add(id);
        const common = new Set<number>(this.commonSelectedLabelIds());
        return [...union].filter((id) => !common.has(id));
    });

    public readonly activeSort = computed<ToolSortOrder>(() => {
        const order = this.viewState.filter().sortOrder;
        return this.sortDropdownOrders.includes(order) ? order : 'default';
    });

    public readonly sortTriggerLabel = computed<string>(() => {
        const order = this.activeSort();
        if (order === 'default') return 'Sort';
        return TOOLS_SORT_MENU_ITEMS.find((i) => i.value === order)?.label ?? 'Sort';
    });

    public readonly includeExcludeIsSet = computed<boolean>(() => {
        const f = this.viewState.filter();
        return f.includedToolIds !== null || f.includedLabelIds !== null;
    });
    public readonly customFilterIsSet = computed<boolean>(() =>
        this.viewState.filter().customConditions.some((group) => group.conditions.some((c) => isUsableCondition(c)))
    );

    public readonly activeFilterCount = computed<number>(() => {
        const f = this.viewState.filter();
        let n = 0;
        if (f.showFavoriteOnly || f.showNotFavoriteOnly) n++;
        if (this.showSourceFilter() && f.sourceBuiltIn !== f.sourceCustom) n++;
        if (f.usageBuckets.length > 0 || f.unusedOnly) n++;
        if (this.includeExcludeIsSet()) n++;
        if (this.customFilterIsSet()) n++;
        return n;
    });

    public readonly activeLabelFilterDisplay = computed(() => {
        const filter = this.labelsStorage.activeLabelFilter();
        if (filter === 'all') return 'all';
        if (filter === 'unlabeled') return 'Unlabeled';
        const label = this.labelsStorage.labels().find((l) => l.id === filter);
        return label && label.parent ? label.full_path : label?.name;
    });

    public ngOnInit(): void {
        // Seed and track the active tab (Custom <-> MCP).
        this._currentTab.set(this.readTabFromUrl());
        this.router.events
            .pipe(
                filter((e): e is NavigationEnd => e instanceof NavigationEnd),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => {
                const nextTab = this.readTabFromUrl();
                if (nextTab !== this._currentTab()) {
                    this.viewState.setSelectMode(false);
                    this.viewState.clearSelection();
                    this._currentTab.set(nextTab);
                }
            });
        const rememberedSort = this.listSortMemory.read('tools', this.rememberedSortOrders);
        if (rememberedSort !== null) this.viewState.patchFilter({ sortOrder: rememberedSort });
        if (!this.hasFilter()) this.applyDefaultPreset();
    }

    public ngOnDestroy(): void {
        this.cancelBulkCloseTimeout();
        this.toolsSearchService.clearSearch();
        this.viewState.setSelectMode(false);
        this.viewState.clearSelection();
        this.viewState.resetFilter();
    }

    private hasFilter(): boolean {
        return this.activeFilterCount() > 0 || this.searchTerm !== '';
    }

    /**
     * Applies the filter of the user's default preset as a pick in the presets panel does, but keeps the sort in effect
     * when the response lands (remembered, or picked meanwhile): the sort the user chose always wins. A preset that is
     * gone (deleted) or a failed lookup changes nothing, and neither does a response that lands after the user set a
     * filter.
     */
    private applyDefaultPreset(): void {
        const presetId = this.listPreferences.defaultPresetId('tools');
        if (presetId === null) return;
        this.toolFilterPresetsApi
            .getPresets()
            .pipe(
                catchError(() => of([])),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((presets) => {
                const preset = presets.find((candidate) => candidate.id === presetId);
                if (preset === undefined || this.hasFilter()) return;
                this.viewState.patchFilter({
                    ...restorePresetState(preset.filter_body),
                    sortOrder: this.viewState.filter().sortOrder,
                });
            });
    }

    private readTabFromUrl(): 'custom' | 'mcp' | null {
        const url = this.router.url;
        if (url.includes('/mcp')) return 'mcp';
        if (url.includes('/custom')) return 'custom';
        return null;
    }

    public onSearchTermChange(term: string): void {
        this.searchTerm = term;
        this.toolsSearchService.setSearchTerm(term);
    }

    public clearSearch(): void {
        this.searchTerm = '';
        this.toolsSearchService.clearSearch();
    }

    public toggleSidebar(): void {
        this.showSidebar.update((v) => !v);
    }

    public selectAllLabels(): void {
        this.labelsStorage.setActiveLabelFilter('all');
    }

    public toggleFilterSidebar(): void {
        const opening = !this.showFilterSidebar();
        this.showFilterSidebar.set(opening);
        // The panel comes after the page content, so without this Tab would walk the whole list to reach it.
        if (opening) afterNextRender(() => this.filterSidebar()?.focus(), { injector: this.injector });
    }

    public closeFilterSidebar(): void {
        this.showFilterSidebar.set(false);
        this.filterToggle().nativeElement.focus();
    }

    /** Escape inside the filter panel closes only the panel; page-level Escape handlers never see it. */
    public closeFilterSidebarOnEscape(event: Event): void {
        event.stopPropagation();
        this.closeFilterSidebar();
    }

    public toggleSortMenu(): void {
        this.sortMenuOpen.update((v) => !v);
    }

    public closeSortMenu(): void {
        this.sortMenuOpen.set(false);
    }

    public onSortMenuAction(sort: ToolSortOrder): void {
        this.closeSortMenu();
        // Re-selecting the active sort toggles back to default.
        const next = this.viewState.filter().sortOrder === sort ? 'default' : sort;
        this.listSortMemory.write('tools', next);
        this.viewState.patchFilter({ sortOrder: next });
    }

    /** Clears filter-side state only; sort-dropdown selections
     *  (name/most used/unused first/last modified) are preserved. */
    public clearAllFilters(event?: MouseEvent): void {
        // Prevent this from also opening the Filter dropdown when the X is
        // nested inside the trigger button.
        event?.stopPropagation();
        this.viewState.patchFilter({
            showFavoriteOnly: EMPTY_TOOLS_FILTER.showFavoriteOnly,
            showNotFavoriteOnly: EMPTY_TOOLS_FILTER.showNotFavoriteOnly,
            sourceBuiltIn: EMPTY_TOOLS_FILTER.sourceBuiltIn,
            sourceCustom: EMPTY_TOOLS_FILTER.sourceCustom,
            usageBuckets: EMPTY_TOOLS_FILTER.usageBuckets,
            unusedOnly: EMPTY_TOOLS_FILTER.unusedOnly,
            includedToolIds: EMPTY_TOOLS_FILTER.includedToolIds,
            includedLabelIds: EMPTY_TOOLS_FILTER.includedLabelIds,
            customConditions: EMPTY_TOOLS_FILTER.customConditions,
        });
    }

    /** Clears the tool selection when the user clicks anywhere on the page
     *  that isn't a tool card or one of the explicitly whitelisted controls
     *  (marked with `data-selection-safe`). CDK overlays live outside this
     *  root so their clicks never reach this handler. */
    public onPageClick(event: MouseEvent): void {
        if (this.viewState.selectedCount() === 0) return;
        const target = event.target as HTMLElement | null;
        if (target?.closest('[data-selection-safe]')) return;
        this.viewState.clearSelection();
    }

    @HostListener('document:keydown.escape', ['$event'])
    public onEscape(event: Event): void {
        // An open menu already handled this Escape (CDK overlays preventDefault it); it must not also clear the selection.
        if (event.defaultPrevented || this.viewState.selectedCount() === 0) return;
        this.viewState.clearSelection();
    }

    public toggleBulkMenu(): void {
        const next = !this.bulkMenuOpen();
        this.bulkMenuOpen.set(next);
        if (next) {
            this.cancelBulkCloseTimeout();
            this.isMouseOnBulkButton.set(true);
            this.isMouseOnBulkMenu.set(false);
        }
    }

    public closeBulkMenu(): void {
        this.cancelBulkCloseTimeout();
        this.bulkMenuOpen.set(false);
        this.isMouseOnBulkButton.set(false);
        this.isMouseOnBulkMenu.set(false);
    }

    public onBulkButtonEnter(): void {
        this.isMouseOnBulkButton.set(true);
        this.cancelBulkCloseTimeout();
    }

    public onBulkButtonLeave(): void {
        this.isMouseOnBulkButton.set(false);
        this.scheduleBulkClose();
    }

    public onBulkMenuEnter(): void {
        this.isMouseOnBulkMenu.set(true);
        this.cancelBulkCloseTimeout();
    }

    public onBulkMenuLeave(): void {
        this.isMouseOnBulkMenu.set(false);
        this.scheduleBulkClose();
    }

    public onBulkOverlayOutsideClick(): void {
        if (this.isBulkLabelsOpen()) return;
        this.closeBulkMenu();
    }

    public onBulkLabelsOpenChange(open: boolean): void {
        this.isBulkLabelsOpen.set(open);
        if (open) {
            this.cancelBulkCloseTimeout();
        } else {
            this.scheduleBulkClose();
        }
    }

    private scheduleBulkClose(): void {
        if (this.isBulkLabelsOpen()) return;
        if (this.bulkMenuOpen() && !this.isMouseOnBulkButton() && !this.isMouseOnBulkMenu()) {
            this.bulkCloseTimeout = setTimeout(() => {
                if (
                    !this.isBulkLabelsOpen() &&
                    this.bulkMenuOpen() &&
                    !this.isMouseOnBulkButton() &&
                    !this.isMouseOnBulkMenu()
                ) {
                    this.closeBulkMenu();
                }
            }, 100);
        }
    }

    private cancelBulkCloseTimeout(): void {
        if (this.bulkCloseTimeout) {
            clearTimeout(this.bulkCloseTimeout);
            this.bulkCloseTimeout = null;
        }
    }

    public onBulkAction(action: ToolsBulkAction): void {
        // Off the menu item first: a dialog the action opens returns the focus to what had it, and the item goes away.
        this.bulkTriggerButton().nativeElement.focus();
        this.closeBulkMenu();
        this.viewState.dispatch({ kind: action.kind });
    }

    public onBulkLabelsApplied(change: { addLabelIds: number[]; removeLabelIds: number[] }): void {
        this.closeBulkMenu();
        if (change.addLabelIds.length === 0 && change.removeLabelIds.length === 0) return;
        this.viewState.dispatch({
            kind: 'manage-labels',
            addLabelIds: change.addLabelIds,
            removeLabelIds: change.removeLabelIds,
        });
    }

    public onCreateToolClick(): void {
        this.viewState.dispatch({ kind: 'open-create' });
    }

    public onImportClick(): void {
        this.viewState.dispatch({ kind: 'open-import' });
    }

    public onExportClick(): void {
        this.viewState.setSelectMode(true);
    }

    public cancelExport(): void {
        this.viewState.setSelectMode(false);
    }

    public confirmExport(): void {
        if (this.viewState.selectedCount() === 0) return;
        this.viewState.dispatch({ kind: 'export-selected' });
        this.viewState.setSelectMode(false);
    }

    public toggleSelectAllTools(): void {
        this.viewState.toggleSelectAllVisible();
    }

    /** Whether the user may do `action` on every selected tool; false with nothing selected. */
    protected selectionAllows(action: ActionCode): boolean {
        const selected = this.viewState.selectedToolsMeta();
        return (
            selected.length > 0 &&
            selected.every((tool) => canOnEntity(tool, action, this.permissionService, ResourceCode.Tools))
        );
    }

    /** Why "Export" is off: the selected tools the user may not export; null when none. */
    protected exportDenialReason(): string | null {
        return selectionDenialReason(
            this.viewState.selectedToolsMeta(),
            (tool) => canOnEntity(tool, ActionCode.Export, this.permissionService, ResourceCode.Tools),
            'export'
        );
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
    protected readonly createToolTourAnchors = CREATE_TOOL_TOUR_ANCHORS;
}
