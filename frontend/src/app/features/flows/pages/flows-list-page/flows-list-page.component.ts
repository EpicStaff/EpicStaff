import { Dialog } from '@angular/cdk/dialog';
import { OverlayModule } from '@angular/cdk/overlay';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    ChangeDetectorRef,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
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
import { ActivatedRoute, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import {
    AppSvgIconComponent,
    BulkSelectDropdownComponent,
    ButtonComponent,
    dialogShellConfig,
    LabelSidebarComponent,
    largeDialogShellConfig,
    SearchComponent,
    SidebarSlideComponent,
    SidebarToggleButtonComponent,
    TabButtonComponent,
} from '@shared/components';
import {
    CollapseOnOverflowDirective,
    HasPermissionDirective,
    HideInlineSubtitleOnOverflowDirective,
    ResizableSidebarDirective,
    TooltipWhenCollapsedDirective,
} from '@shared/directives';
import { ActionCode, LabelTreeNode, ResourceCode } from '@shared/models';
import {
    BulkDeleteService,
    ImportedEntityStoragesService,
    LABELS_STORE,
    SidebarWidthOptions,
    SidebarWidthService,
    SkippedImportToastService,
} from '@shared/services';
import {
    buildPreviewImportResult,
    canOnEntity,
    enrichImportResult,
    escapeHtml,
    exportEnvelopeFile,
    ExportFileFormat,
    ImportFileData,
    JsonObject,
    LEGACY_CREWAI_NODE_TYPES,
    pluralize,
    readExportEnvelope,
    selectionDenialReason,
} from '@shared/utils';
import { EMPTY, from, Observable, of, Subject } from 'rxjs';
import {
    catchError,
    debounceTime,
    distinctUntilChanged,
    filter,
    finalize,
    map,
    switchMap,
    take,
    tap,
} from 'rxjs/operators';

import { ImportFlowRequestOptions, ImportResult } from '../../../../core/models/import-result.model';
import {
    importSecretsReport,
    importSecretsWarning,
    SECRETS_WARNING_DURATION_MS,
} from '../../../../core/models/import-secrets-report.util';
import {
    FlowNodesByFile,
    hasReviewableItems,
    ImportReviewDialogCloseResult,
    ImportReviewDialogData,
    InspectedImport,
    InspectedSecrets,
    inspectedSecrets,
    ReviewItem,
    toFileNodeId,
} from '../../../../core/models/review-item.model';
import { ImportExportService } from '../../../../core/services/import-export.service';
import {
    describeTransferError,
    IMPORT_WITHOUT_SUMMARY_MESSAGE,
    TransferJobsService,
} from '../../../../core/services/transfer-jobs.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ListPreferencesService } from '../../../../services/list-preferences.service';
import { ListSortMemoryService } from '../../../../services/list-sort-memory.service';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { isUsableCondition } from '../../../audit/models/audit-filter.models';
import { CREATE_FLOW_TOUR_ANCHORS } from '../../../create-flow-tour/create-flow-tour-anchors';
import { CreateFlowDialogComponent } from '../../components/create-flow-dialog/create-flow-dialog.component';
import { ImportFlowOptionsPopoverComponent } from '../../components/import-flow-options-popover/import-flow-options-popover.component';
import { ImportResultDialogComponent } from '../../components/import-result-dialog/import-result-dialog.component';
import { ImportReviewDialogComponent } from '../../components/import-review-dialog/import-review-dialog.component';
import { EMPTY_FLOWS_FILTER, FlowsFilterState, FlowSortOrder } from '../../models/flow-filter.model';
import { GraphDto } from '../../models/graph.model';
import { FlowCopyImportFacadeService } from '../../services/flow-copy-import-facade.service';
import { FlowFilterPresetsApiService } from '../../services/flow-filter-presets-api.service';
import { FlowsStorageService } from '../../services/flows-storage.service';
import { ImportFlowSettingsService } from '../../services/import-flow-settings.service';
import { LabelsStorageService } from '../../services/labels-storage.service';
import { restoreFlowPresetState } from '../../utils/flow-filter-preset-body.util';
import { parseFilterFromParams, serializeFilterToParams } from '../../utils/flow-filter-url.utils';
import { flowsBulkDeleteGroup } from '../../utils/flows-bulk-delete.util';
import { FlowsFilterSidebarComponent } from './components/flows-filter-sidebar/flows-filter-sidebar.component';
import { FLOWS_SORT_MENU_ITEMS, FlowsSortMenuComponent } from './components/flows-sort-menu/flows-sort-menu.component';

const FILTER_PANEL_WIDTH_KEY = 'flows-filter-panel';
const FLOW_FILE_UNREADABLE_MESSAGE = 'Failed to read the flow file. Please check the file and try again.';
const FLOW_IMPORT_FAILED_MESSAGE = 'Failed to import flow. Please check the file and try again.';
const FILTER_PANEL_WIDTH_OPTIONS = { defaultWidth: 360, minWidth: 280, maxWidth: 640 } satisfies SidebarWidthOptions;

@Component({
    templateUrl: './flows-list-page.component.html',
    styleUrls: ['./flows-list-page.component.scss'],
    imports: [
        RouterOutlet,
        RouterLink,
        RouterLinkActive,
        ButtonComponent,
        BulkSelectDropdownComponent,
        TabButtonComponent,
        FormsModule,
        AppSvgIconComponent,
        SidebarToggleButtonComponent,
        LabelSidebarComponent,
        SidebarSlideComponent,
        HideInlineSubtitleOnOverflowDirective,
        CollapseOnOverflowDirective,
        TooltipWhenCollapsedDirective,
        ImportFlowOptionsPopoverComponent,
        OverlayModule,
        HasPermissionDirective,
        MatTooltipModule,
        SearchComponent,
        FlowsFilterSidebarComponent,
        FlowsSortMenuComponent,
        ResizableSidebarDirective,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
    providers: [{ provide: LABELS_STORE, useExisting: LabelsStorageService }],
})
export class FlowsListPageComponent implements OnInit, OnDestroy {
    public tabs = [
        { label: 'My Flows', link: 'my' },
        { label: 'Templates', link: 'templates' },
    ];

    public searchTerm: string = '';
    private searchTerms = new Subject<string>();

    private dialog = inject(Dialog);
    private flowStorageService = inject(FlowsStorageService);
    private router = inject(Router);
    private activatedRoute = inject(ActivatedRoute);
    private cdr = inject(ChangeDetectorRef);
    private importExportService = inject(ImportExportService);
    private flowCopyImport = inject(FlowCopyImportFacadeService);
    private transferJobs = inject(TransferJobsService);
    private toastService = inject(ToastService);
    private labelsStorage = inject(LabelsStorageService);
    private importFlowSettings = inject(ImportFlowSettingsService);
    private destroyRef = inject(DestroyRef);
    private importedEntityStorages = inject(ImportedEntityStoragesService);
    private skippedImportToast = inject(SkippedImportToastService);
    private bulkDeleteService = inject(BulkDeleteService);
    private configService = inject(ConfigService);
    private recycleBinSettings = inject(RecycleBinSettingsService);
    private permissions = inject(PermissionsService);
    private readonly listSortMemory = inject(ListSortMemoryService);
    private readonly listPreferences = inject(ListPreferencesService);
    private readonly flowFilterPresetsApi = inject(FlowFilterPresetsApiService);
    private readonly permissionsService = inject(PermissionsService);

    public importOptionsOpen = signal(false);
    /**
     * From the pick of a file until a plain JSON import has finished, an archive's import has been accepted by the
     * server, either fails, or the review dialog opens with its own progress: Import is disabled meanwhile, so a
     * second click starts no second upload.
     */
    protected readonly isImporting = signal(false);
    protected readonly importLabel = computed(() => (this.isImporting() ? 'Importing…' : 'Import'));

    public selectMode = this.flowStorageService.selectMode;
    public selectedFlowIds = this.flowStorageService.selectedFlowIds;
    protected readonly exportSelectedLabel = computed(
        () => `Export ${pluralize(this.selectedFlowIds().length, 'flow', 'flows')}`
    );
    public isDeleting = this.flowStorageService.isDeleting;
    /** A bulk action is offered when the user may do it on every selected flow; the reason says why not. */
    protected readonly exportDenialReason = computed(() => this.selectionDenial(ActionCode.Export, 'export'));
    protected readonly deleteDenialReason = computed(() => this.selectionDenial(ActionCode.Delete, 'delete'));
    protected readonly canExportSelection = computed(
        () => this.selectedFlowIds().length > 0 && this.exportDenialReason() === null
    );
    protected readonly canDeleteSelection = computed(
        () => this.selectedFlowIds().length > 0 && this.deleteDenialReason() === null
    );

    public readonly filterState = this.flowStorageService.filter;

    // --- Filter sidebar & sort menu ---
    public showSidebar = signal<boolean>(true);
    public showFilterSidebar = signal<boolean>(false);
    public sortMenuOpen = signal<boolean>(false);

    protected readonly filterPanelWidthKey = FILTER_PANEL_WIDTH_KEY;
    protected readonly filterPanelWidthOptions = FILTER_PANEL_WIDTH_OPTIONS;
    protected readonly filterPanelWidth = inject(SidebarWidthService).getWidth(
        FILTER_PANEL_WIDTH_KEY,
        FILTER_PANEL_WIDTH_OPTIONS
    );

    private readonly filterToggle = viewChild.required<ElementRef<HTMLButtonElement>>('filterToggle');
    private readonly filterSidebar = viewChild(FlowsFilterSidebarComponent);
    private readonly injector = inject(Injector);

    private readonly sortDropdownOrders: readonly FlowSortOrder[] = FLOWS_SORT_MENU_ITEMS.map((i) => i.value);
    private readonly rememberedSortOrders: readonly FlowSortOrder[] = ['default', ...this.sortDropdownOrders];

    public readonly activeSort = computed<FlowSortOrder>(() => {
        const order = this.filterState().sortOrder;
        return this.sortDropdownOrders.includes(order) ? order : 'default';
    });

    public readonly sortTriggerLabel = computed<string>(() => {
        const order = this.activeSort();
        if (order === 'default') return 'Sort';
        return FLOWS_SORT_MENU_ITEMS.find((i) => i.value === order)?.label ?? 'Sort';
    });

    public readonly activeFilterCount = computed<number>(() => {
        const f = this.filterState();
        let n = 0;
        if (f.includedFlowIds !== null) n++;
        if (f.includedLabelIds !== null) n++;
        if (f.customConditions.some((group) => group.conditions.some((c) => isUsableCondition(c)))) n++;
        return n;
    });

    public readonly activeLabelFilterDisplay = computed(() => {
        const filter = this.labelsStorage.activeLabelFilter();
        if (filter === 'all') return 'all';
        if (filter === 'unlabeled') return 'Unlabeled';
        const label = this.labelsStorage.labels().find((l) => l.id === filter);
        return label && label.parent ? label.full_path : label?.name;
    });

    public toggleSidebar(): void {
        this.showSidebar.update((v) => !v);
    }

    public readonly deleteMessageForLabel = (label: LabelTreeNode): string => {
        return `Are you sure you want to delete <strong>${escapeHtml(label.name)}</strong> label? This will remove it from all flows and sublabels.`;
    };

    public readonly deleteCautionForLabel = (label: LabelTreeNode): string | undefined => {
        const flows = this.flowStorageService.flows();
        const sublabelCount = this.countAllDescendants(label);
        const sublabelIds = this.getAllDescendantIds(label);

        const directFlowCount = flows.filter((f) => (f.label_ids || []).includes(label.id)).length;
        const sublabelFlowCount =
            sublabelIds.length > 0
                ? flows.filter((f) => (f.label_ids || []).some((id) => sublabelIds.includes(id))).length
                : 0;

        if (directFlowCount === 0 && sublabelCount === 0) return undefined;

        const parts: string[] = [];
        if (directFlowCount > 0) {
            parts.push(`<strong>${directFlowCount} flow${directFlowCount !== 1 ? 's' : ''}</strong>`);
        }
        if (sublabelCount > 0) {
            const sublabelPart = `<strong>${sublabelCount} sublabel${sublabelCount !== 1 ? 's' : ''}</strong>`;
            if (sublabelFlowCount > 0) {
                parts.push(
                    `${sublabelPart} containing <strong>${sublabelFlowCount} flow${sublabelFlowCount !== 1 ? 's' : ''}</strong>`
                );
            } else {
                parts.push(sublabelPart);
            }
        }
        return `The label is used in ${parts.join(' and ')}.`;
    };

    public onLabelDeleted(): void {
        this.flowStorageService.getFlows(true).subscribe();
    }

    private countAllDescendants(node: LabelTreeNode): number {
        return node.children.reduce((acc, child) => acc + 1 + this.countAllDescendants(child), 0);
    }

    private getAllDescendantIds(node: LabelTreeNode): number[] {
        const ids: number[] = [];
        const collect = (n: LabelTreeNode) => {
            for (const child of n.children) {
                ids.push(child.id);
                collect(child);
            }
        };
        collect(node);
        return ids;
    }

    public selectAllLabels(): void {
        this.labelsStorage.setActiveLabelFilter('all');
    }

    constructor() {
        this.searchTerms
            .pipe(debounceTime(300), distinctUntilChanged(), takeUntilDestroyed(this.destroyRef))
            .subscribe((term) => {
                this.updateSearch(term);
            });

        effect(() => {
            const state = this.filterState();
            this.syncFilterToUrl(state);
        });
    }

    ngOnInit(): void {
        this.activatedRoute.queryParamMap.pipe(take(1)).subscribe((paramMap) => {
            const params: Record<string, string> = {};
            for (const key of paramMap.keys) {
                const value = paramMap.get(key);
                if (value !== null) params[key] = value;
            }
            const fromUrl = parseFilterFromParams(params);
            // A sort in the URL (a shared link, a reload) wins over the one the user last chose. Either one stays when
            // the default preset applies: the preset brings only its filter.
            const rememberedSort =
                params['sort'] === undefined ? this.listSortMemory.read('flows', this.rememberedSortOrders) : null;
            const initial = rememberedSort === null ? fromUrl : { ...fromUrl, sortOrder: rememberedSort };
            this.searchTerm = initial.searchTerm;
            this.flowStorageService.setFilter(initial);
            this.cdr.markForCheck();
            if (!this.hasFilter()) this.applyDefaultPreset();

            this.labelsStorage.loadLabels().subscribe((labels) => {
                const knownLabelIds = new Set(labels.map((l) => l.id));

                const validatedLabelIds =
                    initial.includedLabelIds === null
                        ? null
                        : initial.includedLabelIds.filter((id) => knownLabelIds.has(id));

                const labelsChanged =
                    validatedLabelIds !== null &&
                    initial.includedLabelIds !== null &&
                    validatedLabelIds.length !== initial.includedLabelIds.length;

                if (!labelsChanged) return;

                this.applyFilterPatch({
                    includedLabelIds: validatedLabelIds && validatedLabelIds.length > 0 ? validatedLabelIds : null,
                });
            });
        });
    }

    ngOnDestroy(): void {
        this.searchTerm = '';
        this.flowStorageService.resetFilter();
        this.flowStorageService.setSelectMode(false);
    }

    public onSearchTermChange(term: string): void {
        this.searchTerms.next(term);
    }

    public clearSearch(): void {
        this.searchTerm = '';
        this.updateSearch('');
    }

    private updateSearch(searchTerm: string): void {
        this.applyFilterPatch({ searchTerm });
    }

    private applyFilterPatch(patch: Partial<FlowsFilterState>): void {
        const next: FlowsFilterState = { ...this.flowStorageService.getCurrentFilter(), ...patch };
        this.flowStorageService.setFilter(next);
        this.syncFilterToUrl(next);
        this.cdr.markForCheck();
    }

    private hasFilter(): boolean {
        const state = this.filterState();
        return this.activeFilterCount() > 0 || state.searchTerm !== '' || Boolean(state.customFilter);
    }

    /**
     * Applies the filter of the user's default preset as a pick in the presets panel does, but keeps the sort in effect
     * when the response lands (from the URL, remembered, or picked meanwhile): the sort the user chose always wins. A
     * preset that is gone (deleted) or a failed lookup changes nothing, and neither does a response that lands after the
     * user set a filter.
     */
    private applyDefaultPreset(): void {
        const presetId = this.listPreferences.defaultPresetId('flows');
        if (presetId === null) return;
        this.flowFilterPresetsApi
            .getPresets()
            .pipe(
                catchError(() => of([])),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((presets) => {
                const preset = presets.find((candidate) => candidate.id === presetId);
                if (preset === undefined || this.hasFilter()) return;
                this.flowStorageService.patchFilter({
                    ...restoreFlowPresetState(preset.filter_body),
                    sortOrder: this.filterState().sortOrder,
                });
            });
    }

    private syncFilterToUrl(state: FlowsFilterState): void {
        const queryParams = serializeFilterToParams(state);
        this.router.navigate([], {
            relativeTo: this.activatedRoute,
            queryParams,
            queryParamsHandling: 'merge',
            replaceUrl: true,
        });
    }

    // --- Filter sidebar ---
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

    // --- Sort menu ---
    public toggleSortMenu(): void {
        this.sortMenuOpen.update((v) => !v);
    }

    public closeSortMenu(): void {
        this.sortMenuOpen.set(false);
    }

    public onSortMenuAction(sort: FlowSortOrder): void {
        this.closeSortMenu();
        const next = this.filterState().sortOrder === sort ? 'default' : sort;
        this.listSortMemory.write('flows', next);
        this.applyFilterPatch({ sortOrder: next });
    }

    public clearAllFilters(event?: MouseEvent): void {
        event?.stopPropagation();
        this.applyFilterPatch({
            sortOrder: this.filterState().sortOrder,
            includedLabelIds: EMPTY_FLOWS_FILTER.includedLabelIds,
            customConditions: EMPTY_FLOWS_FILTER.customConditions,
        });
    }

    public openCreateFlowDialog(): void {
        const dialogRef = this.dialog.open<GraphDto | undefined>(
            CreateFlowDialogComponent,
            dialogShellConfig({ providers: [{ provide: LABELS_STORE, useExisting: LabelsStorageService }] })
        );

        dialogRef.closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((result: GraphDto | undefined) => {
            if (result) {
                this.router.navigate(['/flows', result.id]);
            }
        });
    }

    public toggleImportOptions(): void {
        this.importOptionsOpen.update((v) => !v);
    }

    public closeImportOptions(): void {
        this.importOptionsOpen.set(false);
    }

    public onImportFromOptions(): void {
        this.closeImportOptions();
        this.onImportClick();
    }

    public onImportClick(): void {
        if (this.isImporting()) return;

        const settings = this.importFlowSettings.requestSettings();

        const input = document.createElement('input');
        input.type = 'file';
        input.accept = '.json,.zip';
        input.onchange = (event: Event) => {
            const file = (event.target as HTMLInputElement).files?.[0];
            if (!file) return;

            const endImporting = this._startImporting();
            from(readExportEnvelope(file))
                .pipe(
                    switchMap(({ format, data }) =>
                        this._importFlowFile(
                            data,
                            this._importFunction(format, file, settings, endImporting),
                            endImporting
                        )
                    ),
                    catchError((error: unknown) => this._reportImportError(error, FLOW_FILE_UNREADABLE_MESSAGE)),
                    finalize(endImporting),
                    takeUntilDestroyed(this.destroyRef)
                )
                .subscribe(({ result, fileData }) => this._finishFlowImport(result, fileData));
        };
        input.click();
    }

    /**
     * A `.zip` archive is imported as a background job, and `endImporting` is called once the server has accepted
     * it; a plain `.json` export, of any version, by the synchronous import, which is the only one that takes JSON.
     */
    private _importFunction(
        format: ExportFileFormat,
        file: File,
        settings: ImportFlowRequestOptions,
        endImporting: () => void
    ): () => Observable<ImportResult | null> {
        return format === 'zip'
            ? () =>
                  this.flowCopyImport.startFlowArchiveImport(file, settings).pipe(
                      tap(endImporting),
                      switchMap((started) => this.transferJobs.waitForImport(started))
                  )
            : () => this.flowCopyImport.importFlow(file, settings);
    }

    /**
     * Inspects the file's envelope, never its archived files, and imports it straight away or after the user has
     * reviewed the code it carries. A plain JSON export is imported synchronously: Import stays busy until it has
     * finished. An archive is imported as a job: Import is free again once the server has accepted it, and
     * TransferJobsStoreService announces the start. The review dialog shows its own progress, so `endImporting` is
     * called when it opens.
     */
    private _importFlowFile(
        fileData: ImportFileData,
        importFn: () => Observable<ImportResult | null>,
        endImporting: () => void
    ): Observable<{ result: ImportResult | null; fileData: ImportFileData }> {
        return this.importExportService.inspectFlow(exportEnvelopeFile(fileData)).pipe(
            catchError((error: unknown) => this._reportImportError(error, FLOW_FILE_UNREADABLE_MESSAGE)),
            switchMap(
                (inspection): Observable<InspectedImport> =>
                    hasReviewableItems(inspection.review_items)
                        ? of({
                              kind: 'review',
                              reviewItems: inspection.review_items,
                              secrets: inspectedSecrets(inspection),
                          })
                        : // A refusal over trigger nodes is explained by the facade and emits nothing: no toast here.
                          importFn().pipe(
                              map((result): InspectedImport => ({ kind: 'imported', result })),
                              catchError((error: unknown) => this._reportImportError(error, FLOW_IMPORT_FAILED_MESSAGE))
                          )
            ),
            switchMap((inspected) => {
                if (inspected.kind === 'imported') return of(inspected.result);
                endImporting();
                return this._reviewAndImport(inspected.reviewItems, inspected.secrets, fileData, importFn);
            }),
            map((result) => ({ result, fileData }))
        );
    }

    /** Emits the import's result once the review dialog has imported the file; nothing when the user cancels. */
    private _reviewAndImport(
        reviewItems: ReviewItem[],
        secrets: InspectedSecrets,
        fileData: ImportFileData,
        importFn: () => Observable<ImportResult | null>
    ): Observable<ImportResult | null> {
        const reviewRef = this.dialog.open<ImportReviewDialogCloseResult, ImportReviewDialogData>(
            ImportReviewDialogComponent,
            largeDialogShellConfig({
                // On the dialog itself, not its first button: Enter imports from there.
                autoFocus: 'dialog',
                data: {
                    importResult: buildPreviewImportResult(fileData, {
                        isRealtimeEnabled: this.configService.isRealtimeEnabled,
                    }),
                    reviewItems,
                    ...secrets,
                    allFlowNodes: this._extractFlowNodesFromFile(fileData),
                    // On a refusal over trigger nodes nothing is emitted, so the review dialog stays open.
                    // The dialog's Import button reads "Importing…" while this runs.
                    importFn,
                },
            })
        );

        return reviewRef.closed.pipe(
            switchMap((closeResult) =>
                closeResult?.action === 'imported' ? of(closeResult.result as ImportResult | null) : EMPTY
            )
        );
    }

    /**
     * Marks an import in flight and returns what ends it. Ending it twice is harmless: a job's end, long after its
     * start was accepted, must not end a later import's busy state.
     */
    private _startImporting(): () => void {
        this.isImporting.set(true);
        let ended = false;
        return () => {
            if (ended) return;
            ended = true;
            this.isImporting.set(false);
        };
    }

    private _reportImportError(error: unknown, fallback: string): Observable<never> {
        this.toastService.error(describeTransferError(error, fallback));
        return EMPTY;
    }

    private _finishFlowImport(result: ImportResult | null, fileData: ImportFileData): void {
        if (result) {
            this.dialog.open(
                ImportResultDialogComponent,
                largeDialogShellConfig({
                    data: { importResult: enrichImportResult(result, fileData) },
                })
            );
            this.importedEntityStorages.invalidateImported(result);
            this.skippedImportToast.warnAboutSkipped(result);
            this._warnAboutSecrets(result);
        } else {
            this.toastService.warning(IMPORT_WITHOUT_SUMMARY_MESSAGE);
        }

        this.labelsStorage.setActiveLabelFilter('all');
        this.flowStorageService.getFlows(true).pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        this.labelsStorage.loadLabels(true).pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
    }

    /**
     * The result dialog lists the secrets as entities; the placeholders the import created and the names it left
     * unbound need the user's action, so they are told in a warning as well. Reused secrets need nothing.
     */
    private _warnAboutSecrets(result: ImportResult): void {
        const warning = importSecretsWarning(
            importSecretsReport(result),
            this.permissionsService.canEnterSecretValues()
        );
        if (warning) {
            this.toastService.warning(warning, SECRETS_WARNING_DURATION_MS, undefined, { fullText: true });
        }
    }

    private static readonly EXCLUDED_NODE_TYPES = new Set(['StartNode', 'EndNode']);

    private _extractFlowNodesFromFile(fileData: ImportFileData): FlowNodesByFile {
        const result: FlowNodesByFile = {};
        const flows = fileData['Flow'];
        if (!flows) return result;

        for (const flow of flows) {
            const flowName = String(flow['name'] ?? '');
            const rawNodes = flow['nodes'];
            if (!flowName || !Array.isArray(rawNodes)) continue;

            result[flowName] = rawNodes
                .filter((node): node is JsonObject => typeof node === 'object' && node !== null && !Array.isArray(node))
                .filter((node) => {
                    const nodeType = String(node['node_type'] ?? '');
                    return (
                        !FlowsListPageComponent.EXCLUDED_NODE_TYPES.has(nodeType) &&
                        !LEGACY_CREWAI_NODE_TYPES.has(nodeType)
                    );
                })
                .map((node) => ({
                    id: toFileNodeId(node['id']),
                    name: String(node['node_name'] ?? node['node_type'] ?? 'Node'),
                    node_type: String(node['node_type'] ?? ''),
                }));
        }
        return result;
    }

    public onSelectClick(): void {
        this.flowStorageService.setSelectMode(true);
    }

    public cancelSelection(): void {
        this.flowStorageService.setSelectMode(false);
    }

    public exportSelectedFlows(): void {
        const ids = this.selectedFlowIds();
        if (ids.length === 0) {
            return;
        }

        this.flowCopyImport.exportFlows(ids, () => this.flowStorageService.setSelectMode(false));
    }

    public deleteSelectedFlows(): void {
        const selectedIds = new Set(this.selectedFlowIds());
        const flows = this.flowStorageService.flows().filter((flow) => selectedIds.has(flow.id));
        if (flows.length === 0) {
            return;
        }

        this.isDeleting.set(true);
        this.bulkDeleteService
            .run([flowsBulkDeleteGroup(this.flowStorageService, flows, this.recycleBinSettings.retentionDays())])
            .pipe(
                tap(() => this.flowStorageService.setSelectMode(false)),
                filter((outcomes) => outcomes.some((outcome) => (outcome.response?.deleted_count ?? 0) > 0)),
                switchMap(() => this.flowStorageService.getFlows(true, this.labelsStorage.activeLabelFilter())),
                finalize(() => this.isDeleting.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
    }

    public selectAllFlows(): void {
        this.flowStorageService.toggleSelectAllFlows();
    }

    public isAllSelected(): boolean {
        return this.flowStorageService.isAllFlowsSelected();
    }

    public navigateToSessions() {
        this.router.navigate(['/sessions']);
    }

    public navigateToApprovals() {
        this.router.navigate(['/approvals']);
    }

    /** A selected id missing from the flow list is a flow the user cannot see: it counts as refused. */
    private selectionDenial(action: ActionCode, verb: string): string | null {
        const flowsById = new Map(this.flowStorageService.flows().map((flow) => [flow.id, flow]));
        const selected = this.selectedFlowIds().map((id) => flowsById.get(id));
        return selectionDenialReason(
            selected,
            (flow) => !!flow && canOnEntity(flow, action, this.permissions, ResourceCode.Flows),
            verb
        );
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
    protected readonly tourAnchors = CREATE_FLOW_TOUR_ANCHORS;
}
