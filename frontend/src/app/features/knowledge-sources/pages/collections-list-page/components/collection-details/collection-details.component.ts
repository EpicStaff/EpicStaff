import { Dialog } from '@angular/cdk/dialog';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    linkedSignal,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    ConfirmationDialogService,
    dialogShellConfig,
    DragDropAreaComponent,
    largeDialogShellConfig,
    SelectComponent,
    SelectItem,
    SpinnerComponent,
} from '@shared/components';
import { HasEntityActionDirective, HasPermissionDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { canOnEntity, movedToRecycleBinMessage } from '@shared/utils';
import { filter, switchMap, throwError } from 'rxjs';
import { catchError, finalize } from 'rxjs/operators';

import { TransferExportService } from '../../../../../../core/services/transfer-export.service';
import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ToastService } from '../../../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../../../services/recycle-bin';
import { CREATE_KNOWLEDGE_TOUR_ANCHORS } from '../../../../../create-knowledge-tour/create-knowledge-tour-anchors';
import { CopyCollectionFilesDialogComponent } from '../../../../components/copy-collection-files-dialog/copy-collection-files-dialog.component';
import { CreateCollectionDialogComponent } from '../../../../components/create-collection-dialog/create-collection-dialog.component';
import { NewCollectionDropZoneComponent } from '../../../../components/new-collection-drop-zone/new-collection-drop-zone.component';
import { FILE_TYPES } from '../../../../constants/constants';
import { CollectionDropTargetDirective } from '../../../../directives/collection-drop-target.directive';
import { collectFileTypes, isStoredDocument } from '../../../../helpers/collection-stats.util';
import { isValidListDocument } from '../../../../helpers/is-valid-list-document.util';
import { CreateCollectionDtoResponse } from '../../../../models/collection.model';
import { DisplayedListDocument } from '../../../../models/document.model';
import { CollectionDetailsDialogService } from '../../../../services/collection-details-dialog.service';
import { CollectionsStorageService } from '../../../../services/collections-storage.service';
import { DocumentsApiService } from '../../../../services/documents-api.service';
import { DocumentsStorageService } from '../../../../services/documents-storage.service';
import { FileListService } from '../../../../services/files-list.service';
import { UploadLimitsStorageService } from '../../../../services/upload-limits-storage.service';
import { CollectionBasicsComponent } from './collection-basics/collection-basics.component';
import { CollectionFilesComponent } from './collection-files/collection-files.component';
import { CollectionRagsComponent } from './collection-rags/collection-rags.component';

/** The "Filter by type" option that shows every type; selecting it brings the placeholder back. */
const ALL_FILE_TYPES_ITEM: SelectItem<string | null> = { name: 'All types', value: null };

