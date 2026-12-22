import { Dialog } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, input, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ConfirmationDialogService, dialogShellConfig } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { extractHttpErrorMessage } from '@shared/utils';
import { catchError, EMPTY, filter, finalize, repeat, Subscription, switchMap, tap, timer } from 'rxjs';

import { TransferExportService } from '../../../../core/services/transfer-export.service';
import { TransferJobsService } from '../../../../core/services/transfer-jobs.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { ImportWithReviewService } from '../../../flows/components/import-review-dialog/import-with-review.service';
import { ActionsMenuItem } from '../../components/actions-menu/actions-menu.component';
import { CustomLibraryCardComponent } from '../../components/custom-library-card/custom-library-card.component';
import {
    CustomLibraryDialogComponent,
    CustomLibraryDialogData,
    CustomLibraryDialogResult,
} from '../../components/custom-library-dialog/custom-library-dialog.component';
import { BUILDING_WHEEL_STATUSES, CustomLibrary } from '../../models/custom-library.model';
import { VenvSortOrder } from '../../models/venv.model';
import { CustomLibrariesApiService } from '../../services/custom-libraries-api.service';

const POLL_INTERVAL_MS = 2_000;

/** What the custom libraries list's Bulk Actions menu can do. */
type LibrariesBulkAction = 'select-all' | 'deselect-all' | 'export-selected';

@Component({
    selector: 'app-custom-libraries-list-page',
    imports: [CustomLibraryCardComponent],
    templateUrl: './custom-libraries-list-page.component.html',
    styleUrls: ['./custom-libraries-list-page.component.scss'],
})
export class CustomLibrariesListPageComponent {
    /** Both come from the page header, which owns the tab this list sits in. The gateway takes
     *  neither, so the whole page is loaded once and narrowed and ordered here. */
    readonly searchTerm = input<string>('');
    readonly sortOrder = input<VenvSortOrder>('default');

    readonly isLoading = signal(true);
    readonly libraries = signal<CustomLibrary[]>([]);
    // A delete is on its way (confirmation, delete): a second request for any library is ignored
    // until it ends, so a double click cannot open two dialogs or send two deletes.
    readonly deletePending = signal(false);
    // The libraries picked for a bulk action; `exporting` is the header's export picking, as on the Tools list.
    // The header and its Bulk Actions belong to the page that owns the tab, which drives both through this component.
    readonly selectedIds = signal<ReadonlySet<number>>(new Set());
    readonly exporting = signal(false);

    readonly canDelete = computed(() => this.permissions.can(ResourceCode.CustomLibraries, ActionCode.Delete));
    readonly canExport = computed(() => this.permissions.can(ResourceCode.CustomLibraries, ActionCode.Export));

    /** The libraries as the page shows them: narrowed by the search, then ordered. A library a
     *  build has not named yet matches nothing and sorts last, having no name to sort by. */
    readonly visibleLibraries = computed(() => {
        const term = this.searchTerm().trim().toLowerCase();
        const matching = term
            ? this.libraries().filter((library) => (library.name ?? '').toLowerCase().includes(term))
            : this.libraries();
        return this.ordered(matching);
    });
    // Only what is on screen counts: a library selected and then searched away is not exported.
    readonly selectedLibraryIds = computed(() =>
        this.visibleLibraries()
            .filter((library) => this.selectedIds().has(library.id))
            .map((library) => library.id)
    );
    readonly allSelected = computed(
        () => this.visibleLibraries().length > 0 && this.selectedLibraryIds().length === this.visibleLibraries().length
    );
    // The cards show their checkboxes while something is picked, or while the header's Export picks; picking the
    // last one off ends it.
    readonly selectionMode = computed(() => this.exporting() || this.selectedLibraryIds().length > 0);
    readonly bulkActions = computed<ActionsMenuItem<LibrariesBulkAction>[]>(() => {
        // Export is the only bulk action, so without it there is nothing to pick for.
        if (!this.canExport() || !this.visibleLibraries().length) return [];
        if (!this.selectedLibraryIds().length) return [{ label: 'Select all', value: 'select-all' }];
        // Deselect all is always there once something is picked: it is how the picking ends.
        const actions: ActionsMenuItem<LibrariesBulkAction>[] = this.allSelected()
            ? [{ label: 'Deselect all', value: 'deselect-all' }]
            : [
                  { label: 'Select all', value: 'select-all' },
                  { label: 'Deselect all', value: 'deselect-all' },
              ];
        return [...actions, { label: 'Export selected', value: 'export-selected' }];
    });

