import { DOCUMENT } from '@angular/common';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    effect,
    inject,
    Injector,
    input,
    signal,
    untracked,
    viewChildren,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule, ReactiveFormsModule } from '@angular/forms';
import { ConfirmationDialogService, SearchComponent, SelectComponent, SelectItem } from '@shared/components';
import { HasPermissionDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { canOnEntity, isFocusLost, movedToRecycleBinMessage, selectionDenialReason } from '@shared/utils';
import { forkJoin, switchMap } from 'rxjs';
import { filter } from 'rxjs/operators';

import { TransferExportService } from '../../../../../../core/services/transfer-export.service';
import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ToastService } from '../../../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../../../services/recycle-bin';
import { CREATE_KNOWLEDGE_TOUR_ANCHORS } from '../../../../../create-knowledge-tour/create-knowledge-tour-anchors';
import { FilesSearchService } from '../../../../../files/services/files-search.service';
import { RagType } from '../../../../models/base-rag.model';
import { GetCollectionRequest } from '../../../../models/collection.model';
import { CollectionDetailsDialogService } from '../../../../services/collection-details-dialog.service';
import { CollectionsStorageService } from '../../../../services/collections-storage.service';
import { DocumentsStorageService } from '../../../../services/documents-storage.service';
import { CollectionComponent } from './collection/collection.component';
import { CollectionsExportControlComponent } from './collections-export-control/collections-export-control.component';