@Component({
    selector: 'app-collection-details',
    styleUrls: ['./collection-details.component.scss'],
    templateUrl: './collection-details.component.html',
    imports: [
        DragDropAreaComponent,
        CollectionBasicsComponent,
        CollectionFilesComponent,
        CollectionRagsComponent,
        SelectComponent,
        SpinnerComponent,
        AppSvgIconComponent,
        MatTooltipModule,
        HasPermissionDirective,
        HasEntityActionDirective,
        CollectionDropTargetDirective,
        NewCollectionDropZoneComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CollectionDetailsComponent {
    private confirmationDialogService = inject(ConfirmationDialogService);
    private readonly recycleBinSettings = inject(RecycleBinSettingsService);
    private collectionsStorageService = inject(CollectionsStorageService);
    private documentsStorageService = inject(DocumentsStorageService);
    private documentsApiService = inject(DocumentsApiService);
    private fileListService = inject(FileListService);
    private toastService = inject(ToastService);
    private permissionsService = inject(PermissionsService);
    private collectionDetailsDialog = inject(CollectionDetailsDialogService);
    private transferExport = inject(TransferExportService);
    private dialog = inject(Dialog);
    private destroyRef = inject(DestroyRef);
    private readonly uploadLimitsStorage = inject(UploadLimitsStorageService);

    private readonly createRagButton = viewChild<ElementRef<HTMLButtonElement>>('createRagButton');

    loadingCollection = signal<boolean>(false);
    loadingDocuments = signal<boolean>(false);
    fullCollection = signal<CreateCollectionDtoResponse | null>(null);
    documents = signal<DisplayedListDocument[]>([]);
    selectedCollectionId = this.collectionsStorageService.selectedCollectionId;
    /** Adding or removing files and RAGs edits the collection, so each needs Edit on it. */
    protected readonly canEditCollection = computed(() =>
        canOnEntity(
            this.fullCollection() ?? {},
            ActionCode.Update,
            this.permissionsService,
            ResourceCode.KnowledgeSources
        )
    );

    protected readonly isExporting = computed(() => {
        const id = this.fullCollection()?.collection_id;
        return id !== undefined && this.transferExport.exportingCollectionIds().has(id);
    });

    private readonly fileTypes = computed(() => collectFileTypes(this.documents()));
    /** The "Filter by type" choice; cleared once the collection has no files of that type any more. */
    protected readonly activeFileType = linkedSignal<string[], string | null>({
        source: this.fileTypes,
        computation: (fileTypes, previous) =>
            previous?.value && fileTypes.includes(previous.value) ? previous.value : null,
    });
    protected readonly fileTypeItems = computed<SelectItem<string | null>[]>(() => [
        ALL_FILE_TYPES_ITEM,
        ...this.fileTypes().map((fileType) => ({ name: `.${fileType}`, value: fileType })),
    ]);
    /** One-line size-cap hint for the drop area; null when the limits are unknown. */
    protected readonly uploadLimitsHint = this.uploadLimitsStorage.knowledgeUploadLimitHint;

    constructor() {
        effect(() => {
            const selectedId = this.selectedCollectionId();
            const collection = this.collectionsStorageService
                .fullCollections()
                .find((c) => c.collection_id === selectedId);

            // Also clear when the selection disappears (e.g. the open collection was deleted from the sidebar's
            // menu), so the panel does not keep rendering the stale collection until another card is clicked.
            this.fullCollection.set(collection ?? null);
        });

        effect(() => {
            const collectionId = this.selectedCollectionId();
            const realDocs = this.documentsStorageService
                .documents()
                .filter((d) => d.source_collection === collectionId)
                .map((d) => ({
                    ...d,
                    isValidType: true,
                    isValidSize: true,
                    isNonEmpty: true,
                }));
            const uploading = this.documentsStorageService
                .uploadingDocuments()
                .filter((d) => d.source_collection === collectionId);

            // Invalid dropped files (wrong type/size, empty) never reach uploadDocuments, so they
            // only ever exist in this signal's own prior state — carry them forward or this
            // rebuild (re-triggered by any upload anywhere finishing, not just this collection's)
            // silently wipes them instead of leaving them visible with their error state.
            const invalidLocal = untracked(() => this.documents().filter((d) => !isValidListDocument(d)));

            this.documents.set([...realDocs, ...uploading, ...invalidLocal]);
        });

        effect(() => {
            const id = this.selectedCollectionId();
            if (!id) return;
            untracked(() => {
                // Types differ per collection, so every collection opens unfiltered.
                this.activeFileType.set(null);
                this.getCollectionData(id);
                this.getCollectionDocuments(id);
            });
        });
    }

    protected onFileTypeChange(fileType: unknown): void {
        this.activeFileType.set(typeof fileType === 'string' ? fileType : null);
    }

    /** The RAG list emptied with the focus on its last Delete button: the focus moves to adding a RAG. */
    protected focusCreateRagButton(): void {
        this.createRagButton()?.nativeElement.focus();
    }

    protected openDetails(trigger: HTMLElement): void {
        const collection = this.fullCollection();
        if (!collection) return;
        this.collectionDetailsDialog.open(collection, this.documents(), trigger);
    }

    protected onExportRequested(): void {
        const id = this.fullCollection()?.collection_id;
        if (id === undefined) return;
        this.transferExport.exportCollections([id]).subscribe();
    }

    private getCollectionData(id: number): void {
        this.loadingCollection.set(true);
        this.collectionsStorageService
            .getFullCollection(id)
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                catchError((error) => {
                    this.toastService.error('Failed to get collection data');
                    return throwError(() => error);
                }),
                finalize(() => this.loadingCollection.set(false))
            )
            .subscribe();
    }

    private getCollectionDocuments(id: number): void {
        this.loadingDocuments.set(true);
        this.documentsStorageService
            .getDocumentsByCollectionId(id)
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.loadingDocuments.set(false))
            )
            .subscribe();
    }

    onCollectionDelete(): void {
        const collection = this.fullCollection();
        if (!collection) return;

        const deletedId = collection.collection_id;

        this.confirmationDialogService
            .confirmMoveToRecycleBin(collection.collection_name, this.recycleBinSettings.retentionDays())
            .pipe(
                filter((result) => result === true),
                switchMap(() => this.collectionsStorageService.deleteCollectionById(deletedId)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: () => {
                    this.toastService.success(movedToRecycleBinMessage(1, 'collection', 'collections'));
                    if (this.selectedCollectionId() === deletedId) {
                        this.collectionsStorageService.setSelectedCollectionId(null);
                        this.fullCollection.set(null);
                    }
                },
                error: () => this.toastService.error('Collection delete failed'),
            });
    }

    onFilesDropped(files: FileList) {
        if (!this.canEditCollection()) return;
        const collectionId = this.fullCollection()?.collection_id;
        if (!collectionId) return;
        const maxFileBytes = this.uploadLimitsStorage.maxKnowledgeFileBytes();
        // 1: filter duplicates by file name
        const filteredByName = this.fileListService.filterDuplicatesByName(files, this.documents());
        // 2: transform File[] to DisplayedListDocument[]
        const transformed = this.fileListService.transformFilesToDisplayedDocuments(
            filteredByName,
            collectionId,
            maxFileBytes
        );
        // 3: display both valid and invalid files
        this.documents.update((d) => [...d, ...transformed]);
        // 4: filter valid files for upload to backend
        const toUpload = this.fileListService.filterValidFiles(filteredByName, maxFileBytes);
        if (!toUpload.length) {
            return;
        }
        // 5: upload filtered and valid files to backend (no takeUntilDestroyed to keep uploading on page switch)
        const placeholders = transformed.filter(isValidListDocument);
        this.documentsStorageService.uploadDocuments(collectionId, toUpload, placeholders).subscribe();
    }

    onFileSelect(event: Event): void {
        const input = event.target as HTMLInputElement;
        if (input.files) {
            this.onFilesDropped(input.files);
            input.value = '';
        }
    }

    openCopyFilesDialog(): void {
        const collection = this.fullCollection();
        if (!collection) return;

        const documents = this.documentsStorageService
            .documents()
            .filter((d) => d.source_collection === collection.collection_id);

        this.dialog.open(
            CopyCollectionFilesDialogComponent,
            dialogShellConfig({
                data: {
                    sourceCollectionId: collection.collection_id,
                    documents,
                    allCollections: this.collectionsStorageService.collections(),
                },
            })
        );
    }

    onFilePreview(id: number): void {
        const collection = this.fullCollection();
        if (!collection) return;
        this.dialog.open(
            CreateCollectionDialogComponent,
            largeDialogShellConfig({
                data: { collection_id: collection.collection_id, isUpdate: true, initialDocumentId: id },
            })
        );
    }

    onFileDownload(id: number): void {
        const doc = this.documents().find((d) => d.document_id === id);
        if (!doc) return;

        this.downloadDocuments([id], doc.file_name);
    }

    /** Every stored file of the collection, whatever "Filter by type" shows — as the tooltip says. */
    downloadAllFiles(): void {
        const stored = this.documents().filter(isStoredDocument);
        const ids = stored.map((d) => d.document_id);
        if (!ids.length) return;

        const fileName = ids.length === 1 ? stored[0].file_name : 'documents.zip';

        this.downloadDocuments(ids, fileName);
    }

    private downloadDocuments(ids: number[], fileName: string): void {
        this.documentsApiService
            .downloadDocuments(ids)
            // do not destroy the subscription to keep downloading on page switching
            .subscribe((blob) => this.triggerDownload(blob, fileName));
    }

    private triggerDownload(blob: Blob, fileName: string): void {
        const url = URL.createObjectURL(blob);

        const a = document.createElement('a');
        a.href = url;
        a.download = fileName;
        a.click();

        URL.revokeObjectURL(url);
    }

    openCreateCollectionModal(): void {
        const collection = this.fullCollection();

        if (!collection) return;

        const dialog = this.dialog.open(
            CreateCollectionDialogComponent,
            largeDialogShellConfig({
                data: { collection_id: collection.collection_id, isUpdate: true },
            })
        );

        dialog.closed
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                switchMap(() => {
                    return this.collectionsStorageService.getFullCollection(collection.collection_id, true);
                }),
                catchError((error) => {
                    this.toastService.error('Failed to get collection data');
                    return throwError(() => error);
                })
            )
            .subscribe();
    }

    protected readonly FILE_TYPES = FILE_TYPES;
    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
    protected readonly CREATE_KNOWLEDGE_TOUR_ANCHORS = CREATE_KNOWLEDGE_TOUR_ANCHORS;
}