    private readonly customLibrariesApi = inject(CustomLibrariesApiService);
    private readonly permissions = inject(PermissionsService);
    private readonly dialog = inject(Dialog);
    private readonly confirmationDialogService = inject(ConfirmationDialogService);
    private readonly toastService = inject(ToastService);
    private readonly importWithReview = inject(ImportWithReviewService);
    private readonly transferJobs = inject(TransferJobsService);
    private readonly transferExport = inject(TransferExportService);
    private readonly destroyRef = inject(DestroyRef);

    private pollSubscription: Subscription | null = null;

    constructor() {
        this.loadLibraries();
    }

    /** Called by the page that owns the tab, where the create button lives. */
    openCreateDialog(): void {
        this.dialog
            // The dialog sets `[closeOnBackdrop]="false"`: a stray backdrop click must not throw away a half-filled
            // wheel list.
            .open<CustomLibraryDialogResult>(CustomLibraryDialogComponent, dialogShellConfig())
            .closed.pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (!result) return;
                if (result !== 'changed') {
                    // `name` is null when a source archive created it: nothing has named it yet.
                    this.toastService.success(
                        result.name ? `Custom library "${result.name}" created` : 'Custom library created'
                    );
                }
                this.loadLibraries();
            });
    }

    /** Called by the page that owns the tab, where the import button lives. */
    openImportDialog(): void {
        this.importWithReview
            .pickAndImport({
                entityLabel: 'custom library',
                entityLabelPlural: 'custom libraries',
                inspect: (file) => this.customLibrariesApi.inspectCustomLibrary(file),
                importFile: (file) => this.customLibrariesApi.importCustomLibrary(file),
                // A library travels only with its wheels, which only an archive carries.
                accept: '.zip',
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => {
                this.toastService.success('Custom libraries imported successfully.');
                this.loadLibraries();
            });
    }

    /** Called after an import elsewhere on the page may have added libraries. */
    reload(): void {
        this.loadLibraries();
    }

    /** Called by the page that owns the tab, where the export buttons live. */
    startExport(): void {
        this.exporting.set(true);
    }

    endSelection(): void {
        this.exporting.set(false);
        this.selectedIds.set(new Set());
    }

    onBulkAction(action: LibrariesBulkAction): void {
        switch (action) {
            case 'select-all':
                this.selectedIds.set(new Set(this.visibleLibraries().map((library) => library.id)));
                return;
            case 'deselect-all':
                this.selectedIds.set(new Set());
                return;
            case 'export-selected':
                this.exportSelected();
                return;
        }
    }

    /** Exports one library from its card's menu. */
    exportOne(library: CustomLibrary): void {
        this.startExportJob([library.id]);
    }

    onFavoriteChange(library: CustomLibrary, favorite: boolean): void {
        // The star answers the click, not the request; a refusal puts it back.
        this.setFavoriteLocally(library.id, favorite);
        this.customLibrariesApi
            .setFavorite(library.id, favorite)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                error: (error: HttpErrorResponse) => {
                    this.setFavoriteLocally(library.id, !favorite);
                    this.toastService.error(extractHttpErrorMessage(error));
                },
            });
    }

    toggleSelectAll(): void {
        this.selectedIds.set(
            this.allSelected() ? new Set() : new Set(this.visibleLibraries().map((library) => library.id))
        );
    }

    onSelectedChange(library: CustomLibrary, selected: boolean): void {
        this.selectedIds.update((ids) => {
            const next = new Set(ids);
            if (selected) next.add(library.id);
            else next.delete(library.id);
            return next;
        });
    }

    /**
     * Exports the selected libraries as a background job, which outlives this page; a library gone meanwhile
     * refreshes the list.
     */
    exportSelected(): void {
        const ids = this.selectedLibraryIds();
        if (ids.length === 0) return;
        this.endSelection();
        this.startExportJob(ids);
    }

    private startExportJob(ids: number[]): void {
        const start = this.transferJobs.startExport('customLibraries', { ids }).pipe(
            tap({
                error: (error: unknown) => {
                    if (error instanceof HttpErrorResponse && error.status === 404) this.loadLibraries();
                },
            })
        );
        this.transferExport.export(start).subscribe();
    }

    onOpen(library: CustomLibrary): void {
        this.dialog
            .open<CustomLibraryDialogResult, CustomLibraryDialogData>(
                CustomLibraryDialogComponent,
                dialogShellConfig({ data: { library } })
            )
            .closed.pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                // Only versions can change here, and the row shows none of them; the list is
                // reloaded all the same, so a library deleted elsewhere does not linger.
                if (result) this.loadLibraries();
            });
    }

    onDelete(library: CustomLibrary): void {
        if (this.deletePending()) return;
        this.deletePending.set(true);
        // `confirmDelete` emits `false`/completes when cancelled, so `finalize` is what clears the
        // pending flag on both the delete and the dismissed-dialog paths.
        this.confirmationDialogService
            .confirmDelete(library.name ?? 'this library')
            .pipe(
                filter((confirmed) => confirmed === true),
                switchMap(() => this.customLibrariesApi.deleteCustomLibrary(library.id)),
                finalize(() => this.deletePending.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: () => {
                    this.toastService.success(
                        library.name ? `Custom library "${library.name}" deleted` : 'Custom library deleted'
                    );
                    this.loadLibraries();
                },
                error: (error: HttpErrorResponse) => this.toastService.error(extractHttpErrorMessage(error)),
            });
    }

    private setFavoriteLocally(id: number, favorite: boolean): void {
        this.libraries.update((libraries) =>
            libraries.map((library) => (library.id === id ? { ...library, is_favorite: favorite } : library))
        );
    }

    private ordered(libraries: CustomLibrary[]): CustomLibrary[] {
        const order = this.sortOrder();
        if (order === 'default') return libraries;
        const direction = order === 'name_asc' ? 1 : -1;
        return [...libraries].sort((left, right) => {
            if (left.name === null) return 1;
            if (right.name === null) return -1;
            return left.name.localeCompare(right.name) * direction;
        });
    }

    private loadLibraries(): void {
        this.stopPolling();
        this.customLibrariesApi
            .getCustomLibraries()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (libraries) => {
                    this.applyLibraries(libraries);
                    this.isLoading.set(false);
                },
                error: (error: HttpErrorResponse) => {
                    this.isLoading.set(false);
                    this.toastService.error(extractHttpErrorMessage(error));
                },
            });
    }

    /** A version builds in the background, so the list follows it until nothing is left
     *  building and the row shows what became of it. */
    private applyLibraries(libraries: CustomLibrary[]): void {
        this.libraries.set(libraries);
        if (libraries.some((library) => library.status && BUILDING_WHEEL_STATUSES.has(library.status))) {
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
                switchMap(() => this.customLibrariesApi.getCustomLibraries().pipe(catchError(() => EMPTY))),
                repeat(),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((libraries) => this.applyLibraries(libraries));
    }

    private stopPolling(): void {
        this.pollSubscription?.unsubscribe();
        this.pollSubscription = null;
    }
}