@Component({
    selector: 'app-collections-list-sidebar',
    templateUrl: './collections-list-sidebar.component.html',
    styleUrls: ['./collections-list-sidebar.component.scss'],
    imports: [
        ReactiveFormsModule,
        FormsModule,
        CollectionComponent,
        SelectComponent,
        SearchComponent,
        HasPermissionDirective,
        CollectionsExportControlComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CollectionsListItemSidebarComponent {
    collections = input<GetCollectionRequest[]>([]);

    private readonly collectionCards = viewChildren(CollectionComponent);

    readonly selectedCollectionId = computed(() => this.collectionsStorage.selectedCollectionId());
    selectedRagType = signal<RagType | null>(null);
    /** The sidebar's own search; the page header's search narrows the list too. */
    readonly searchTerm = signal('');

    filteredCollections = computed(() => {
        const searches = [this.filesSearchService.searchTerm(), this.searchTerm()].map((term) =>
            term.trim().toLowerCase()
        );
        const ragType = this.selectedRagType();
        return this.collections().filter((collection) => {
            const name = collection.collection_name.toLowerCase();
            const matchesSearch = searches.every((search) => name.includes(search));
            const matchesRag = !ragType || collection.rag_configurations.some((r) => r.rag_type === ragType);
            return matchesSearch && matchesRag;
        });
    });

    /** Picking collections for a bulk export. */
    readonly selectMode = signal(false);
    private readonly checkedIds = signal<ReadonlySet<number>>(new Set());
    /**
     * The picked collections the list shows: one deleted meanwhile is not exported, and one the search or the RAG
     * filter hides is neither counted nor exported, so the export takes what the user sees. A hidden pick is kept
     * and counts again once the filter shows it.
     */
    readonly selectedIds = computed(() =>
        this.filteredCollections()
            .map((collection) => collection.collection_id)
            .filter((id) => this.checkedIds().has(id))
    );
    /** Why the picked collections cannot be exported: each one must allow Export. */
    readonly exportDenialReason = computed(() => {
        const selectedIds = new Set(this.selectedIds());
        const selected = this.filteredCollections().filter((collection) => selectedIds.has(collection.collection_id));
        return selectionDenialReason(
            selected,
            (collection) => canOnEntity(collection, ActionCode.Export, this.permissions, ResourceCode.KnowledgeSources),
            'export'
        );
    });
    readonly canExportSelection = computed(() => this.selectedIds().length > 0 && this.exportDenialReason() === null);
    /** Collections whose export has not finished: their card's Export waits until it has. */
    readonly exportingIds = computed(() => this.transferExport.exportingCollectionIds());
    readonly allVisibleSelected = computed(() => {
        const visible = this.filteredCollections();
        return visible.length > 0 && visible.every((collection) => this.checkedIds().has(collection.collection_id));
    });

    /** With no collections left the export control is gone, so select mode ends with them. */
    private readonly leaveSelectModeWhenEmpty = effect(() => {
        if (this.collections().length === 0) untracked(() => this.exitSelectMode());
    });

    /** Deleting the open collection takes the focus away with its panel: hand it to the card now in its place. */
    private readonly recoverFocusAfterRemoval = effect(() => {
        const ids = this.filteredCollections().map((collection) => collection.collection_id);
        untracked(() => {
            const removedIndex = this.shownCollectionIds.findIndex((id) => !ids.includes(id));
            this.shownCollectionIds = ids;
            if (removedIndex === -1) return;
            afterNextRender(() => this.focusCardIfFocusLost(removedIndex), { injector: this.injector });
        });
    });

    ragTypeItems: SelectItem[] = [
        { name: 'All RAG types', value: null },
        { name: 'Naive RAG', value: 'naive' },
        { name: 'Graph RAG', value: 'graph' },
        // { name: 'Hybrid RAG', value: 'hybrid' },
    ];

    protected readonly ActionCode = ActionCode;
    protected readonly ResourceCode = ResourceCode;
    protected readonly CREATE_KNOWLEDGE_TOUR_ANCHORS = CREATE_KNOWLEDGE_TOUR_ANCHORS;

    private readonly filesSearchService = inject(FilesSearchService);
    private readonly collectionsStorage = inject(CollectionsStorageService);
    private readonly documentsStorage = inject(DocumentsStorageService);
    private readonly transferExport = inject(TransferExportService);
    private readonly permissions = inject(PermissionsService);
    private readonly collectionDetailsDialog = inject(CollectionDetailsDialogService);
    private readonly confirmationDialogService = inject(ConfirmationDialogService);
    private readonly recycleBinSettings = inject(RecycleBinSettingsService);
    private readonly toastService = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly injector = inject(Injector);
    private readonly document = inject(DOCUMENT);
    private shownCollectionIds: number[] = [];

    /** Opens the collection; in select mode, picks it instead. */
    onCollectionClick(id: number): void {
        if (this.selectMode()) {
            this.setChecked(id, !this.isChecked(id));
            return;
        }
        this.collectionsStorage.setSelectedCollectionId(id);
    }

    isChecked(id: number): boolean {
        return this.checkedIds().has(id);
    }

    setChecked(id: number, checked: boolean): void {
        const next = new Set(this.checkedIds());
        if (checked) {
            next.add(id);
        } else {
            next.delete(id);
        }
        this.checkedIds.set(next);
    }

    enterSelectMode(): void {
        this.selectMode.set(true);
    }

    exitSelectMode(): void {
        this.selectMode.set(false);
        this.checkedIds.set(new Set());
    }

    /** Picks every collection the list shows, or unpicks them when all are picked; hidden picks stay as they are. */
    toggleSelectAll(): void {
        const visibleIds = this.filteredCollections().map((collection) => collection.collection_id);
        const next = new Set(this.checkedIds());
        if (this.allVisibleSelected()) {
            visibleIds.forEach((id) => next.delete(id));
        } else {
            visibleIds.forEach((id) => next.add(id));
        }
        this.checkedIds.set(next);
    }

    // Exports are not tied to this list: one the user started still downloads after they leave the page.
    exportCollection(id: number): void {
        this.transferExport.exportCollections([id]).subscribe();
    }

    exportSelected(): void {
        const ids = this.selectedIds();
        if (!this.canExportSelection()) return;
        this.exitSelectMode();
        this.transferExport.exportCollections(ids).subscribe();
    }

    onViewDetails(collectionId: number, triggerElement: HTMLElement): void {
        forkJoin({
            collection: this.collectionsStorage.getFullCollection(collectionId),
            documents: this.documentsStorage.getDocumentsByCollectionId(collectionId),
        })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: ({ collection, documents }) => {
                    if (!collection) return;
                    this.collectionDetailsDialog.open(collection, documents, triggerElement);
                },
                error: () => this.toastService.error('Failed to load collection details'),
            });
    }

    onDelete(collection: GetCollectionRequest): void {
        const deletedId = collection.collection_id;

        this.confirmationDialogService
            .confirmMoveToRecycleBin(collection.collection_name, this.recycleBinSettings.retentionDays())
            .pipe(
                filter((result) => result === true),
                switchMap(() => this.collectionsStorage.deleteCollectionById(deletedId)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: () => {
                    this.toastService.success(movedToRecycleBinMessage(1, 'collection', 'collections'));
                    if (this.selectedCollectionId() === deletedId) {
                        this.collectionsStorage.setSelectedCollectionId(null);
                    }
                },
                error: () => this.toastService.error('Collection delete failed'),
            });
    }

    private focusCardIfFocusLost(index: number): void {
        if (!isFocusLost(this.document)) return;
        const cards = this.collectionCards();
        cards[Math.min(index, cards.length - 1)]?.focus();
    }
}
