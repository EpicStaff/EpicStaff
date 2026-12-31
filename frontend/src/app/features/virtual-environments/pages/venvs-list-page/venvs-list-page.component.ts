import { Dialog } from '@angular/cdk/dialog';
import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { HttpErrorResponse } from '@angular/common/http';
import {
    afterNextRender,
    Component,
    computed,
    DestroyRef,
    inject,
    Injector,
    OnInit,
    signal,
    viewChild,
    viewChildren,
} from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ActivatedRoute, Router } from '@angular/router';
import {
    AppSvgIconComponent,
    ButtonComponent,
    ConfirmationDialogService,
    largeDialogShellConfig,
    SearchComponent,
    TabButtonComponent,
} from '@shared/components';
import { HasPermissionDirective, HideInlineSubtitleOnOverflowDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import {
    escapeHtml,
    extractHttpErrorMessage,
    movedToRecycleBinMessage,
    pluralize,
    takeQueryParams,
} from '@shared/utils';
import {
    catchError,
    debounceTime,
    distinctUntilChanged,
    EMPTY,
    filter,
    finalize,
    forkJoin,
    map,
    of,
    repeat,
    skip,
    Subscription,
    switchMap,
    tap,
    timer,
} from 'rxjs';

import { TransferExportService } from '../../../../core/services/transfer-export.service';
import { TransferJobsService } from '../../../../core/services/transfer-jobs.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ListSortMemoryService } from '../../../../services/list-sort-memory.service';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { ImportWithReviewService } from '../../../flows/components/import-review-dialog/import-with-review.service';
import { ActionsMenuComponent, ActionsMenuItem } from '../../components/actions-menu/actions-menu.component';
import { VenvCardComponent } from '../../components/venv-card/venv-card.component';
import { VenvDialogComponent, VenvDialogData } from '../../components/venv-dialog/venv-dialog.component';
import { BUILDING_STATUSES, Venv, VenvListQuery, VenvSortOrder } from '../../models/venv.model';
import { VenvsApiService } from '../../services/venvs-api.service';
import { librariesWithUpdates, updatableLibraryNames } from '../../utils/libraries-with-updates';
import { CustomLibrariesListPageComponent } from '../custom-libraries-list-page/custom-libraries-list-page.component';
import { VenvsFilterMenuComponent, VenvsFilterState } from './components/venvs-filter-menu/venvs-filter-menu.component';
import { VENVS_SORT_MENU_ITEMS, VenvsSortMenuComponent } from './components/venvs-sort-menu/venvs-sort-menu.component';

/** Which list the page shows. Held here rather than in the URL: the page is one route and both
 *  lists share its header. */
export type VenvsPageTab = 'venvs' | 'custom-libraries';

/** What the venvs list's Bulk Actions menu can do. */
type VenvsBulkAction = 'select-all' | 'deselect-all' | 'update-libraries' | 'export-selected';

const POLL_INTERVAL_MS = 2_000;
const DEFAULT_VENV_DELETE_CAUTION =
    'This is the default virtual environment of your organization. Tools and Python nodes without a virtual ' +
    'environment will run in the system default environment. If you restore it from the Recycle Bin, it will ' +
    'not be the default again.';
// Written in ASD-STE100 Simplified Technical English: short sentences, one idea each.
const REBUILD_NOTE =
    'The environment builds again after the update. Code in it waits until the build is complete. ' +
    'If the build fails, the code fails.';
const BULK_REBUILD_NOTE =
    'Each environment builds again after the update. Code in an environment waits until its build is complete. ' +
    'If a build fails, the code in that environment fails.';
// Long enough that typing a word is one request, short enough to feel immediate.
const SEARCH_DEBOUNCE_MS = 300;

@Component({
    selector: 'app-venvs-list-page',
    imports: [
        OverlayModule,
        MatTooltipModule,
        AppSvgIconComponent,
        ButtonComponent,
        SearchComponent,
        TabButtonComponent,
        HasPermissionDirective,
        HideInlineSubtitleOnOverflowDirective,
        ActionsMenuComponent,
        CustomLibrariesListPageComponent,
        VenvCardComponent,
        VenvsFilterMenuComponent,
        VenvsSortMenuComponent,
    ],
    templateUrl: './venvs-list-page.component.html',
    styleUrls: ['./venvs-list-page.component.scss'],
})
export class VenvsListPageComponent implements OnInit {
    private readonly venvCards = viewChildren(VenvCardComponent);
    private readonly createButton = viewChild('createButton', { read: ButtonComponent });

    readonly activeTab = signal<VenvsPageTab>('venvs');
    readonly isLoading = signal(true);
    readonly loadError = signal<string | null>(null);
    readonly venvs = signal<Venv[]>([]);
    readonly searchTerm = signal('');
    // A delete is on its way (confirmation, delete): a second request for any venv is ignored
    // until it ends, so a double click cannot open two dialogs or send two deletes.
    readonly deletePending = signal(false);
    // A library update is on its way (confirmation, save): a second one is ignored until it ends.
    readonly updatePending = signal(false);
    // The venvs picked for a bulk action; `exporting` is the header's export picking, as on the Tools list.
    readonly selectedIds = signal<ReadonlySet<number>>(new Set());
    readonly exporting = signal(false);

    // Opens with the sort the user last chose here.
    readonly sortOrder = signal<VenvSortOrder>(
        inject(ListSortMemoryService).read(
            'venvs',
            VENVS_SORT_MENU_ITEMS.map((item) => item.value)
        ) ?? 'default'
    );
    // The custom libraries tab narrows and orders its own list; the controls live here because
    // the header belongs to the page, not to the tab under it.
    readonly librarySearchTerm = signal('');
    readonly librarySortOrder = signal<VenvSortOrder>('default');
    readonly librarySortMenuOpen = signal(false);
    readonly favoritesOnly = signal(false);
    readonly filterMenuOpen = signal(false);
    readonly sortMenuOpen = signal(false);

    // What the backend is asked for: it does the filtering and the sorting, the page only
    // renders what comes back.
    readonly queryParams = computed<VenvListQuery>(() => ({
        search: this.searchTerm().trim(),
        order: this.sortOrder(),
        isFavorite: this.favoritesOnly(),
    }));
    readonly filterState = computed<VenvsFilterState>(() => ({ favoritesOnly: this.favoritesOnly() }));
    readonly activeFilterCount = computed(() => (this.favoritesOnly() ? 1 : 0));
    readonly sortTriggerLabel = computed(() => {
        const order = this.sortOrder();
        if (order === 'default') return 'Sort';
        return VENVS_SORT_MENU_ITEMS.find((item) => item.value === order)?.label ?? 'Sort';
    });

    readonly librarySortTriggerLabel = computed(() => {
        const order = this.librarySortOrder();
        if (order === 'default') return 'Sort';
        return VENVS_SORT_MENU_ITEMS.find((item) => item.value === order)?.label ?? 'Sort';
    });

    // Only what is on screen counts: a venv selected and then filtered away is not switched.
    readonly selectedVenvIds = computed(() =>
        this.venvs()
            .filter((venv) => this.selectedIds().has(venv.id))
            .map((venv) => venv.id)
    );
    readonly exportSelectedVenvsLabel = computed(
        () => `Export ${pluralize(this.selectedVenvIds().length, 'virtual environment', 'virtual environments')}`
    );
    readonly allSelected = computed(
        () => this.venvs().length > 0 && this.selectedVenvIds().length === this.venvs().length
    );
    // The selected venvs a bulk update covers: those with updates whose libraries may change now.
    readonly updatableSelectedVenvs = computed(() =>
        this.venvs().filter(
            (venv) =>
                this.selectedIds().has(venv.id) &&
                !venv.libs_lock &&
                !BUILDING_STATUSES.has(venv.status) &&
                venv.libs.some((lib) => lib.available_version)
        )
    );

    readonly canUpdate = computed(() => this.permissions.can(ResourceCode.Venvs, ActionCode.Update));
    readonly canDelete = computed(() => this.permissions.can(ResourceCode.Venvs, ActionCode.Delete));
    readonly canExport = computed(() => this.permissions.can(ResourceCode.Venvs, ActionCode.Export));
    // Select and Bulk Actions only for someone with a bulk action to take.
    readonly selectable = computed(() => this.canUpdate() || this.canExport());
    // The cards show their checkboxes while something is picked, or while the header's Export picks; picking the
    // last one off ends it.
    readonly selectionMode = computed(() => this.exporting() || this.selectedVenvIds().length > 0);
    readonly bulkActions = computed<ActionsMenuItem<VenvsBulkAction>[]>(() => {
        if (!this.selectable() || !this.venvs().length) return [];
        if (!this.selectedVenvIds().length) return [{ label: 'Select all', value: 'select-all' }];
        // Deselect all is always there once something is picked: it is how the picking ends.
        const actions: ActionsMenuItem<VenvsBulkAction>[] = this.allSelected()
            ? [{ label: 'Deselect all', value: 'deselect-all' }]
            : [
                  { label: 'Select all', value: 'select-all' },
                  { label: 'Deselect all', value: 'deselect-all' },
              ];
        if (this.canUpdate()) {
            actions.push({
                label: `Update libraries (${this.updatableSelectedVenvs().length})`,
                value: 'update-libraries',
            });
        }
        if (this.canExport()) actions.push({ label: 'Export selected', value: 'export-selected' });
        return actions;
    });
    readonly canReadCustomLibraries = computed(() =>
        this.permissions.can(ResourceCode.CustomLibraries, ActionCode.Read)
    );

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
    protected readonly menuPositions: ConnectedPosition[] = [
        { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top' },
    ];

    // Present only while its tab is active, which is also the only time the create button it
    // answers is on screen. The header reads its export selection.
    protected readonly customLibrariesPage = viewChild(CustomLibrariesListPageComponent);
    protected readonly exportSelectedLibrariesLabel = computed(() => {
        const selectedCount = this.customLibrariesPage()?.selectedLibraryIds().length ?? 0;
        return `Export ${pluralize(selectedCount, 'custom library', 'custom libraries')}`;
    });

    private readonly venvsApi = inject(VenvsApiService);
    private readonly listSortMemory = inject(ListSortMemoryService);
    private readonly permissions = inject(PermissionsService);
    private readonly dialog = inject(Dialog);
    private readonly confirmationDialogService = inject(ConfirmationDialogService);
    private readonly recycleBinSettings = inject(RecycleBinSettingsService);
    private readonly toastService = inject(ToastService);
    private readonly importWithReview = inject(ImportWithReviewService);
    private readonly transferJobs = inject(TransferJobsService);
    private readonly transferExport = inject(TransferExportService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly injector = inject(Injector);
    private readonly route = inject(ActivatedRoute);
    private readonly router = inject(Router);

    // `?venvId=`, taken from the URL at init and opened after the first load
    private linkedVenvId: string | undefined;
    private pollSubscription: Subscription | null = null;
    // Dropped before the next request is sent, so a slow answer to an old search cannot
    // land after a newer one and put the wrong list on screen.
    private listSubscription: Subscription | null = null;

    constructor() {
        // Typing reloads the list; a sort does so from `applySort`, which needs no debounce.
        toObservable(this.searchTerm)
            .pipe(
                skip(1),
                map((term) => term.trim()),
                debounceTime(SEARCH_DEBOUNCE_MS),
                distinctUntilChanged(),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.loadVenvs());
    }

    ngOnInit(): void {
        this.linkedVenvId = takeQueryParams(this.route, this.router, ['venvId']).venvId;
        this.loadVenvs();
    }

    selectTab(tab: VenvsPageTab): void {
        if (this.activeTab() === tab) return;
        this.activeTab.set(tab);
        this.endSelection();
        this.customLibrariesPage()?.endSelection();
        // Nothing behind the custom libraries tab reads venv statuses, so the poll does not keep
        // running there; coming back reloads the list and starts it again if a build is under way.
        if (tab === 'venvs') {
            this.loadVenvs();
        } else {
            this.stopPolling();
        }
    }

    /** The create button lives in the page header, the dialog it opens belongs to the tab. */
    openCreateCustomLibrary(): void {
        this.customLibrariesPage()?.openCreateDialog();
    }

    /** The import button lives in the page header; the custom libraries tab imports into its own list. */
    onImport(): void {
        if (this.activeTab() === 'custom-libraries') {
            this.customLibrariesPage()?.openImportDialog();
            return;
        }
        this.importWithReview
            .pickAndImport({
                entityLabel: 'virtual environment',
                entityLabelPlural: 'virtual environments',
                inspect: (file) => this.venvsApi.inspectVenv(file),
                importFile: (file) => this.venvsApi.importVenv(file),
                accept: '.zip',
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => {
                this.toastService.success('Virtual environments imported successfully.');
                this.loadVenvs();
                // The file may have carried custom libraries the venvs install.
                this.customLibrariesPage()?.reload();
            });
    }

    /** The export button picks the venvs to export first, as on the Tools list. */
    startExport(): void {
        this.exporting.set(true);
    }

    onBulkAction(action: VenvsBulkAction): void {
        switch (action) {
            case 'select-all':
                this.selectedIds.set(new Set(this.venvs().map((venv) => venv.id)));
                return;
            case 'deselect-all':
                this.selectedIds.set(new Set());
                return;
            case 'update-libraries':
                this.updateSelectedVenvs();
                return;
            case 'export-selected':
                this.exportSelected();
                return;
        }
    }

    /** Exports one venv from its card's menu. */
    exportOne(venv: Venv): void {
        this.startExportJob([venv.id]);
    }

    /**
     * Exports the selected venvs as a background job, which outlives this page; a venv gone meanwhile refreshes
     * the list.
     */
    exportSelected(): void {
        const ids = this.selectedVenvIds();
        if (ids.length === 0) return;
        this.endSelection();
        this.startExportJob(ids);
    }

    private startExportJob(ids: number[]): void {
        const start = this.transferJobs.startExport('venvs', { ids }).pipe(
            tap({
                error: (error: unknown) => {
                    if (error instanceof HttpErrorResponse && error.status === 404) this.loadVenvs();
                },
            })
        );
        this.transferExport.export(start).subscribe();
    }

    toggleFilterMenu(): void {
        this.filterMenuOpen.update((open) => !open);
    }

    closeFilterMenu(): void {
        this.filterMenuOpen.set(false);
    }

    toggleLibrarySortMenu(): void {
        this.librarySortMenuOpen.update((open) => !open);
    }

    closeLibrarySortMenu(): void {
        this.librarySortMenuOpen.set(false);
    }

    onLibrarySortSelected(sortOrder: VenvSortOrder): void {
        this.librarySortOrder.set(sortOrder);
        this.closeLibrarySortMenu();
    }

    toggleSortMenu(): void {
        this.sortMenuOpen.update((open) => !open);
    }

    closeSortMenu(): void {
        this.sortMenuOpen.set(false);
    }

    onSortSelected(sortOrder: VenvSortOrder): void {
        this.sortOrder.set(sortOrder);
        this.listSortMemory.write('venvs', sortOrder);
        this.closeSortMenu();
        this.loadVenvs();
    }

    /** The filter panel edits a draft, so nothing is narrowed until it is saved. */
    onFilterSave(filter: VenvsFilterState): void {
        this.closeFilterMenu();
        this.favoritesOnly.set(filter.favoritesOnly);
        this.loadVenvs();
    }

    onFilterClear(): void {
        this.closeFilterMenu();
        this.clearAllFilters();
    }

    // Also reachable from the trigger itself, where the click must not open the panel.
    clearAllFilters(event?: MouseEvent): void {
        event?.stopPropagation();
        this.favoritesOnly.set(false);
        this.loadVenvs();
    }

    onFavoriteChange(venv: Venv, favorite: boolean): void {
        // The star answers the click, not the request: the list is not reloaded, so a venv
        // unstarred under "Favorites only" keeps its place until the page loads again.
        this.setFavoriteLocally(venv.id, favorite);
        this.venvsApi
            .setFavorite(venv.id, favorite)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                error: (error: HttpErrorResponse) => {
                    this.setFavoriteLocally(venv.id, !favorite);
                    this.toastService.error(extractHttpErrorMessage(error));
                },
            });
    }

    /** Makes the venv the organization's default, or takes the mark off, then reloads: another card may lose it. */
    onDefaultChange(venv: Venv, isDefault: boolean): void {
        this.venvsApi
            .setDefault(venv.id, isDefault)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: () => {
                    this.toastService.success(
                        isDefault
                            ? `${venv.name} is now the default virtual environment.`
                            : `${venv.name} is no longer the default virtual environment.`
                    );
                    this.loadVenvs();
                },
                error: (error: HttpErrorResponse) => this.toastService.error(extractHttpErrorMessage(error)),
            });
    }

    /** Updates these libraries of the venv to the versions the update check found, by rebuilding it. */
    onUpdateLibraries(venv: Venv, names: ReadonlySet<string>): void {
        if (this.updatePending() || !names.size) return;
        this.updatePending.set(true);
        const updates = venv.libs.filter((lib) => names.has(lib.name) && lib.available_version);
        const venvName = `<strong>${escapeHtml(venv.name)}</strong>`;
        const [single] = updates;
        // One library is named in the question; more go to a collapsed list, so the dialog keeps its size.
        const question =
            updates.length === 1
                ? `Update <strong>${escapeHtml(single.name)}</strong> to ${escapeHtml(single.available_version ?? '')} in ${venvName}?`
                : `Update ${updates.length} libraries in ${venvName}?`;
        this.confirmationDialogService
            .confirm({
                title: 'Update libraries',
                message: `${question}<br><br>${REBUILD_NOTE}`,
                breakdown:
                    updates.length > 1
                        ? {
                              title: 'Libraries to update',
                              items: updates.map((lib) => ({
                                  label: lib.name,
                                  count: 1,
                                  value: `${lib.version ?? ''} → ${lib.available_version ?? ''}`,
                              })),
                          }
                        : undefined,
                confirmText: 'Update',
                cancelText: 'Cancel',
                type: 'warning',
            })
            .pipe(
                filter((confirmed) => confirmed === true),
                switchMap(() => this.venvsApi.updateVenv(venv.id, { libs: librariesWithUpdates(venv, names) })),
                finalize(() => this.updatePending.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (updated) => {
                    this.toastService.success(`Virtual environment "${updated.name}" is being rebuilt`);
                    this.loadVenvs();
                },
                error: (error: HttpErrorResponse) => this.toastService.error(extractHttpErrorMessage(error)),
            });
    }

    /** Updates every library with an update in each selected venv to the version the check found: one
     *  confirmation, one rebuild per venv. */
    updateSelectedVenvs(): void {
        const venvs = this.updatableSelectedVenvs();
        if (this.updatePending()) return;
        if (!venvs.length) {
            this.toastService.info('None of the selected virtual environments has library updates.');
            return;
        }
        this.updatePending.set(true);
        const noun = venvs.length === 1 ? 'virtual environment' : 'virtual environments';
        this.confirmationDialogService
            .confirm({
                title: 'Update libraries',
                message:
                    `Update the libraries in ${venvs.length} ${noun}? ` +
                    `Each library gets the version that the last check found.<br><br>${BULK_REBUILD_NOTE}`,
                breakdown: {
                    title: 'Libraries to update',
                    items: venvs.map((venv) => ({ label: venv.name, count: updatableLibraryNames(venv).size })),
                },
                confirmText: 'Update',
                cancelText: 'Cancel',
                type: 'warning',
            })
            .pipe(
                filter((confirmed) => confirmed === true),
                // One venv refusing the change must not stop the others.
                switchMap(() =>
                    forkJoin(
                        venvs.map((venv) =>
                            this.venvsApi
                                .updateVenv(venv.id, {
                                    libs: librariesWithUpdates(venv, updatableLibraryNames(venv)),
                                })
                                .pipe(
                                    map(() => true),
                                    catchError(() => of(false))
                                )
                        )
                    )
                ),
                finalize(() => this.updatePending.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((results) => {
                const updated = results.filter(Boolean).length;
                const failed = results.length - updated;
                if (updated) {
                    this.toastService.success(
                        updated === 1
                            ? '1 virtual environment is being rebuilt'
                            : `${updated} virtual environments are being rebuilt`
                    );
                }
                if (failed) {
                    this.toastService.error(
                        failed === 1
                            ? '1 virtual environment could not be updated'
                            : `${failed} virtual environments could not be updated`
                    );
                }
                this.endSelection();
                this.loadVenvs();
            });
    }

    endSelection(): void {
        this.exporting.set(false);
        this.selectedIds.set(new Set());
    }

    onSelectedChange(venv: Venv, selected: boolean): void {
        this.selectedIds.update((ids) => {
            const next = new Set(ids);
            if (selected) next.add(venv.id);
            else next.delete(venv.id);
            return next;
        });
    }

    toggleSelectAll(): void {
        this.selectedIds.set(this.allSelected() ? new Set() : new Set(this.venvs().map((venv) => venv.id)));
    }

    onCreate(): void {
        this.dialog
            .open<Venv | null>(VenvDialogComponent, largeDialogShellConfig())
            .closed.pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((venv) => {
                if (!venv) return;
                this.toastService.success(`Virtual environment "${venv.name}" created`);
                this.loadVenvs();
            });
    }

    onEdit(venv: Venv): void {
        this.dialog
            .open<Venv | null, VenvDialogData>(VenvDialogComponent, largeDialogShellConfig({ data: { venv } }))
            .closed.pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((updated) => {
                if (!updated) return;
                this.toastService.success(`Virtual environment "${updated.name}" updated`);
                this.loadVenvs();
            });
    }

    onDelete(venv: Venv): void {
        if (this.deletePending()) return;
        this.deletePending.set(true);
        // The dialog emits `false`/completes when cancelled, so `finalize` is what clears the
        // pending flag on both the delete and the dismissed-dialog paths.
        this.confirmationDialogService
            .confirmMoveToRecycleBin(
                venv.name,
                this.recycleBinSettings.retentionDays(),
                undefined,
                venv.is_default ? DEFAULT_VENV_DELETE_CAUTION : undefined
            )
            .pipe(
                filter((confirmed) => confirmed === true),
                switchMap(() => this.venvsApi.deleteVenv(venv.id)),
                finalize(() => this.deletePending.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: () => {
                    this.toastService.success(
                        movedToRecycleBinMessage(1, 'virtual environment', 'virtual environments')
                    );
                    const index = this.venvs().findIndex((item) => item.id === venv.id);
                    this.venvs.update((venvs) => venvs.filter((item) => item.id !== venv.id));
                    this.keepFocusAfterRemoval(index);
                    this.loadVenvs();
                },
                error: (error: HttpErrorResponse) => this.toastService.error(extractHttpErrorMessage(error)),
            });
    }

    private loadVenvs(): void {
        this.stopPolling();
        this.loadError.set(null);
        // `isLoading` is the first load only: a skeleton on every keystroke would hide the
        // list the search is meant to narrow.
        this.listSubscription?.unsubscribe();
        this.listSubscription = this.venvsApi
            .getVenvs(this.queryParams())
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (venvs) => {
                    this.applyVenvs(venvs);
                    this.isLoading.set(false);
                    this.openLinkedVenv();
                },
                error: (error: HttpErrorResponse) => {
                    this.isLoading.set(false);
                    this.loadError.set(extractHttpErrorMessage(error));
                    this.toastService.error(extractHttpErrorMessage(error));
                },
            });
    }

    /**
     * `?venvId=` opens that venv as a card click does, once, after the first load; a viewer who cannot edit venvs gets
     * its card focused (and scrolled to) instead. An unknown id is ignored.
     */
    private openLinkedVenv(): void {
        const venvId = this.linkedVenvId;
        this.linkedVenvId = undefined;
        const venv = this.venvs().find((item) => item.id === Number(venvId));
        if (!venv) return;
        if (this.canUpdate()) {
            this.onEdit(venv);
            return;
        }
        const linkedCard = (): VenvCardComponent | undefined =>
            this.venvCards().find((card) => card.venv().id === venv.id);
        afterNextRender(() => linkedCard()?.focus(), { injector: this.injector });
    }

    /** The deleted card takes its focused Delete button along: the focus moves to the card now in its place. */
    private keepFocusAfterRemoval(index: number): void {
        if (index === -1) return;
        afterNextRender(
            () => {
                const cards = this.venvCards();
                if (cards.length) cards[Math.min(index, cards.length - 1)].focus();
                else this.createButton()?.focus();
            },
            { injector: this.injector }
        );
    }

    private setFavoriteLocally(id: number, favorite: boolean): void {
        this.venvs.update((venvs) => venvs.map((venv) => (venv.id === id ? { ...venv, is_favorite: favorite } : venv)));
    }

    private applyVenvs(venvs: Venv[]): void {
        const previousStatuses = new Map(this.venvs().map((venv) => [venv.id, venv.status]));
        for (const venv of venvs) {
            const previousStatus = previousStatuses.get(venv.id);
            if (!previousStatus || !BUILDING_STATUSES.has(previousStatus)) continue;
            if (venv.status === 'completed') {
                this.toastService.success(`Virtual environment "${venv.name}" is ready`);
            } else if (venv.status === 'failed') {
                this.toastService.error(`Virtual environment "${venv.name}" failed to build`);
            }
        }

        this.venvs.set(venvs);
        if (venvs.some((venv) => BUILDING_STATUSES.has(venv.status))) {
            this.startPolling();
        } else {
            this.stopPolling();
        }
    }

    private startPolling(): void {
        if (this.pollSubscription) return;
        // timer + repeat: the next request is scheduled only after the previous response arrived.
        this.pollSubscription = timer(POLL_INTERVAL_MS)
            .pipe(
                filter(() => document.visibilityState === 'visible'),
                switchMap(() => this.venvsApi.getVenvs(this.queryParams()).pipe(catchError(() => EMPTY))),
                repeat(),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((venvs) => this.applyVenvs(venvs));
    }

    private stopPolling(): void {
        this.pollSubscription?.unsubscribe();
        this.pollSubscription = null;
    }
}
